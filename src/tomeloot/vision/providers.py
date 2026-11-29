"""Vision providers: OpenRouter, a local OpenAI-compatible server, or a no-AI heuristic."""

from __future__ import annotations

import re
from dataclasses import dataclass

from PIL import Image

from tomeloot.config import api_key, provider_options
from tomeloot.models import Asset, Classification
from tomeloot.naming import clean_name
from tomeloot.utils import ProviderError, check_response, http_request, log, new_session, to_data_uri
from tomeloot.vision.prompt import SCHEMA, SYSTEM, parse_json_loose


@dataclass
class VisionRequest:
    asset: Asset
    prompt: str
    image: Image.Image  # thumbnail of the asset
    page_preview: Image.Image | None = None


class OpenAICompatibleVision:
    """Chat Completions with image parts. Works with OpenRouter, Ollama, LM Studio, llama.cpp, vLLM."""

    def __init__(self, name: str, base_url: str, model: str, key: str, *, structured_output: bool = True,
                 temperature: float = 0, max_tokens: int = 2000, timeout: float = 120,
                 extra_headers: dict | None = None, extra_body: dict | None = None):
        self.name = name
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.key = key
        self.structured = structured_output
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.extra_headers = extra_headers or {}
        self.extra_body = extra_body or {}
        self.session = new_session()
        self._format_mode = "json_schema" if structured_output else "none"

    @property
    def cache_key(self) -> str:
        return f"{self.name}:{self.model}"

    def _body(self, req: VisionRequest, format_mode: str) -> dict:
        content: list[dict] = [{"type": "text", "text": req.prompt}]
        content.append({"type": "image_url", "image_url": {"url": to_data_uri(req.image, prefer="JPEG")}})
        if req.page_preview is not None:
            content.append({"type": "text", "text": "Preview of the whole page (image outlined in red):"})
            content.append({"type": "image_url", "image_url": {"url": to_data_uri(req.page_preview, prefer="JPEG")}})
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if format_mode == "json_schema":
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "tomeloot_asset", "strict": True, "schema": SCHEMA}}
        elif format_mode == "json_object":
            body["response_format"] = {"type": "json_object"}
        body.update(self.extra_body)
        return body

    def classify(self, req: VisionRequest) -> Classification:
        headers = {"Authorization": f"Bearer {self.key}", **self.extra_headers}
        mode = self._format_mode
        while True:
            resp = http_request(self.session, "POST", self.url, json=self._body(req, mode), headers=headers,
                                timeout=self.timeout)
            if resp.status_code in (400, 422) and mode != "none":
                # maybe the model does not support this response_format: step down and retry
                log.debug("%s: HTTP %s with response_format %s (%s), retrying without", self.name,
                          resp.status_code, mode, resp.text[:200])
                mode = "json_object" if mode == "json_schema" else "none"
                continue
            data = check_response(resp, f"{self.name} vision")
            break
        if mode != self._format_mode:
            # Only now is it known that the format was the problem. A 400 for another reason (a bad
            # image, say) fails in every mode and must not switch structured output off for the run.
            log.info("%s: %s does not accept response_format %s, using %s from now on", self.name,
                     self.model, self._format_mode, mode)
            self._format_mode = mode
        if "error" in data:
            raise ProviderError(f"{self.name}: {data['error']}")
        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"{self.name}: unexpected reply {str(data)[:300]}") from exc
        content = message.get("content") or ""
        if isinstance(content, list):  # some servers return content parts
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        try:
            parsed = parse_json_loose(content)
        except ValueError as exc:
            raise ProviderError(f"{self.name}: could not read JSON from reply: {content[:300]}") from exc
        return Classification.coerce(parsed)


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


def make_vision_provider(cfg: dict):
    provider = cfg["vision"]["provider"]
    if provider == "heuristic":
        return HeuristicVision()
    if provider == "openrouter":
        opts = provider_options(cfg, "openrouter", "vision", cfg["vision"])
        headers = {"HTTP-Referer": "https://github.com/tomeloot/tomeloot", "X-Title": "tomeloot"}
        return OpenAICompatibleVision(
            "openrouter", opts["base_url"], opts["model"], api_key(opts, "openrouter"),
            structured_output=bool(opts.get("structured_output", True)),
            temperature=float(opts.get("temperature", 0)), max_tokens=int(opts.get("max_tokens", 2000)),
            timeout=float(opts.get("timeout", 120)), extra_headers=headers, extra_body=opts.get("extra_body"))
    if provider == "local":
        opts = provider_options(cfg, "local", "vision", cfg["vision"])
        return OpenAICompatibleVision(
            "local", opts["base_url"], opts["model"], str(opts.get("api_key") or "local"),
            structured_output=bool(opts.get("structured_output", True)),
            temperature=float(opts.get("temperature", 0)), max_tokens=int(opts.get("max_tokens", 2000)),
            timeout=float(opts.get("timeout", 300)), extra_body=opts.get("extra_body"))
    raise ProviderError(f"unknown vision provider {provider!r}")
