"""Everything that talks to a remote API.

    http.py      ApiClient (base URL, key, timeout, session), retries, ApiError
    chat.py      ChatClient: OpenAI-compatible Chat Completions (OpenRouter, MixRoute, local servers)
    runware.py   RunwareClient: Runware tasks
    deftrouter.py DeftrouterClient: one synchronous image request
    muapi.py     MuapiClient: MuAPI upload / submit / poll
    services.py  SERVICES: which provider name uses which client, for which steps

The steps themselves (what to ask a vision model, which Runware task to send) are in
``tomeloot.vision`` and ``tomeloot.imaging``; they get a ready client from ``connect``.

Adding a provider:
  1. Reuse a client (any OpenAI-compatible API is a ChatClient) or subclass ApiClient.
  2. Add a Service to SERVICES.
  3. Add a table for it to config.DEFAULTS with at least ``api_key_env`` and ``base_url``.
  4. For image steps, add an adapter in imaging/remote.py (UPSCALERS, BACKGROUND_REMOVERS, BACKDROP_PAINTERS).
The command-line choices, ``tomeloot check`` and the .env written by ``tomeloot init`` follow.
"""

from tomeloot.api.chat import ChatClient
from tomeloot.api.deftrouter import DeftrouterClient
from tomeloot.api.http import ApiClient, ApiError, check_response, http_request, new_session
from tomeloot.api.muapi import MuapiClient
from tomeloot.api.runware import RunwareClient
from tomeloot.api.services import KINDS, SERVICES, Service, api_key, connect, providers_for

__all__ = ["ApiClient", "ApiError", "ChatClient", "DeftrouterClient", "KINDS", "MuapiClient", "RunwareClient",
           "SERVICES", "Service", "api_key", "check_response", "connect", "http_request", "new_session", "providers_for"]
