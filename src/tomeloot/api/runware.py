"""Runware REST API: https://runware.ai/docs

Requests are a JSON array of tasks posted to https://api.runware.ai/v1 with a Bearer key.
Successful replies are ``{"data": [...]}``; failures are ``{"errors": [...]}``.
"""

from __future__ import annotations

import base64
import time
import uuid

from PIL import Image

from tomeloot.api.http import ApiClient
from tomeloot.errors import ProviderError
from tomeloot.utils import image_from_bytes, to_data_uri


class RunwareClient(ApiClient):
    def __init__(self, base_url: str = "https://api.runware.ai/v1", key: str = "", *, timeout: float = 300,
                 max_upload_mb: float = 9.5, api_style: str = "v2", headers: dict | None = None):
        super().__init__(base_url, key, timeout=timeout, headers=headers)
        self.max_upload_mb = float(max_upload_mb)
        self.api_style = api_style  # v2 (upscale / removeBackground) | legacy (imageUpscale / ...)

    @classmethod
    def from_options(cls, opts: dict, key: str, headers: dict | None = None) -> "RunwareClient":
        return cls(opts["base_url"], key, timeout=float(opts["timeout"]), max_upload_mb=float(opts["max_upload_mb"]),
                   api_style=opts.get("api_style", "v2"), headers=headers)

    def _post(self, task: dict, what: str, *, resend_safe: bool) -> dict:
        data = self.call("POST", json=[task], what=what, resend_safe=resend_safe)
        if data.get("errors"):
            err = data["errors"][0]
            raise ProviderError(f"{what}: {err.get('message') or err}")
        items = data.get("data") or []
        for item in items:
            if item.get("taskUUID") == task["taskUUID"]:
                return item
        if items:
            return items[0]
        raise ProviderError(f"{what}: empty reply {str(data)[:300]}")

    def run(self, task: dict) -> dict:
        """Run one task and return its result item (with ``cost``, since ``includeCost`` is set)."""
        task = {"taskUUID": str(uuid.uuid4()), "includeCost": True, **task}
        what = f"Runware {task['taskType']}"
        # Sending a task again starts a second job that is billed too, hence resend_safe=False.
        item = self._post(task, what, resend_safe=False)
        # A sync request is answered after at most 120 s; a task still running then comes back as
        # {"status": "processing"} and has to be fetched with getResponse.
        deadline = time.monotonic() + self.timeout
        delay = 2.0
        while item.get("status") == "processing":
            if time.monotonic() > deadline:
                raise ProviderError(f"{what}: still processing after {self.timeout:.0f}s")
            time.sleep(delay)
            delay = min(delay * 1.5, 15.0)
            item = self._post({"taskType": "getResponse", "taskUUID": task["taskUUID"]}, what, resend_safe=True)
        return item

    def image_input(self, img: Image.Image) -> str:
        """Images are sent inline as data URIs, so nothing needs to be hosted."""
        return to_data_uri(img, self.max_upload_mb)

    def fetch_image(self, item: dict) -> Image.Image:
        if item.get("imageBase64Data"):
            return image_from_bytes(base64.b64decode(item["imageBase64Data"]))
        if item.get("imageDataURI"):
            return image_from_bytes(base64.b64decode(item["imageDataURI"].split(",", 1)[1]))
        url = item.get("imageURL")
        if not url:
            raise ProviderError(f"Runware: no image in reply {str(item)[:300]}")
        return self.download_image(url, "Runware")
