"""Image steps on remote APIs: turn "upscale this" / "cut this out" / "paint a backdrop" into a Runware
task, a MuAPI job or a Deftrouter image request.

Connections, auth, retries, polling and downloads are handled by the clients in ``tomeloot.api``.
"""

from __future__ import annotations

from math import gcd

from PIL import Image

from tomeloot.api.deftrouter import DeftrouterClient
from tomeloot.api.muapi import MuapiClient
from tomeloot.api.runware import RunwareClient
from tomeloot.errors import ConfigError, ProviderError
from tomeloot.imaging.backdrop import fit_aspect
from tomeloot.utils import log, to_data_uri


class RunwareUpscaler:
    def __init__(self, client: RunwareClient, model: str = "runware:504@1", allowed_factors=(2, 4),
                 params: dict | None = None):
        self.client = client
        self.model = model
        self.allowed = sorted(int(f) for f in allowed_factors) or [2, 4]
        self.params = params or {}

    def upscale(self, img: Image.Image, factor: float) -> tuple[Image.Image, float]:
        f = next((a for a in self.allowed if a >= factor), self.allowed[-1])
        if self.client.api_style == "legacy":
            task = {"taskType": "imageUpscale", "inputImage": self.client.image_input(img), "upscaleFactor": f,
                    "outputType": "URL", "outputFormat": "PNG"}
        else:
            task = {"taskType": "upscale", "model": self.model, "upscaleFactor": f,
                    "inputs": {"image": self.client.image_input(img)}, "outputType": "URL", "outputFormat": "PNG"}
        task.update(self.params)
        item = self.client.run(task)
        log.debug("Runware upscale x%s cost %s", f, item.get("cost"))
        return self.client.fetch_image(item), float(item.get("cost") or 0)


class RunwareBackgroundRemover:
    def __init__(self, client: RunwareClient, model: str = "bria:2@1", params: dict | None = None):
        self.client = client
        self.model = model
        self.params = params or {}

    def remove(self, img: Image.Image) -> tuple[Image.Image, float]:
        if self.client.api_style == "legacy":
            task = {"taskType": "imageBackgroundRemoval", "inputImage": self.client.image_input(img),
                    "model": self.model, "outputType": "URL", "outputFormat": "PNG"}
        else:
            task = {"taskType": "removeBackground", "model": self.model,
                    "inputs": {"image": self.client.image_input(img)}, "outputType": "URL", "outputFormat": "PNG"}
        task.update(self.params)
        item = self.client.run(task)
        out = self.client.fetch_image(item)
        if out.mode != "RGBA":
            out = out.convert("RGBA")
        return out, float(item.get("cost") or 0)


class MuapiUpscaler:
    def __init__(self, client: MuapiClient, endpoint: str = "ai-image-upscale", factor_param: str = "",
                 params: dict | None = None):
        self.client = client
        self.endpoint = endpoint
        self.factor_param = factor_param
        self.params = params or {}

    def upscale(self, img: Image.Image, factor: float) -> tuple[Image.Image, float]:
        params = dict(self.params)
        if self.factor_param and factor:
            params[self.factor_param] = factor
        return self.client.run(self.endpoint, img, params)


class MuapiBackgroundRemover:
    def __init__(self, client: MuapiClient, endpoint: str = "ai-background-remover", params: dict | None = None):
        self.client = client
        self.endpoint = endpoint
        self.params = params or {}

    def remove(self, img: Image.Image) -> tuple[Image.Image, float]:
        out, cost = self.client.run(self.endpoint, img, dict(self.params))
        return out.convert("RGBA"), cost


# Google's image models (Nano Banana) on Runware only accept fixed sizes; these are the 1K ones.
GEMINI_1K = {(1, 1): (1024, 1024), (2, 3): (848, 1264), (3, 2): (1264, 848), (3, 4): (896, 1200),
             (4, 3): (1200, 896), (4, 5): (928, 1152), (5, 4): (1152, 928), (9, 16): (768, 1376),
             (16, 9): (1376, 768), (21, 9): (1584, 672)}


