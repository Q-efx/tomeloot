"""OpenAI-compatible Chat Completions: OpenRouter, MixRoute, Ollama, LM Studio, llama.cpp server, vLLM ..."""

from __future__ import annotations

from tomeloot.api.http import ApiClient
from tomeloot.errors import ProviderError


class ChatClient(ApiClient):
    def complete(self, body: dict, what: str = "chat") -> str:
        """POST ``/chat/completions`` and return the text of the first choice.

        An HTTP error status raises ApiError, so callers can look at ``status`` and retry with a
        different request (for example without ``response_format``).
        """
        data = self.call("POST", "chat/completions", json=body, what=what)
        if isinstance(data, dict) and "error" in data:  # some gateways report errors with HTTP 200
            raise ProviderError(f"{what}: {data['error']}")
        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"{what}: unexpected reply {str(data)[:300]}") from exc
        content = message.get("content") or ""
        if isinstance(content, list):  # some servers return content parts
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        return content
