import csv
import json

import pymupdf
from PIL import Image

from tomeloot.cli import main
from tomeloot.config import load_config
from tomeloot.pdf import DocumentIndex, extract_assets, parse_pages


def _rows(book_dir):
    with (book_dir / "manifest.csv").open(encoding="utf-8-sig") as fh:
        return {r["id"]: r for r in csv.DictReader(fh)}


def test_extraction_and_context(sample_pdf, tmp_path):
    cfg = load_config(None, [])
    doc = pymupdf.open(sample_pdf)
    index = DocumentIndex(doc, cfg)
    assert index.title == "The Sunken Temple of Ys"
    assert index.character_candidates()[:2] == ["Captain Vela Thorne", "Brother Aldous"]
    assert "Map 1: The Sunken Temple" in index.place_candidates()
    assets = extract_assets(doc, index, cfg, tmp_path, parse_pages("", len(doc)))
    by_id = {a.id: a for a in assets}
    # logo repeated on every page and the tiny icon are skipped
    assert sorted(by_id) == ["p002_01", "p003_01", "p004_01", "p005_01"]
    assert by_id["p002_01"].caption == "Map 1: The Sunken Temple"
    assert "Entrance" in by_id["p002_01"].nearby_text  # label printed on the map
    assert by_id["p003_01"].page_names[0] == "Captain Vela Thorne"
    assert by_id["p004_01"].has_alpha and not by_id["p003_01"].has_alpha
    assert Image.open(tmp_path / by_id["p004_01"].original).mode == "RGBA"


