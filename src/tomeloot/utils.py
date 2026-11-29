"""Small shared helpers: image encoding, HTTP sessions with retries, logging."""

from __future__ import annotations

import base64
import io
import logging
import time
from pathlib import Path

import requests
from PIL import Image

log = logging.getLogger("tomeloot")

Image.MAX_IMAGE_PIXELS = 400_000_000  # big upscaled maps are expected, not decompression bombs


class ProviderError(RuntimeError):
    pass


class UserError(RuntimeError):
    """A problem with what the user passed in (file, page range ...): shown without a traceback."""


class UserError(RuntimeError):
    """A problem with what the user passed in (file, page range ...): shown without a traceback."""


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


# ---------------------------------------------------------------- http

RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


def http_request(session: requests.Session, method: str, url: str, *, retries: int = 4,
                 backoff: float = 2.0, resend_safe: bool = True, **kwargs) -> requests.Response:
    """Request with retries on network errors, rate limits and 5xx.

    ``resend_safe=False`` is for requests that start paid work: those are only sent again when the
    server certainly did not accept them (could not connect, or HTTP 429), never after a read
    timeout or a 5xx, where the job may be running and a second one would be billed too.
    """
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = session.request(method, url, **kwargs)
        except requests.ConnectTimeout as exc:
            last_exc = exc
        except (requests.ConnectionError, requests.Timeout) as exc:
            if not resend_safe:
                raise ProviderError(f"{method} {url} failed: {exc} (not sent again: the job may have "
                                    "started and would be billed twice)") from exc
            last_exc = exc
        else:
            if resp.status_code not in RETRY_STATUS or (not resend_safe and resp.status_code != 429):
                return resp
            last_exc = ProviderError(f"HTTP {resp.status_code}: {resp.text[:300]}")
            retry_after = resp.headers.get("Retry-After")
            if retry_after and retry_after.isdigit():
                time.sleep(min(int(retry_after), 60))
                continue
        if attempt < retries:
            time.sleep(backoff * (2 ** attempt))
    raise ProviderError(f"{method} {url} failed after {retries + 1} attempts: {last_exc}")


def check_response(resp: requests.Response, what: str) -> dict:
    if resp.status_code >= 400:
        raise ProviderError(f"{what}: HTTP {resp.status_code}: {resp.text[:500]}")
    try:
        return resp.json()
    except ValueError as exc:
        raise ProviderError(f"{what}: response is not JSON: {resp.text[:300]}") from exc


def new_session(user_agent: str = "tomeloot/0.1") -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = user_agent
    return s


def setup_logging(verbose: bool) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    for noisy in ("urllib3", "PIL", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
