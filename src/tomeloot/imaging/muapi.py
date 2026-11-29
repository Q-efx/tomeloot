"""MuAPI: https://muapi.ai/docs

Flow: upload the file (POST /upload_file, multipart) -> submit to a model endpoint with ``image_url``
(POST /{endpoint}) -> poll GET /predictions/{request_id}/result until ``status`` is ``completed`` ->
download ``outputs[0]``. Auth is the ``x-api-key`` header.
"""

from __future__ import annotations

import time

from PIL import Image

from tomeloot.utils import (ProviderError, check_response, encode_image, http_request, image_from_bytes, log,
                            new_session)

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


class MuapiClient:
    def __init__(self, key: str, base_url: str = "https://api.muapi.ai/api/v1", timeout: float = 600,
                 poll_interval: float = 3, max_upload_mb: float = 9.5):
        self.key = key
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.poll_interval = poll_interval
        self.max_upload_mb = max_upload_mb
        self.session = new_session()
        self.auth = {"x-api-key": key}  # sent to MuAPI only, never to the CDN that hosts results

    def upload(self, img: Image.Image) -> str:
        data, mime = encode_image(img, self.max_upload_mb)
        ext = "png" if mime == "image/png" else "jpg"
        resp = http_request(self.session, "POST", f"{self.base}/upload_file", timeout=120,
                            headers=self.auth, files={"file": (f"tomeloot.{ext}", data, mime)})
        js = check_response(resp, "MuAPI upload")
        url = js.get("url") or js.get("file_url") or (js.get("data") or {}).get("url")
        if not url:
            raise ProviderError(f"MuAPI upload: no URL in reply {str(js)[:300]}")
        return url

    def submit(self, endpoint: str, payload: dict) -> tuple[str, float]:
        """Start a job. Returns (request id, cost in USD as far as the reply states it)."""
        resp = http_request(self.session, "POST", f"{self.base}/{endpoint.strip('/')}", json=payload, timeout=120,
                            headers=self.auth, resend_safe=False)  # a second submit is a second paid job
        js = check_response(resp, f"MuAPI {endpoint}")
        rid = js.get("request_id") or js.get("id") or (js.get("data") or {}).get("request_id")
        if not rid:
            raise ProviderError(f"MuAPI {endpoint}: no request_id in reply {str(js)[:300]}")
        return rid, _cost_usd(js)

    def wait(self, endpoint: str, request_id: str) -> dict:
        deadline = time.monotonic() + self.timeout
        while True:
            resp = http_request(self.session, "GET", f"{self.base}/predictions/{request_id}/result", timeout=60,
                                headers=self.auth)
            js = check_response(resp, f"MuAPI {endpoint} result")
            body = js.get("data") if isinstance(js.get("data"), dict) else js
            status = str(body.get("status", "")).lower()
            if status in DONE:
                return body
            if status in FAILED:
                raise ProviderError(f"MuAPI {endpoint}: job {status}: {body.get('error') or str(body)[:300]}")
            if time.monotonic() > deadline:
                raise ProviderError(f"MuAPI {endpoint}: timed out after {self.timeout}s (last status {status!r})")
            time.sleep(self.poll_interval)

    def run(self, endpoint: str, img: Image.Image, params: dict) -> tuple[Image.Image, float]:
        url = self.upload(img)
        rid, submit_cost = self.submit(endpoint, {"image_url": url, **params})
        log.debug("MuAPI %s request %s", endpoint, rid)
        body = self.wait(endpoint, rid)
        outputs = body.get("outputs") or body.get("output") or []
        if isinstance(outputs, str):
            outputs = [outputs]
        if not outputs:
            raise ProviderError(f"MuAPI {endpoint}: finished without outputs {str(body)[:300]}")
        resp = http_request(self.session, "GET", outputs[0], timeout=self.timeout)
        if resp.status_code >= 400:
            raise ProviderError(f"MuAPI {endpoint}: cannot download result ({resp.status_code})")
        return image_from_bytes(resp.content), _cost_usd(body) or submit_cost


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
