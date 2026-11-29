"""Small shared helpers: image encoding and saving, logging. HTTP lives in tomeloot.api."""

from __future__ import annotations

import base64
import io
import logging
from pathlib import Path

from PIL import Image

from tomeloot.errors import ProviderError

log = logging.getLogger("tomeloot")

Image.MAX_IMAGE_PIXELS = 400_000_000  # big upscaled maps are expected, not decompression bombs


# ---------------------------------------------------------------- images

def encode_image(img: Image.Image, max_mb: float | None = None, prefer: str = "PNG") -> tuple[bytes, str]:
    """Encode as PNG; fall back to high-quality JPEG when the PNG is over ``max_mb``.

    Returns (bytes, mime type). JPEG is only used for images without transparency.
    """
    buf = io.BytesIO()
    if prefer.upper() == "JPEG" and img.mode != "RGBA":
        img.convert("RGB").save(buf, "JPEG", quality=95)
        return buf.getvalue(), "image/jpeg"
    img.save(buf, "PNG", optimize=False)
    data = buf.getvalue()
    if max_mb and len(data) > max_mb * 1024 * 1024 and img.mode != "RGBA":
        for quality in (95, 90, 85):
            buf = io.BytesIO()
            img.convert("RGB").save(buf, "JPEG", quality=quality)
            if len(buf.getvalue()) <= max_mb * 1024 * 1024:
                return buf.getvalue(), "image/jpeg"
        raise ProviderError(f"image is too large to upload even as JPEG ({len(buf.getvalue()) / 1e6:.1f} MB)")
    return data, "image/png"


def to_data_uri(img: Image.Image, max_mb: float | None = None, prefer: str = "PNG") -> str:
    data, mime = encode_image(img, max_mb, prefer)
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def thumbnail(img: Image.Image, max_side: int) -> Image.Image:
    img = img.copy()
    img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    if img.mode == "RGBA":  # show transparency on a neutral background for vision models
        bg = Image.new("RGB", img.size, (200, 200, 200))
        bg.paste(img, mask=img.getchannel("A"))
        img = bg
    return img.convert("RGB")


def split_alpha(img: Image.Image) -> tuple[Image.Image, Image.Image | None]:
    if img.mode == "RGBA":
        return img.convert("RGB"), img.getchannel("A")
    return img.convert("RGB"), None


def image_from_bytes(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


def image_ext(fmt: str) -> str:
    fmt = fmt.lower().lstrip(".")
    return "jpg" if fmt == "jpeg" else fmt


def with_ext(path: Path, fmt: str) -> Path:
    """Append the extension. Not Path.with_suffix: that cuts names like "Dr. Vela Thorne" at the dot."""
    return path.with_name(f"{path.name}.{image_ext(fmt)}")


def save_image(img: Image.Image, path: Path, fmt: str, quality: int = 92) -> Path:
    """Save to ``path`` plus the extension for ``fmt``."""
    fmt = image_ext(fmt)
    path = with_ext(path, fmt)
    path.parent.mkdir(parents=True, exist_ok=True)
    if fmt in ("jpg", "jpeg"):
        if img.mode == "RGBA":
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.getchannel("A"))
            img = bg
        img.convert("RGB").save(path, "JPEG", quality=quality)
    elif fmt == "webp":
        if max(img.size) > 16383:
            raise ProviderError("WebP cannot store images over 16383 px; use png or lower max_side")
        img.save(path, "WEBP", quality=quality, method=4)
    else:
        img.save(path, "PNG")
    return path


# ---------------------------------------------------------------- logging

def setup_logging(verbose: bool) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    for noisy in ("urllib3", "PIL", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
