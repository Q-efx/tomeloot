"""The remote APIs tomeloot can use, and how to connect to each.

Each provider's settings (``api_key_env``, ``base_url``, model ...) live in its table in
``config.DEFAULTS``, so they can be changed in tomeloot.toml. This registry holds what cannot be
configured: which client class talks to the API and which steps it can run.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from tomeloot.api.chat import ChatClient
from tomeloot.api.deftrouter import DeftrouterClient
from tomeloot.api.http import ApiClient
from tomeloot.api.muapi import MuapiClient
from tomeloot.api.runware import RunwareClient
from tomeloot.errors import ConfigError

KINDS = ("vision", "upscale", "background", "backdrop")


@dataclass(frozen=True)
class Service:
    name: str  # provider name in tomeloot.toml and on the command line; also its config table
    label: str
    client: type[ApiClient]
    kinds: tuple[str, ...]  # steps it can run, from KINDS
    docs: str = ""
    headers: dict[str, str] = field(default_factory=dict)  # sent with every request to the API


SERVICES: dict[str, Service] = {s.name: s for s in (
    Service("openrouter", "OpenRouter", ChatClient, ("vision",), "https://openrouter.ai/docs",
            headers={"HTTP-Referer": "https://github.com/Q-efx/tomeloot", "X-Title": "tomeloot"}),
    Service("mixroute", "MixRoute", ChatClient, ("vision",), "https://mixroute.ai/docs"),
    Service("runware", "Runware", RunwareClient, ("upscale", "background", "backdrop"), "https://runware.ai/docs"),
    Service("deftrouter", "Deftrouter", DeftrouterClient, ("backdrop",), "https://deftrouter.com/help"),
    Service("muapi", "MuAPI", MuapiClient, ("upscale", "background"), "https://muapi.ai/docs"),
)}


def providers_for(kind: str) -> tuple[str, ...]:
    """Names of the remote APIs that can run this kind of step."""
    return tuple(name for name, s in SERVICES.items() if kind in s.kinds)


def api_key(opts: dict, provider: str) -> str:
    """The key from ``api_key`` in the config, or from the environment variable named by ``api_key_env``."""
    if opts.get("api_key"):
        return str(opts["api_key"])
    env = opts.get("api_key_env", "")
    key = os.environ.get(env, "") if env else ""
    if not key:
        raise ConfigError(f"{provider}: set the {env} environment variable (or put it in a .env file)")
    return key


def connect(provider: str, opts: dict) -> ApiClient:
    """The API client for ``provider``, built from its merged settings (``config.provider_options``).

    Raises ConfigError when the API key is missing.
    """
    service = SERVICES.get(provider)
    if service is None:
        raise ConfigError(f"{provider!r} is not a remote API; known: {', '.join(SERVICES)}")
    return service.client.from_options(opts, api_key(opts, provider), headers=service.headers)
