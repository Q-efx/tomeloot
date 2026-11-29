"""Image steps (upscale, background removal) with interchangeable providers."""

from __future__ import annotations

from PIL import Image

from tomeloot.config import api_key, provider_options
from tomeloot.utils import ProviderError, log, split_alpha


class Passthrough:
    def upscale(self, img: Image.Image, factor: float):
        return img, 0.0

    def remove(self, img: Image.Image):
        return img, 0.0


def make_upscaler(cfg: dict, step_cfg: dict):
    provider = step_cfg["provider"]
    if provider == "none":
        return Passthrough()
    opts = provider_options(cfg, provider, "upscale", step_cfg)
    if provider == "local":
        from tomeloot.imaging.local import LocalUpscaler
        return LocalUpscaler(**opts)
    if provider == "runware":
        from tomeloot.imaging.runware import RunwareClient, RunwareUpscaler
        client = RunwareClient(api_key(opts, "runware"), opts["base_url"], float(opts["timeout"]),
                               float(opts["max_upload_mb"]), opts.get("api_style", "v2"))
        return RunwareUpscaler(client, opts["model"], opts.get("allowed_factors", (2, 4)), opts.get("params"))
    if provider == "muapi":
        from tomeloot.imaging.muapi import MuapiClient, MuapiUpscaler
        client = MuapiClient(api_key(opts, "muapi"), opts["base_url"], float(opts["timeout"]),
                             float(opts["poll_interval"]), float(opts["max_upload_mb"]))
        return MuapiUpscaler(client, opts["endpoint"], opts.get("factor_param", ""), opts.get("params"))
    raise ProviderError(f"unknown upscale provider {provider!r}")


def make_background_remover(cfg: dict, step_cfg: dict):
    provider = step_cfg["provider"]
    if provider == "none":
        return Passthrough()
    opts = provider_options(cfg, provider, "background", step_cfg)
    if provider == "local":
        from tomeloot.imaging.local import LocalBackgroundRemover
        return LocalBackgroundRemover(**opts)
    if provider == "runware":
        from tomeloot.imaging.runware import RunwareBackgroundRemover, RunwareClient
        client = RunwareClient(api_key(opts, "runware"), opts["base_url"], float(opts["timeout"]),
                               float(opts["max_upload_mb"]), opts.get("api_style", "v2"))
        return RunwareBackgroundRemover(client, opts["model"], opts.get("params"))
    if provider == "muapi":
        from tomeloot.imaging.muapi import MuapiBackgroundRemover, MuapiClient
        client = MuapiClient(api_key(opts, "muapi"), opts["base_url"], float(opts["timeout"]),
                             float(opts["poll_interval"]), float(opts["max_upload_mb"]))
        return MuapiBackgroundRemover(client, opts["endpoint"], opts.get("params"))
    raise ProviderError(f"unknown background provider {provider!r}")


def upscale_step(img: Image.Image, upscaler, step_cfg: dict) -> tuple[Image.Image, float, str]:
    """Upscale with size limits; transparency is kept by resizing the alpha channel separately."""
    if isinstance(upscaler, Passthrough):
        return img, 0.0, "upscale off"
    longest = max(img.size)
    skip_above = int(step_cfg.get("skip_above") or 0)
    if skip_above and longest >= skip_above:
        return img, 0.0, f"upscale skipped ({longest}px >= {skip_above}px)"
    factor = float(step_cfg.get("factor") or 0)
    max_side = int(step_cfg.get("max_side") or 0)
    if factor and max_side and longest * factor > max_side:
        factor = max(1.0, max_side / longest)
    if factor and factor <= 1.0:
        return img, 0.0, "upscale skipped (max_side reached)"
    rgb, alpha = split_alpha(img)
    out, cost = upscaler.upscale(rgb, factor)
    out = out.convert("RGB")
    if factor:
        target = (round(img.width * factor), round(img.height * factor))
        if out.size != target:
            out = out.resize(target, Image.Resampling.LANCZOS)
    if max_side and max(out.size) > max_side:
        s = max_side / max(out.size)
        out = out.resize((round(out.width * s), round(out.height * s)), Image.Resampling.LANCZOS)
    if alpha is not None:
        out.putalpha(alpha.resize(out.size, Image.Resampling.LANCZOS))
    log.debug("upscaled %sx%s -> %sx%s", img.width, img.height, out.width, out.height)
    return out, cost, f"upscaled x{out.width / img.width:.2g}"


def background_step(img: Image.Image, remover, has_alpha: bool, step_cfg: dict) -> tuple[Image.Image, float, str]:
    if isinstance(remover, Passthrough):
        return img, 0.0, "background removal off"
    if has_alpha and step_cfg.get("skip_if_transparent", True):
        return img, 0.0, "already transparent in the PDF"
    out, cost = remover.remove(img.convert("RGB"))
    if out.size != img.size:
        out = out.resize(img.size, Image.Resampling.LANCZOS)
    return out, cost, "background removed"
