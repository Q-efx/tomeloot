import pytest
from PIL import Image

from tomeloot.config import DEFAULTS, ConfigError, load_config, parse_set, provider_options
from tomeloot.imaging import Passthrough, upscale_step
from tomeloot.models import Classification
from tomeloot.naming import NameRegistry, clean_name, safe_filename
from tomeloot.pdf.extract import parse_pages
from tomeloot.vision.prompt import parse_json_loose


def test_clean_name_strips_numbering():
    assert clean_name("Map 3: The Sunken Temple") == "The Sunken Temple"
    assert clean_name("Area 12. Flooded Nave") == "Flooded Nave"
    assert clean_name("  “Captain Vela Thorne”  ") == "Captain Vela Thorne"
    assert clean_name("Mapmaker Joss") == "Mapmaker Joss"


def test_safe_filename():
    assert safe_filename('Vela: "The" Thorne?') == "Vela_The_Thorne"
    assert safe_filename("Brother Aldous", space=" ") == "Brother Aldous"
    assert safe_filename("CON") == "CON_"
    assert safe_filename("Ærendil the Élf") == "Ærendil_the_Élf"


def test_registry_makes_unique_names():
    reg = NameRegistry({"naming": DEFAULTS["naming"]}, "book")
    a = reg.stem("npcs", name="Guard", type="npc", page=3, index=1)
    b = reg.stem("npcs", name="guard", type="npc", page=4, index=1)
    c = reg.stem("maps", name="Guard", type="map", page=5, index=1)
    unknown = reg.stem("npcs", name="", type="npc", page=7, index=2)
    assert (a, b, c, unknown) == ("Guard", "guard_2", "Guard", "npc_p007_02")


def test_parse_pages():
    assert parse_pages("", 5) == [0, 1, 2, 3, 4]
    assert parse_pages("2-3,5", 5) == [1, 2, 4]
    assert parse_pages("4-", 5) == [3, 4]
    assert parse_pages("9", 5) == []


def test_parse_json_loose():
    assert parse_json_loose('{"type": "map"}') == {"type": "map"}
    assert parse_json_loose('Here:\n```json\n{"type": "npc", "name": "A"}\n```') == {"type": "npc", "name": "A"}
    assert parse_json_loose('thinking {"x": 1} ... final {"type": "scene"}') == {"type": "scene"}
    with pytest.raises(ValueError):
        parse_json_loose("no json here")


def test_classification_coerce():
    c = Classification.coerce({"type": "Portrait", "name": " Vela ", "confidence": "1.7"})
    assert (c.type, c.name, c.confidence) == ("npc", "Vela", 1.0)
    assert Classification.coerce({"type": "weird"}).type == "other"


def test_parse_set_and_overrides(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert parse_set("maps.upscale.factor=2") == (["maps", "upscale", "factor"], 2)
    assert parse_set("local.upscale.model=foo.pth") == (["local", "upscale", "model"], "foo.pth")
    cfg = load_config(None, ["portraits.upscale.provider=muapi", "vision.provider=heuristic"])
    assert cfg["portraits"]["upscale"]["provider"] == "muapi"
    with pytest.raises(ConfigError):
        load_config(None, ["vision.provider=runware"])


def test_provider_options_merge_order(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "tomeloot.toml").write_text(
        '[runware.upscale]\nmodel = "global-model"\n'
        '[portraits.upscale]\nprovider = "runware"\n[portraits.upscale.runware]\nmodel = "portrait-model"\n')
    cfg = load_config()
    assert provider_options(cfg, "runware", "upscale", cfg["portraits"]["upscale"])["model"] == "portrait-model"
    assert provider_options(cfg, "runware", "upscale", cfg["maps"]["upscale"])["model"] == "global-model"
    opts = provider_options(cfg, "runware", "background")
    assert opts["base_url"] == "https://api.runware.ai/v1" and opts["model"] == "runware:112@5"
    assert provider_options(cfg, "local", "vision")["model"] == "qwen3-vl:8b"


class FixedScale:
    """Pretend model that always upscales 4x, whatever factor is asked."""

    def upscale(self, img, factor):
        return img.resize((img.width * 4, img.height * 4)), 0.01


def test_upscale_step_limits_and_alpha():
    img = Image.new("RGBA", (100, 50), (255, 0, 0, 0))
    img.paste((0, 0, 255, 255), (25, 0, 75, 50))
    out, cost, note = upscale_step(img, FixedScale(), {"factor": 2, "skip_above": 0, "max_side": 0})
    assert out.size == (200, 100) and out.mode == "RGBA" and cost == 0.01
    assert out.getpixel((5, 5))[3] == 0 and out.getpixel((100, 50))[3] == 255
    out, _, _ = upscale_step(img, FixedScale(), {"factor": 4, "max_side": 300})
    assert max(out.size) == 300
    same, _, note = upscale_step(img, FixedScale(), {"factor": 4, "skip_above": 100})
    assert same is img and "skipped" in note
    same, _, note = upscale_step(img, Passthrough(), {"factor": 4})
    assert same is img
