"""Image steps on remote APIs: turn "upscale this" / "cut this out" into a Runware task or a MuAPI job.

Connections, auth, retries, polling and downloads are handled by the clients in ``tomeloot.api``.
"""

from __future__ import annotations

from PIL import Image

from tomeloot.api.muapi import MuapiClient
from tomeloot.api.runware import RunwareClient
from tomeloot.utils import log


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
