"""HTTP layer shared by every remote API: retries, error handling and the ApiClient base class."""

from __future__ import annotations

import time
from typing import Any

import requests
from PIL import Image

from tomeloot import __version__
from tomeloot.errors import ProviderError
from tomeloot.utils import image_from_bytes

RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class ApiError(ProviderError):
    """An API answered with an HTTP error status. ``status`` lets callers react to specific codes."""

    def __init__(self, what: str, status: int, text: str = ""):
        super().__init__(f"{what}: HTTP {status}: {text[:500]}")
        self.status = status
        self.text = text


def new_session(user_agent: str = f"tomeloot/{__version__}") -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = user_agent
    return s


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


def check_response(resp: requests.Response, what: str) -> Any:
    """The JSON body of a successful reply; ApiError for an HTTP error status."""
    if resp.status_code >= 400:
        raise ApiError(what, resp.status_code, resp.text)
    try:
        return resp.json()
    except ValueError as exc:
        raise ProviderError(f"{what}: response is not JSON: {resp.text[:300]}") from exc


class ApiClient:
    """One remote API: base URL, API key, timeout and a reusable HTTP session.

    Subclasses add the calls of a particular API. The key goes only to the API itself
    (``request`` / ``call``); ``download`` fetches result files from wherever they are hosted,
    often a CDN, without it.
    """

    auth = "bearer"  # how the key is sent: "bearer" (Authorization: Bearer <key>) or "x-api-key"

    def __init__(self, base_url: str, key: str = "", *, timeout: float = 120, headers: dict | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = float(timeout)
        self.session = new_session()
        self.headers = dict(headers or {})
        if key and self.auth == "bearer":
            self.headers["Authorization"] = f"Bearer {key}"
        elif key and self.auth == "x-api-key":
            self.headers["x-api-key"] = key

    @classmethod
    def from_options(cls, opts: dict, key: str, headers: dict | None = None) -> "ApiClient":
        """Build from a provider's merged settings (see ``config.provider_options``)."""
        return cls(opts["base_url"], key, timeout=float(opts.get("timeout", 120)), headers=headers)

    def url(self, path: str = "") -> str:
        return f"{self.base_url}/{path.strip('/')}" if path else self.base_url

    def request(self, method: str, path: str = "", *, resend_safe: bool = True, timeout: float | None = None,
                headers: dict | None = None, **kwargs) -> requests.Response:
        """Send a request to ``base_url/path`` with the API key, retrying as ``http_request`` does."""
        return http_request(self.session, method, self.url(path), headers={**self.headers, **(headers or {})},
                            timeout=timeout or self.timeout, resend_safe=resend_safe, **kwargs)

    def call(self, method: str, path: str = "", *, what: str, **kwargs) -> Any:
        """``request`` and return the JSON reply. HTTP errors raise ApiError."""
        return check_response(self.request(method, path, **kwargs), what)

    def download(self, url: str, what: str) -> bytes:
        """Fetch a result file. No API key is sent: results are often on a third-party host."""
        resp = http_request(self.session, "GET", url, timeout=self.timeout)
        if resp.status_code >= 400:
            raise ApiError(f"{what}: cannot download result", resp.status_code, resp.text)
        return resp.content

    def download_image(self, url: str, what: str) -> Image.Image:
        return image_from_bytes(self.download(url, what))
