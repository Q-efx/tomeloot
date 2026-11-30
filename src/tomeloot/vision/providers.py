"""Vision providers: a chat model behind an OpenAI-compatible API (OpenRouter, MixRoute, a local
server), or a no-AI heuristic."""

from __future__ import annotations

import re
from dataclasses import dataclass

from PIL import Image

from tomeloot.api import ApiError, ChatClient, connect
from tomeloot.config import provider_options
from tomeloot.errors import ProviderError
from tomeloot.models import Asset, Classification
from tomeloot.naming import clean_name
from tomeloot.utils import log, to_data_uri
from tomeloot.vision.prompt import SCHEMA, SYSTEM, parse_json_loose
from tomeloot.vision.scene import SCENE_SCHEMA, SCENE_SYSTEM, Scene, fallback_scene


@dataclass
class VisionRequest:
    asset: Asset
    prompt: str
    image: Image.Image  # thumbnail of the asset
    page_preview: Image.Image | None = None


class OpenAICompatibleVision:
    """Asks a vision model through any OpenAI-compatible Chat Completions API (see ``api.ChatClient``)."""

    def __init__(self, name: str, client: ChatClient, model: str, *, structured_output: bool = True,
                 temperature: float = 0, max_tokens: int = 2000, extra_body: dict | None = None):
        self.name = name
        self.client = client
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.extra_body = extra_body or {}
        self._format_mode = "json_schema" if structured_output else "none"

    @property
    def cache_key(self) -> str:
        return f"{self.name}:{self.model}"

    def _body(self, req: VisionRequest, format_mode: str, system: str = SYSTEM, schema: dict = SCHEMA,
              schema_name: str = "tomeloot_asset") -> dict:
        content: list[dict] = [{"type": "text", "text": req.prompt}]
        content.append({"type": "image_url", "image_url": {"url": to_data_uri(req.image, prefer="JPEG")}})
        if req.page_preview is not None:
            content.append({"type": "text", "text": "Preview of the whole page (image outlined in red):"})
            content.append({"type": "image_url", "image_url": {"url": to_data_uri(req.page_preview, prefer="JPEG")}})
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if format_mode == "json_schema":
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": schema_name, "strict": True, "schema": schema}}
        elif format_mode == "json_object":
            body["response_format"] = {"type": "json_object"}
        body.update(self.extra_body)
        return body

    def classify(self, req: VisionRequest) -> Classification:
        return Classification.coerce(self._ask(req, SYSTEM, SCHEMA, "tomeloot_asset", "vision"))

    def describe_scene(self, req: VisionRequest) -> Scene:
        """Framing and background prompt for a portrait's backdrop (see ``vision.scene``)."""
        return Scene.coerce(self._ask(req, SCENE_SYSTEM, SCENE_SCHEMA, "tomeloot_scene", "scene"))

    def _ask(self, req: VisionRequest, system: str, schema: dict, schema_name: str, what: str) -> dict:
        mode = self._format_mode
        while True:
            try:
                content = self.client.complete(self._body(req, mode, system, schema, schema_name),
                                               f"{self.name} {what}")
                break
            except ApiError as exc:
                if exc.status not in (400, 422) or mode == "none":
                    raise
                # maybe the model does not support this response_format: step down and retry
                log.debug("%s: HTTP %s with response_format %s (%s), retrying without", self.name,
                          exc.status, mode, exc.text[:200])
                mode = "json_object" if mode == "json_schema" else "none"
        if mode != self._format_mode:
            # Only now is it known that the format was the problem. A 400 for another reason (a bad
            # image, say) fails in every mode and must not switch structured output off for the run.
            log.info("%s: %s does not accept response_format %s, using %s from now on", self.name,
                     self.model, self._format_mode, mode)
            self._format_mode = mode
        try:
            return parse_json_loose(content)
        except ValueError as exc:
            hint = ""
            if not content:  # hybrid reasoning models can spend the whole budget thinking
                hint = (" (empty reply: if the model reasons by default, turn reasoning off with extra_body or "
                        "raise max_tokens)")
            raise ProviderError(f"{self.name}: could not read JSON from reply: {content[:300]}{hint}") from exc


_MAP_WORDS = re.compile(r"\b(map|floor ?plan|battle ?map|level \d|dungeon|region|overview)\b", re.I)


class HeuristicVision:
    """No AI: uses captions, stat blocks and image shape. Free and offline, but much less accurate."""

    name = "heuristic"
    cache_key = "heuristic:v1"

    def classify(self, req: VisionRequest) -> Classification:
        a = req.asset
        bx0, by0, bx1, by1 = a.bbox
        area = (bx1 - bx0) * (by1 - by0)
        page_area = a.page_size[0] * a.page_size[1] if a.page_size else 612 * 792
        text = f"{a.caption}\n{a.heading}"
        if _MAP_WORDS.search(a.caption) or (_MAP_WORDS.search(text) and area > page_area * 0.25):
            name = a.caption if _MAP_WORDS.search(a.caption) else a.heading
            return Classification("map", clean_name(name), 0.5, "caption or heading mentions a map")
        portrait_shape = a.height >= a.width * 0.9 and area < page_area * 0.45
        if a.page_names and (portrait_shape or a.has_alpha):
            return Classification("npc", a.page_names[0], 0.4, "portrait-shaped image next to a named character")
        if a.has_alpha:
            return Classification("creature", "", 0.2, "cut-out image without a name nearby")
        return Classification("scene" if a.width > a.height else "other", clean_name(a.caption), 0.2,
                              "no map caption or character name nearby")

    def describe_scene(self, req: VisionRequest) -> Scene:
        return fallback_scene(req.asset)


def make_vision_provider(cfg: dict):
    provider = cfg["vision"]["provider"]
    if provider == "heuristic":
        return HeuristicVision()
    opts = provider_options(cfg, provider, "vision", cfg["vision"])
    if provider == "local":  # your own server: no account, any key it accepts
        client = ChatClient.from_options(opts, str(opts.get("api_key") or "local"))
    else:  # a remote API from api.SERVICES; ConfigError if its key is missing
        client = connect(provider, opts)
    if not isinstance(client, ChatClient):
        raise ProviderError(f"{provider} cannot be used for vision")
    return OpenAICompatibleVision(
        provider, client, opts["model"], structured_output=bool(opts.get("structured_output", True)),
        temperature=float(opts.get("temperature", 0)), max_tokens=int(opts.get("max_tokens", 2000)),
        extra_body=opts.get("extra_body"))
