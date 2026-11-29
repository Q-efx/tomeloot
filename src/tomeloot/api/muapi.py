"""MuAPI: https://muapi.ai/docs

Flow: upload the file (POST /upload_file, multipart) -> submit to a model endpoint with ``image_url``
(POST /{endpoint}) -> poll GET /predictions/{request_id}/result until ``status`` is ``completed`` ->
download ``outputs[0]``. Auth is the ``x-api-key`` header.
"""

from __future__ import annotations

import time

from PIL import Image

from tomeloot.api.http import ApiClient
from tomeloot.errors import ProviderError
from tomeloot.utils import encode_image, log

DONE = {"completed", "succeeded", "success", "done"}
FAILED = {"failed", "error", "cancelled", "canceled"}


def _cost_usd(reply: dict) -> float:
    """MuAPI reports ``"cost": {"amount_usd": 0.0042, "amount_credits": 1, ...}``."""
    cost = reply.get("cost")
    if isinstance(cost, dict):
        cost = cost.get("amount_usd")
    try:
        return float(cost or 0)
    except (TypeError, ValueError):
        return 0.0


class MuapiClient(ApiClient):
    auth = "x-api-key"

    def __init__(self, base_url: str = "https://api.muapi.ai/api/v1", key: str = "", *, timeout: float = 600,
                 poll_interval: float = 3, max_upload_mb: float = 9.5, headers: dict | None = None):
        super().__init__(base_url, key, timeout=timeout, headers=headers)
        self.poll_interval = float(poll_interval)
        self.max_upload_mb = float(max_upload_mb)

    @classmethod
    def from_options(cls, opts: dict, key: str, headers: dict | None = None) -> "MuapiClient":
        return cls(opts["base_url"], key, timeout=float(opts["timeout"]), poll_interval=float(opts["poll_interval"]),
                   max_upload_mb=float(opts["max_upload_mb"]), headers=headers)

    def upload(self, img: Image.Image) -> str:
        data, mime = encode_image(img, self.max_upload_mb)
        ext = "png" if mime == "image/png" else "jpg"
        js = self.call("POST", "upload_file", what="MuAPI upload", timeout=120,
                       files={"file": (f"tomeloot.{ext}", data, mime)})
        url = js.get("url") or js.get("file_url") or (js.get("data") or {}).get("url")
        if not url:
            raise ProviderError(f"MuAPI upload: no URL in reply {str(js)[:300]}")
        return url

    def submit(self, endpoint: str, payload: dict) -> tuple[str, float]:
        """Start a job. Returns (request id, cost in USD as far as the reply states it)."""
        js = self.call("POST", endpoint, what=f"MuAPI {endpoint}", json=payload, timeout=120,
                       resend_safe=False)  # a second submit is a second paid job
        rid = js.get("request_id") or js.get("id") or (js.get("data") or {}).get("request_id")
        if not rid:
            raise ProviderError(f"MuAPI {endpoint}: no request_id in reply {str(js)[:300]}")
        return rid, _cost_usd(js)

    def wait(self, endpoint: str, request_id: str) -> dict:
        """Poll until the job is finished; ``timeout`` is the total time allowed for the job."""
        deadline = time.monotonic() + self.timeout
        while True:
            js = self.call("GET", f"predictions/{request_id}/result", what=f"MuAPI {endpoint} result", timeout=60)
            body = js.get("data") if isinstance(js.get("data"), dict) else js
            status = str(body.get("status", "")).lower()
            if status in DONE:
                return body
            if status in FAILED:
                raise ProviderError(f"MuAPI {endpoint}: job {status}: {body.get('error') or str(body)[:300]}")
            if time.monotonic() > deadline:
                raise ProviderError(f"MuAPI {endpoint}: timed out after {self.timeout:.0f}s (last status {status!r})")
            time.sleep(self.poll_interval)

    def run(self, endpoint: str, img: Image.Image, params: dict) -> tuple[Image.Image, float]:
        """Upload, submit, wait, download. Returns (result image, cost in USD)."""
        url = self.upload(img)
        rid, submit_cost = self.submit(endpoint, {"image_url": url, **params})
        log.debug("MuAPI %s request %s", endpoint, rid)
        body = self.wait(endpoint, rid)
        outputs = body.get("outputs") or body.get("output") or []
        if isinstance(outputs, str):
            outputs = [outputs]
        if not outputs:
            raise ProviderError(f"MuAPI {endpoint}: finished without outputs {str(body)[:300]}")
        return self.download_image(outputs[0], f"MuAPI {endpoint}"), _cost_usd(body) or submit_cost
