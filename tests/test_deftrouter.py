"""Optional backdrop painting against the local HTTP stand-in."""

import csv

import pytest
from PIL import Image

from tomeloot.cli import main
from tomeloot.config import apply_cli_providers, load_config
from tomeloot.errors import ConfigError, ProviderError
from tomeloot.imaging import make_backdrop_painter


def test_backdrop_pipeline_and_resume(sample_pdf, tmp_path, monkeypatch, fake_api, api_overrides):
    monkeypatch.chdir(tmp_path)
    flags = ["--vision", "openrouter", "--map-upscale", "none", "--portrait-upscale", "none",
             "--portrait-background", "none", "--portrait-backdrop", "deftrouter"]
    flags += [x for option in api_overrides for x in ("--set", option)]
    assert main(["run", str(sample_pdf), "-o", "out", "--pages", "4", *flags]) == 0
    book = tmp_path / "out" / "sample"
    with Image.open(book / "npcs" / "Brother_Aldous_backdrop.webp") as image:
        assert image.size == (1365, 2048)
    with (book / "manifest.csv").open(encoding="utf-8-sig") as fh:
        row = next(csv.DictReader(fh))
    assert float(row["cost"]) == pytest.approx(0.019)
    calls = fake_api.state.deftrouter_images
    key, body = calls[0]
    assert key and len(body["image_urls"]) == 1
    assert body["image_urls"][0].startswith("data:image/png;base64,")
    assert (body["model"], body["resolution"], body["aspect_ratio"]) == ("nano-banana-3", "2K", "2:3")
    assert row["scene"] in body["prompt"]
    assert main(["process", str(book), *flags]) == 0
    assert len(calls) == 1  # a saved backdrop costs nothing on resume

    assert main(["process", str(book), *flags, "--set", 'deftrouter.backdrop.resolution="1K"']) == 0
    assert len(calls) == 2 and calls[1][0] != key and calls[1][1]["resolution"] == "1K"


def test_compose_never_sends_pixels(fake_api, api_overrides):
    cfg = load_config(None, [*api_overrides, 'portraits.backdrop.provider="deftrouter"',
                             'deftrouter.backdrop.resolution="4K"'])
    painter = make_backdrop_painter(cfg, cfg["portraits"]["backdrop"])
    prompt = "港口 auf dem Mond 🌙 " * 120
    size = painter.size("compose", (8, 10))
    image, cost = painter.paint("compose", prompt, size, Image.new("RGB", (20, 25)))
    assert image.mode == "RGB" and cost == pytest.approx(0.026)
    _, body = fake_api.state.deftrouter_images[0]
    assert body == {"model": "nano-banana-3", "prompt": prompt, "resolution": "4K",
                    "aspect_ratio": "4:5", "n": 1, "response_format": "b64_json"}


def test_pending_job_is_not_repeated(fake_api, api_overrides):
    cfg = load_config(None, [*api_overrides, 'portraits.backdrop.provider="deftrouter"'])
    painter = make_backdrop_painter(cfg, cfg["portraits"]["backdrop"])
    fake_api.state.backdrop_fail = True
    with pytest.raises(ProviderError, match="409.*History"):
        painter.paint("compose", "a harbour", painter.size("compose", (21, 9)))
    assert len(fake_api.state.deftrouter_images) == 1
    assert fake_api.state.deftrouter_images[0][1]["aspect_ratio"] == "21:9"


def test_off_by_default_and_missing_key(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert load_config()["portraits"]["backdrop"]["provider"] == "none"
    monkeypatch.delenv("DEFTROUTER_API_KEY", raising=False)
    cfg = load_config(None, ['portraits.backdrop.provider="deftrouter"'])
    with pytest.raises(ConfigError, match="DEFTROUTER_API_KEY"):
        make_backdrop_painter(cfg, cfg["portraits"]["backdrop"])
    apply_cli_providers(cfg, all_local=True)
    assert make_backdrop_painter(cfg, cfg["portraits"]["backdrop"]) is None


@pytest.mark.parametrize("option", ['portraits.backdrop.aspect="4:7"', 'deftrouter.backdrop.resolution="3K"'])
def test_bad_settings_fail_before_processing(option):
    with pytest.raises(ConfigError, match="Nano Banana 3"):
        load_config(None, ['portraits.backdrop.provider="deftrouter"', option])


def test_unreadable_output_is_not_retried(fake_api, api_overrides, monkeypatch):
    cfg = load_config(None, [*api_overrides, 'portraits.backdrop.provider="deftrouter"'])
    painter = make_backdrop_painter(cfg, cfg["portraits"]["backdrop"])
    monkeypatch.setattr("fake_server._png", lambda image: b"no image")
    with pytest.raises(ProviderError, match="no readable image"):
        painter.paint("compose", "harbour", painter.size("compose", (1, 8)))
    assert len(fake_api.state.deftrouter_images) == 1
