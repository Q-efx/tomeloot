"""Runware REST API: https://runware.ai/docs

Requests are a JSON array of tasks posted to https://api.runware.ai/v1 with a Bearer key.
Successful replies are ``{"data": [...]}``; failures are ``{"errors": [...]}``.
"""

from __future__ import annotations

import base64
import time
import uuid

from PIL import Image

from tomeloot.utils import (ProviderError, check_response, http_request, image_from_bytes, log, new_session,
                            to_data_uri)


class RunwareClient:
    def __init__(self, key: str, base_url: str = "https://api.runware.ai/v1", timeout: float = 300,
                 max_upload_mb: float = 9.5, api_style: str = "v2"):
        self.key = key
        self.url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_upload_mb = max_upload_mb
        self.api_style = api_style
        self.session = new_session()

    def _post(self, task: dict, what: str, *, resend_safe: bool) -> dict:
        resp = http_request(self.session, "POST", self.url, json=[task], timeout=self.timeout,
                            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
                            resend_safe=resend_safe)
        data = check_response(resp, what)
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
        return to_data_uri(img, self.max_upload_mb)

    def fetch_image(self, item: dict) -> Image.Image:
        if item.get("imageBase64Data"):
            return image_from_bytes(base64.b64decode(item["imageBase64Data"]))
        if item.get("imageDataURI"):
            return image_from_bytes(base64.b64decode(item["imageDataURI"].split(",", 1)[1]))
        url = item.get("imageURL")
        if not url:
            raise ProviderError(f"Runware: no image in reply {str(item)[:300]}")
        resp = http_request(self.session, "GET", url, timeout=self.timeout)
        if resp.status_code >= 400:
            raise ProviderError(f"Runware: cannot download result ({resp.status_code})")
        return image_from_bytes(resp.content)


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
    def __init__(self, client: RunwareClient, model: str = "runware:112@5", params: dict | None = None):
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
