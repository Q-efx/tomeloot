"""Deftrouter's synchronous Images API."""

from __future__ import annotations

import base64
from uuid import uuid4

import requests
from PIL import Image

from tomeloot.api.http import ApiClient, ApiError
from tomeloot.errors import ProviderError
from tomeloot.utils import image_from_bytes

RECOVERY = "Check History and Usage before trying again."


class DeftrouterClient(ApiClient):
    def generate(self, body: dict) -> Image.Image:
        """One paid request. A pending job or a lost reply must not trigger another generation."""
        try:
            response = self.request("POST", "images/generations", json=body, resend_safe=False,
                                    retries=0, allow_redirects=False, headers={"Idempotency-Key": uuid4().hex})
        except (ProviderError, requests.RequestException):
            raise ProviderError(f"Deftrouter image request interrupted. {RECOVERY}") from None
        if response.status_code != 200:
            raise ApiError("Deftrouter image", response.status_code, RECOVERY)
        try:
            data = response.json()["data"][0]["b64_json"]
            return image_from_bytes(base64.b64decode(data, validate=True)).convert("RGB")
        except (KeyError, IndexError, TypeError, ValueError, OSError):
            raise ProviderError(f"Deftrouter returned no readable image. {RECOVERY}") from None
