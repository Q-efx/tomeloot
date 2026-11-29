"""Local processing: upscaling with spandrel (any ESRGAN-family model) and background removal with rembg.

Both are optional installs:  pip install "tomeloot[local]"
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

from PIL import Image

from tomeloot.api.http import http_request, new_session
from tomeloot.errors import ProviderError
from tomeloot.utils import log

KNOWN_UPSCALE_MODELS = {
    "RealESRGAN_x4plus": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth",
    "RealESRGAN_x4plus_anime_6B":
        "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth",
    "RealESRGAN_x2plus": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.1/RealESRGAN_x2plus.pth",
}

# Local models share one GPU: run them one at a time.
GPU_LOCK = threading.Lock()


def cache_dir() -> Path:
    base = os.environ.get("TOMELOOT_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "tomeloot")
    path = Path(base) / "models"
    path.mkdir(parents=True, exist_ok=True)
    return path


def resolve_model_file(spec: str) -> Path:
    """A local path, a URL, or a built-in model name -> path to the weights file (downloaded once)."""
    p = Path(os.path.expanduser(spec))
    if p.is_file():
        return p
    url = KNOWN_UPSCALE_MODELS.get(spec) or (spec if spec.startswith(("http://", "https://")) else None)
    if not url:
        known = ", ".join(KNOWN_UPSCALE_MODELS)
        raise ProviderError(f"upscale model {spec!r} is not a file, URL or built-in name ({known})")
    target = cache_dir() / url.rsplit("/", 1)[-1]
    if target.is_file():
        return target
    log.info("Downloading upscale model %s ...", url)
    resp = http_request(new_session(), "GET", url, timeout=600, stream=True)
    if resp.status_code >= 400:
        raise ProviderError(f"cannot download {url}: HTTP {resp.status_code}")
    tmp = target.with_suffix(".part")
    with tmp.open("wb") as fh:
        for chunk in resp.iter_content(1 << 20):
            fh.write(chunk)
    tmp.replace(target)
    return target


def pick_device(pref: str):
    import torch

    if pref and pref != "auto":
        return torch.device(pref)
    if torch.cuda.is_available():
        return torch.device("cuda")
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


class LocalUpscaler:
    _models: dict = {}

    def __init__(self, model: str = "RealESRGAN_x4plus", device: str = "auto", tile: int = 512, tile_pad: int = 16,
                 half: bool = True, **_):
        try:
            import torch  # noqa: F401
            import spandrel  # noqa: F401
        except ImportError as exc:
            raise ProviderError('local upscaling needs extra packages: pip install "tomeloot[local-upscale]"') from exc
        self.model_spec = model
        self.device_pref = device
        self.tile = int(tile)
        self.tile_pad = int(tile_pad)
        self.half = bool(half)

    def _load(self):
        key = (self.model_spec, self.device_pref, self.half)
        if key in self._models:
            return self._models[key]
        import torch
        from spandrel import ImageModelDescriptor, ModelLoader

        path = resolve_model_file(self.model_spec)
        desc = ModelLoader().load_from_file(str(path))
        if not isinstance(desc, ImageModelDescriptor):
            raise ProviderError(f"{path.name} is not an image-to-image model")
        device = pick_device(self.device_pref)
        desc.to(device).eval()
        use_half = self.half and device.type == "cuda" and desc.supports_half
        if use_half:
            desc.half()
        log.info("Loaded %s (x%s) on %s%s", path.name, desc.scale, device, " fp16" if use_half else "")
        self._models[key] = (desc, device, torch.float16 if use_half else torch.float32)
        return self._models[key]

    def upscale(self, img: Image.Image, factor: float) -> tuple[Image.Image, float]:
        import numpy as np
        import torch

        with GPU_LOCK:
            desc, device, dtype = self._load()
            arr = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
            t = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0)
            with torch.inference_mode():
                out = self._tiled(desc, t, device, dtype, desc.scale)
                out = (out.squeeze(0).clamp(0, 1).permute(1, 2, 0) * 255).round().to(torch.uint8).numpy()
            if device.type == "cuda":
                torch.cuda.empty_cache()
        return Image.fromarray(out, "RGB"), 0.0

    def _tiled(self, desc, t, device, dtype, scale: int):
        import torch

        _, c, h, w = t.shape
        tile, pad = self.tile, self.tile_pad
        if tile <= 0 or (h <= tile and w <= tile):
            return desc(t.to(device, dtype)).float().cpu()
        out = torch.zeros((1, c, h * scale, w * scale), dtype=torch.float32)
        for y0 in range(0, h, tile):
            for x0 in range(0, w, tile):
                y1, x1 = min(y0 + tile, h), min(x0 + tile, w)
                py0, px0 = max(y0 - pad, 0), max(x0 - pad, 0)
                py1, px1 = min(y1 + pad, h), min(x1 + pad, w)
                res = desc(t[:, :, py0:py1, px0:px1].to(device, dtype)).float().cpu()
                oy0, ox0 = (y0 - py0) * scale, (x0 - px0) * scale
                out[:, :, y0 * scale:y1 * scale, x0 * scale:x1 * scale] = \
                    res[:, :, oy0:oy0 + (y1 - y0) * scale, ox0:ox0 + (x1 - x0) * scale]
        return out


class LocalBackgroundRemover:
    _sessions: dict = {}

    def __init__(self, model: str = "auto", alpha_matting: bool = False, **_):
        try:
            import rembg  # noqa: F401
        except ImportError as exc:
            raise ProviderError('local background removal needs: pip install "tomeloot[local-background]"') from exc
        self.model = self.pick_model(model)
        self.alpha_matting = bool(alpha_matting)

    @staticmethod
    def pick_model(model: str) -> str:
        """'auto': BiRefNet on a CUDA GPU; on CPU the much lighter ISNet (BiRefNet needs 6+ GB RAM there)."""
        if model and model != "auto":
            return model
        try:
            import onnxruntime as ort
            gpu = "CUDAExecutionProvider" in ort.get_available_providers()
        except Exception:
            gpu = False
        chosen = "birefnet-general" if gpu else "isnet-general-use"
        log.info("Background model 'auto' -> %s (%s)", chosen, "CUDA GPU found" if gpu else "no CUDA GPU")
        return chosen

    def remove(self, img: Image.Image) -> tuple[Image.Image, float]:
        from rembg import new_session, remove

        with GPU_LOCK:
            if self.model not in self._sessions:
                log.info("Loading background model %s (downloaded on first use) ...", self.model)
                self._sessions[self.model] = new_session(self.model)
            out = remove(img.convert("RGB"), session=self._sessions[self.model], alpha_matting=self.alpha_matting)
        return out.convert("RGBA"), 0.0
