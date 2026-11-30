"""The API layer (tomeloot.api) and the providers it registers, MixRoute in particular."""

import csv
import json

import pytest

from fake_server import BASE_PATHS, KEY
from tomeloot.api import SERVICES, ApiClient, ChatClient, MuapiClient, connect, providers_for
from tomeloot.cli import main
from tomeloot.config import DEFAULTS, api_key_envs, load_config, provider_options
from tomeloot.errors import ConfigError
from tomeloot.imaging.remote import BACKDROP_PAINTERS, BACKGROUND_REMOVERS, UPSCALERS

NO_IMAGE_STEPS = ["--map-upscale", "none", "--portrait-upscale", "none", "--portrait-background", "none",
                  "--portrait-backdrop", "none"]


def _rows(book_dir):
    with (book_dir / "manifest.csv").open(encoding="utf-8-sig") as fh:
        return {r["id"]: r for r in csv.DictReader(fh)}


def _lower(headers: dict) -> dict:
    return {k.lower(): v for k, v in headers.items()}


# ---------------------------------------------------------------- registry
def test_every_service_is_wired_up():
    """Adding a provider to api.SERVICES needs a config table, an adapter per image step and a fake."""
    assert providers_for("vision") == ("openrouter", "mixroute")
    for name, service in SERVICES.items():
        assert {"api_key_env", "base_url"} <= set(DEFAULTS[name]), name
        assert name in BASE_PATHS, f"tests/fake_server.py has no stand-in for {name}"
        if "vision" in service.kinds:
            assert issubclass(service.client, ChatClient), name
        if "upscale" in service.kinds:
            assert name in UPSCALERS, name
        if "background" in service.kinds:
            assert name in BACKGROUND_REMOVERS, name
        if "backdrop" in service.kinds:
            assert name in BACKDROP_PAINTERS, name
    assert len(set(api_key_envs().values())) == len(SERVICES)  # every API has its own key


def test_api_client_auth_and_urls():
    c = ApiClient("https://api.example.com/v1/", "k")
    assert c.headers == {"Authorization": "Bearer k"}
    assert c.url("/chat/completions") == "https://api.example.com/v1/chat/completions"
    assert c.url() == "https://api.example.com/v1"
    assert ApiClient("http://localhost:1234/v1").headers == {}
    assert MuapiClient(key="k").headers == {"x-api-key": "k"}


def test_connect_builds_each_client_from_its_settings(monkeypatch):
    for env in api_key_envs().values():
        monkeypatch.setenv(env, "k")
    cfg = load_config(None, [])
    mix = connect("mixroute", provider_options(cfg, "mixroute", "vision"))
    assert type(mix) is ChatClient and mix.base_url == "https://api.mixroute.ai/v1"
    assert _lower(mix.headers) == {"authorization": "Bearer k"}  # no OpenRouter attribution headers
    router = connect("openrouter", provider_options(cfg, "openrouter", "vision"))
    assert router.headers["X-Title"] == "tomeloot"
    assert connect("muapi", provider_options(cfg, "muapi", "upscale")).poll_interval == 3
    with pytest.raises(ConfigError, match="not a remote API"):
        connect("local", {})
    monkeypatch.setenv("MIXROUTE_API_KEY", "")
    with pytest.raises(ConfigError, match="MIXROUTE_API_KEY"):
        connect("mixroute", provider_options(cfg, "mixroute", "vision"))


# ---------------------------------------------------------------- MixRoute
def test_mixroute_vision(sample_pdf, tmp_path, monkeypatch, fake_api, api_overrides):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENROUTER_API_KEY", "not-this-one")  # MixRoute must use its own key
    sets = [x for o in api_overrides for x in ("--set", o)]
    assert main(["scan", str(sample_pdf), "-o", "out", "--vision", "mixroute", *sets]) == 0
    book = tmp_path / "out" / "sample"
    rows = _rows(book)
    assert (rows["p002_01"]["type"], rows["p002_01"]["name"]) == ("map", "The Sunken Temple")
    assert (rows["p003_01"]["type"], rows["p003_01"]["name"]) == ("npc", "Captain Vela Thorne")
    chat_calls = [p for _, p in fake_api.state.calls if p.endswith("/chat/completions")]
    assert chat_calls and all(p == "/mixroute/v1/chat/completions" for p in chat_calls)
    headers = _lower(fake_api.state.vision_headers[0])
    assert headers["authorization"] == f"Bearer {KEY}"
    assert "x-title" not in headers and "http-referer" not in headers
    body = fake_api.state.vision_bodies[0]
    assert body["model"] == DEFAULTS["mixroute"]["model"]
    assert body["response_format"]["type"] == "json_schema"
    meta = json.loads((book / "manifest.json").read_text(encoding="utf-8"))
    assert meta["vision"] == f"mixroute:{DEFAULTS['mixroute']['model']}"


def test_mixroute_missing_key_is_a_clean_error(sample_pdf, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MIXROUTE_API_KEY", "")
    assert main(["scan", str(sample_pdf), "-o", "out", "--vision", "mixroute"]) == 2
    assert "MIXROUTE_API_KEY" in capsys.readouterr().err


def test_init_and_check_know_every_service(tmp_path, monkeypatch, capsys):
    (tmp_path / "proj").mkdir()
    assert main(["init", str(tmp_path / "proj" / "tomeloot.toml")]) == 0
    env_file = (tmp_path / "proj" / ".env").read_text(encoding="utf-8")
    assert all(f"\n{var}=\n" in env_file for var in api_key_envs().values())

    monkeypatch.chdir(tmp_path)
    for var in api_key_envs().values():
        monkeypatch.setenv(var, "")
    capsys.readouterr()
    assert main(["check", "--vision", "mixroute", *NO_IMAGE_STEPS]) == 1
    out = capsys.readouterr().out
    assert "MIXROUTE_API_KEY is not set" in out and "https://mixroute.ai/docs" in out
    monkeypatch.setenv("MIXROUTE_API_KEY", "k")
    assert main(["check", "--vision", "mixroute", *NO_IMAGE_STEPS]) == 0
    assert DEFAULTS["mixroute"]["model"] in capsys.readouterr().out