def test_offline_run_then_edit_manifest(sample_pdf, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    flags = ["--vision", "heuristic", "--map-upscale", "none", "--portrait-upscale", "none",
             "--portrait-background", "none"]
    assert main(["run", str(sample_pdf), "-o", "out", *flags]) == 0
    book = tmp_path / "out" / "sample"
    rows = _rows(book)
    assert rows["p002_01"]["type"] == "map" and rows["p002_01"]["name"] == "The Sunken Temple"
    assert rows["p003_01"]["outputs"] == "npcs/Captain_Vela_Thorne.png"
    assert rows["p005_01"]["keep"] == "no"
    assert (book / "maps" / "The_Sunken_Temple.webp").is_file()

    # the user fixes a name and keeps the scene as a map, in Excel style (semicolons)
    text = (book / "manifest.csv").read_text(encoding="utf-8-sig")
    lines = list(csv.reader(text.splitlines()))
    header = lines[0]
    for row in lines[1:]:
        if row[0] == "p003_01":
            row[header.index("name")] = "Vela Thorne, Harbour Captain"
        if row[0] == "p005_01":
            row[header.index("keep")] = "yes"
            row[header.index("type")] = "map"
            row[header.index("name")] = "Coast Road"
    with (book / "manifest.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        csv.writer(fh, delimiter=";").writerows(lines)

    assert main(["process", str(book), *flags]) == 0
    rows = _rows(book)
    assert rows["p003_01"]["outputs"] == "npcs/Vela_Thorne,_Harbour_Captain.png"
    assert rows["p005_01"]["outputs"] == "maps/Coast_Road.webp"
    assert rows["p002_01"]["status"].startswith("done")

    # a re-scan keeps the manual edits and the finished outputs
    assert main(["scan", str(sample_pdf), "-o", "out", *flags]) == 0
    rows = _rows(book)
    assert rows["p003_01"]["name"] == "Vela Thorne, Harbour Captain"
    assert (rows["p005_01"]["keep"], rows["p005_01"]["type"]) == ("yes", "map")
    assert rows["p002_01"]["outputs"] == "maps/The_Sunken_Temple.webp"


def test_resume_skips_finished(sample_pdf, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    flags = ["--vision", "heuristic", "--map-upscale", "none", "--portrait-upscale", "none",
             "--portrait-background", "none", "-o", "out"]
    assert main(["run", str(sample_pdf), *flags]) == 0
    out = tmp_path / "out" / "sample" / "npcs" / "Captain_Vela_Thorne.png"
    mtime = out.stat().st_mtime_ns
    assert main(["process", str(tmp_path / "out" / "sample"), "--vision", "heuristic", "--map-upscale", "none",
                 "--portrait-upscale", "none", "--portrait-background", "none"]) == 0
    assert out.stat().st_mtime_ns == mtime


def test_all_remote_providers(sample_pdf, tmp_path, monkeypatch, fake_api, api_overrides):
    """vision: OpenRouter, map upscale: Runware, portrait upscale: MuAPI, background: Runware."""
    monkeypatch.chdir(tmp_path)
    sets = [x for o in api_overrides for x in ("--set", o)]
    rc = main(["run", str(sample_pdf), "-o", "out", "--vision", "openrouter", "--map-upscale", "runware",
               "--portrait-upscale", "muapi", "--portrait-background", "runware",
               "--set", "maps.upscale.factor=3", "--set", "portraits.background.skip_if_transparent=false", *sets])
    assert rc == 0
    book = tmp_path / "out" / "sample"
    rows = _rows(book)
    assert rows["p002_01"]["name"] == "The Sunken Temple" and rows["p002_01"]["type"] == "map"
    assert rows["p003_01"]["name"] == "Captain Vela Thorne"
    assert rows["p004_01"]["name"] == "Brother Aldous"
    assert rows["p005_01"]["type"] == "scene" and rows["p005_01"]["keep"] == "no"
    # factor 3 on Runware: sent as 4 (allowed 2/4), then resized to exactly 3x
    assert Image.open(book / "maps" / "The_Sunken_Temple.webp").size == (3600, 2700)
    vela = Image.open(book / "npcs" / "Captain_Vela_Thorne.png")
    assert vela.mode == "RGBA" and vela.size == (2400, 3200)  # MuAPI 2x, resized to the 4x target
    assert vela.getpixel((5, 5))[3] == 0  # background cut out
    assert float(rows["p002_01"]["cost"]) > 0
    assert not fake_api.state.leaked_key_to_cdn
    # the vision request had the thumbnail and the page preview
    images = [p for p in fake_api.state.vision_bodies[0]["messages"][1]["content"] if p["type"] == "image_url"]
    assert len(images) == 2
    # vision results are cached: a second scan makes no new chat calls
    n_chat = sum(1 for m, p in fake_api.state.calls if p.endswith("/chat/completions"))
    assert main(["scan", str(sample_pdf), "-o", "out", "--vision", "openrouter", *sets]) == 0
    assert sum(1 for m, p in fake_api.state.calls if p.endswith("/chat/completions")) == n_chat
    assert list(book.glob("manifest.backup-*.csv"))


def test_muapi_background_and_runware_upscale(sample_pdf, tmp_path, monkeypatch, fake_api, api_overrides):
    monkeypatch.chdir(tmp_path)
    sets = [x for o in api_overrides for x in ("--set", o)]
    rc = main(["run", str(sample_pdf), "-o", "out", "--pages", "3", "--vision", "heuristic",
               "--portrait-upscale", "runware", "--portrait-background", "muapi",
               "--set", 'portraits.order="remove_then_upscale"', "--set", "portraits.upscale.factor=2", *sets])
    assert rc == 0
    img = Image.open(tmp_path / "out" / "sample" / "npcs" / "Captain_Vela_Thorne.png")
    assert img.size == (1200, 1600) and img.mode == "RGBA" and img.getpixel((3, 3))[3] == 0
    assert any("/muapi/api/v1/ai-background-remover" in p for _, p in fake_api.state.calls)


def test_vision_falls_back_when_json_schema_refused(sample_pdf, tmp_path, monkeypatch, fake_api, api_overrides):
    monkeypatch.chdir(tmp_path)
    fake_api.state.reject_json_schema = True
    sets = [x for o in api_overrides for x in ("--set", o)]
    rc = main(["scan", str(sample_pdf), "-o", "out", "--pages", "2", "--vision", "openrouter", *sets])
    assert rc == 0
    rows = _rows(tmp_path / "out" / "sample")
    assert rows["p002_01"]["name"] == "The Sunken Temple"
    formats = [b.get("response_format", {}).get("type") for b in fake_api.state.vision_bodies]
    assert formats[:2] == ["json_schema", "json_object"]


def test_missing_key_is_a_clean_error(sample_pdf, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    rc = main(["scan", str(sample_pdf), "-o", "out", "--vision", "openrouter"])
    assert rc == 2
    assert "OPENROUTER_API_KEY" in capsys.readouterr().err


def test_manifest_json_has_book_context(sample_pdf, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["scan", str(sample_pdf), "-o", "out", "--vision", "heuristic"]) == 0
    data = json.loads((tmp_path / "out" / "sample" / "manifest.json").read_text())
    assert data["book"] == "The Sunken Temple of Ys"
    assert "Captain Vela Thorne" in data["characters"]
    assert all("bbox" in a and "nearby_text" in a for a in data["assets"])