class RunwareBackdropPainter:
    """Paints portrait backdrops with Runware ``imageInference``: an edit model for mode ``edit``
    (the grey canvas with the character goes in as a reference image), a text-to-image model for
    mode ``compose``."""

    def __init__(self, client: RunwareClient, edit_model: str = "google:nano-banana@2-lite",
                 compose_model: str = "runware:400@2", width: int = 0, height: int = 0,
                 params: dict | None = None):
        self.client = client
        self.models = {"edit": edit_model, "compose": compose_model}
        self.fixed = (int(width), int(height)) if width and height else None
        self.params = params or {}

    def model(self, mode: str) -> str:
        return self.models[mode]

    def size(self, mode: str, aspect: tuple[int, int]) -> tuple[int, int]:
        """Size to ask the model for: ``width``/``height`` when set, else what the model accepts."""
        if self.fixed:
            return self.fixed
        g = gcd(*aspect)
        key = (aspect[0] // g, aspect[1] // g)
        if self.models[mode].startswith("google:") and key in GEMINI_1K:
            return GEMINI_1K[key]
        return fit_aspect(aspect, 1536, 64)  # about 1.5 megapixels; every FLUX/Seedream/Qwen model takes it

    def paint(self, mode: str, prompt: str, size: tuple[int, int],
              reference: Image.Image | None = None) -> tuple[Image.Image, float]:
        task = {"taskType": "imageInference", "model": self.models[mode], "positivePrompt": prompt,
                "width": size[0], "height": size[1], "numberResults": 1, "outputType": "URL", "outputFormat": "PNG"}
        if reference is not None:
            task["inputs"] = {"referenceImages": [self.client.image_input(reference)]}
        task.update(self.params)
        item = self.client.run(task)
        log.debug("Runware %s backdrop with %s cost %s", mode, self.models[mode], item.get("cost"))
        return self.client.fetch_image(item).convert("RGB"), float(item.get("cost") or 0)


class DeftrouterBackdropPainter:
    """Use Nano Banana 3 for both modes. Only an edit sends the character canvas."""

    # Estimated USD per image from /v1/pricing (2026-12-29). The reply contains image bytes, not a bill.
    prices = {"1K": 0.015, "2K": 0.019, "4K": 0.026, "8K": 0.035}
    ratios = {"1:1", "2:3", "3:2", "3:4", "4:3", "9:16", "16:9", "21:9",
              "4:5", "5:4", "1:4", "4:1", "1:8", "8:1"}

    def __init__(self, client: DeftrouterClient, resolution: str):
        self.client = client
        self.resolution = resolution

    @classmethod
    def ratio(cls, size: tuple[int, int]) -> str:
        d = gcd(*size)
        ratio = f"{size[0] // d}:{size[1] // d}"
        if ratio == "7:3":
            ratio = "21:9"
        if ratio not in cls.ratios:
            raise ConfigError(f"Nano Banana 3 does not support {ratio}. Choose one of {sorted(cls.ratios)}")
        return ratio

    def model(self, mode: str) -> str:
        # Include the resolution in the resume key so changing tiers repaints only the backdrop.
        return f"deftrouter/nano-banana-3/{self.resolution}"

    def size(self, mode: str, aspect: tuple[int, int]) -> tuple[int, int]:
        # Keep an exact ratio through layout and painting, even for e.g. 2:3 on a 2048px canvas.
        w, h = map(int, self.ratio(aspect).split(":"))
        scale = 2048 // max(w, h)
        return w * scale, h * scale

    def paint(self, mode: str, prompt: str, size: tuple[int, int],
              reference: Image.Image | None = None) -> tuple[Image.Image, float]:
        body = {"model": "nano-banana-3", "prompt": prompt, "resolution": self.resolution,
                "aspect_ratio": self.ratio(size), "n": 1, "response_format": "b64_json"}
        if mode == "edit":
            if reference is None:
                raise ProviderError("Backdrop editing requires the character canvas")
            body["image_urls"] = [to_data_uri(reference, max_mb=8)]
        return self.client.generate(body), self.prices[self.resolution]


# provider name -> builder(client, merged settings). One entry per API in api.SERVICES that can run the step.
UPSCALERS = {
    "runware": lambda client, o: RunwareUpscaler(client, o["model"], o.get("allowed_factors", (2, 4)),
                                                 o.get("params")),
    "muapi": lambda client, o: MuapiUpscaler(client, o["endpoint"], o.get("factor_param", ""), o.get("params")),
}
BACKGROUND_REMOVERS = {
    "runware": lambda client, o: RunwareBackgroundRemover(client, o["model"], o.get("params")),
    "muapi": lambda client, o: MuapiBackgroundRemover(client, o["endpoint"], o.get("params")),
}
BACKDROP_PAINTERS = {
    "deftrouter": lambda client, o: DeftrouterBackdropPainter(client, o["resolution"]),
    "runware": lambda client, o: RunwareBackdropPainter(client, o["edit_model"], o["compose_model"],
                                                        o.get("width", 0), o.get("height", 0), o.get("params")),
}
