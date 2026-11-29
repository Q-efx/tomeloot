"""One test per bug that was found by review and fixed."""

import csv
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest
import requests
from PIL import Image

from make_sample_pdf import _jpg, html, make_portrait
from tomeloot.api.http import http_request
from tomeloot.api.muapi import _cost_usd
from tomeloot.cli import main
from tomeloot.config import load_config, provider_options
from tomeloot.errors import ProviderError
from tomeloot.models import Asset
from tomeloot.pdf import DocumentIndex, extract_assets
from tomeloot.utils import save_image, with_ext
from tomeloot.vision import VisionRequest, make_vision_provider

OFFLINE = ["--vision", "heuristic", "--map-upscale", "none", "--portrait-upscale", "none",
           "--portrait-background", "none"]


def _rows(book_dir):
    with (book_dir / "manifest.csv").open(encoding="utf-8-sig") as fh:
        return {r["id"]: r for r in csv.DictReader(fh)}


def _edit_csv(book_dir, edits: dict, encoding="utf-8-sig", delimiter=","):
    rows = list(_rows(book_dir).values())
    for r in rows:
        r.update(edits.get(r["id"], {}))
    with (book_dir / "manifest.csv").open("w", newline="", encoding=encoding) as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]), delimiter=delimiter)
        w.writeheader()
        w.writerows(rows)


def _assets(book_dir):
    return {a["id"]: a for a in json.loads((book_dir / "manifest.json").read_text(encoding="utf-8"))["assets"]}


STATBLOCK = ('<p style="font-weight:bold; font-size:13pt">Captain Vela Thorne</p>'
             "<p><i>Medium humanoid (human), lawful neutral</i></p><p><b>Armor Class</b> 15</p>"
             "<p><b>Hit Points</b> 58</p><p><b>Languages</b> Common, Elvish</p><p><b>Challenge</b> 3 (700 XP)</p>")


# ---------------------------------------------------------------- file names
def test_names_with_dots_keep_their_full_file_name(sample_pdf, tmp_path, monkeypatch):
    assert with_ext(Path("npcs/Dr._Vela_Thorne"), "png") == Path("npcs/Dr._Vela_Thorne.png")
    assert save_image(Image.new("RGB", (4, 4)), tmp_path / "St. Cuthbert", "JPEG").name == "St. Cuthbert.jpg"

    monkeypatch.chdir(tmp_path)
    assert main(["scan", str(sample_pdf), "-o", "out", *OFFLINE]) == 0
    book = tmp_path / "out" / "sample"
    _edit_csv(book, {"p003_01": {"name": "Dr. Vela Thorne"}, "p004_01": {"name": "Dr. Aldous"}})
    assert main(["process", str(book), *OFFLINE]) == 0
    rows = _rows(book)
    assert rows["p003_01"]["outputs"] == "npcs/Dr._Vela_Thorne.png"
    assert rows["p004_01"]["outputs"] == "npcs/Dr._Aldous.png"
    assert sorted(p.name for p in (book / "npcs").iterdir()) == ["Dr._Aldous.png", "Dr._Vela_Thorne.png"]
    # and the finished files are recognised on the next run
    mtime = (book / "npcs" / "Dr._Aldous.png").stat().st_mtime_ns
    assert main(["process", str(book), *OFFLINE]) == 0
    assert (book / "npcs" / "Dr._Aldous.png").stat().st_mtime_ns == mtime


# ---------------------------------------------------------------- PDF reading
def test_page_background_image_does_not_hide_the_text(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_image(page.rect, stream=_jpg(Image.new("RGB", (612, 792), (240, 230, 200))))
    html(page, (60, 50, 550, 90), "The Harbour Watch", size=18, bold_all=True)
    page.insert_image(pymupdf.Rect(60, 110, 270, 390), stream=_jpg(make_portrait()))
    html(page, (290, 110, 552, 400), STATBLOCK)
    doc.save(tmp_path / "bg.pdf")
    doc = pymupdf.open(tmp_path / "bg.pdf")
    index = DocumentIndex(doc, load_config(None, []))
    assert [h.text for h in index.headings[0]][0] == "The Harbour Watch"
    # also: the "Languages" line above "Challenge" is not taken for a character
    assert index.statblock_names[0] == ["Captain Vela Thorne"]


def test_images_in_a_shared_resource_dictionary_are_not_repeats(tmp_path):
    doc = pymupdf.open()
    for i in range(5):
        page = doc.new_page(width=612, height=792)
        page.insert_image(pymupdf.Rect(60, 110, 270, 390), stream=_jpg(make_portrait(bg=(10 * i, 70, 140))))
    xrefs = [doc[i].get_images()[0][0] for i in range(5)]
    shared = "<</XObject<<" + "".join(f"/Im{i} {x} 0 R" for i, x in enumerate(xrefs)) + ">>>>"
    for i in range(5):  # every page lists all five images but draws only its own
        page = doc[i]
        doc.xref_set_key(page.xref, "Resources", shared)
        contents = page.get_contents()
        doc.update_stream(contents[0], f"q 210 0 0 280 60 402 cm /Im{i} Do Q".encode())
        for extra in contents[1:]:
            doc.update_stream(extra, b" ")
    doc.save(tmp_path / "shared.pdf")
    doc = pymupdf.open(tmp_path / "shared.pdf")
    assert len(doc[0].get_images(full=True)) == 5 and len(doc[0].get_image_info()) == 1
    cfg = load_config(None, [])
    assets = extract_assets(doc, DocumentIndex(doc, cfg), cfg, tmp_path / "out", list(range(5)))
    assert [a.id for a in assets] == [f"p{i:03d}_01" for i in range(1, 6)]


# ---------------------------------------------------------------- re-scan
def test_failed_vision_call_is_not_kept_as_a_manual_edit(sample_pdf, tmp_path, monkeypatch, fake_api, api_overrides):
    monkeypatch.chdir(tmp_path)
    sets = [x for o in api_overrides for x in ("--set", o)]
    args = ["scan", str(sample_pdf), "-o", "out", "--pages", "3", "--vision", "openrouter", *sets]
    monkeypatch.setenv("OPENROUTER_API_KEY", "wrong-key")
    assert main(args) == 0
    book = tmp_path / "out" / "sample"
    assert _assets(book)["p003_01"]["status"].startswith("vision error")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    assert main(args) == 0
    a = _assets(book)["p003_01"]
    assert (a["type"], a["name"], a["keep"]) == ("npc", "Captain Vela Thorne", True)


def test_changed_portrait_types_apply_on_rescan_but_manual_keep_wins(sample_pdf, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["scan", str(sample_pdf), "-o", "out", *OFFLINE]) == 0
    book = tmp_path / "out" / "sample"
    assert not _assets(book)["p005_01"]["keep"]  # a scene
    _edit_csv(book, {"p004_01": {"keep": "no"}})  # the user does not want this npc
    assert main(["scan", str(sample_pdf), "-o", "out", *OFFLINE,
                 "--set", 'pipeline.portrait_types=["npc","scene"]']) == 0
    assets = _assets(book)
    assert assets["p005_01"]["keep"] is True
    assert assets["p004_01"]["keep"] is False and assets["p003_01"]["keep"] is True


# ---------------------------------------------------------------- config
def test_openrouter_extra_body_reaches_the_request(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "tomeloot.toml").write_text('[openrouter]\nextra_body = { reasoning = { effort = "low" } }\n')
    cfg = load_config()
    assert provider_options(cfg, "openrouter", "vision", cfg["vision"])["extra_body"] == {"reasoning": {"effort": "low"}}
    assert "upscale" not in provider_options(cfg, "runware", "background")


# ---------------------------------------------------------------- HTTP / providers
class _Session:
    def __init__(self, *results):
        self.results, self.calls = list(results), 0

    def request(self, method, url, **kwargs):
        self.calls += 1
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return SimpleNamespace(status_code=r, text="", headers={})


def test_paid_requests_are_not_sent_twice():
    s = _Session(requests.ReadTimeout("slow"), 200)
    with pytest.raises(ProviderError, match="billed twice"):
        http_request(s, "POST", "http://x", resend_safe=False, backoff=0)
    assert s.calls == 1
    s = _Session(503, 200)
    assert http_request(s, "POST", "http://x", resend_safe=False, backoff=0).status_code == 503
    assert s.calls == 1
    # nothing reached the server, or it said "later": sending again is fine
    s = _Session(requests.ConnectTimeout("no route"), 429, 200)
    assert http_request(s, "POST", "http://x", resend_safe=False, backoff=0).status_code == 200
    # default behaviour is unchanged
    s = _Session(requests.ReadTimeout("slow"), 503, 200)
    assert http_request(s, "GET", "http://x", backoff=0).status_code == 200


def test_runware_task_still_processing_is_polled(sample_pdf, tmp_path, monkeypatch, fake_api, api_overrides):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("tomeloot.api.runware.time", SimpleNamespace(monotonic=time.monotonic, sleep=lambda s: None))
    fake_api.state.runware_slow = True
    sets = [x for o in api_overrides for x in ("--set", o)]
    rc = main(["run", str(sample_pdf), "-o", "out", "--pages", "2", "--vision", "heuristic", "--map-upscale", "runware",
               "--set", "maps.upscale.factor=2", *sets])
    assert rc == 0
    book = tmp_path / "out" / "sample"
    assert Image.open(book / "maps" / "The_Sunken_Temple.webp").size == (2400, 1800)
    assert float(_rows(book)["p002_01"]["cost"]) > 0
    assert sum(1 for m, p in fake_api.state.calls if p == "/runware/v1") == 2  # submit + one getResponse


def test_muapi_cost_object(sample_pdf, tmp_path, monkeypatch, fake_api, api_overrides):
    assert _cost_usd({"cost": {"amount_usd": 0.0042, "amount_credits": 1}}) == 0.0042
    assert _cost_usd({"cost": 0.5}) == 0.5 and _cost_usd({}) == 0.0 and _cost_usd({"cost": "n/a"}) == 0.0
    monkeypatch.chdir(tmp_path)
    sets = [x for o in api_overrides for x in ("--set", o)]
    assert main(["run", str(sample_pdf), "-o", "out", "--pages", "3", "--vision", "heuristic",
                 "--portrait-upscale", "muapi", "--portrait-background", "none", *sets]) == 0
    assert float(_rows(tmp_path / "out" / "sample")["p003_01"]["cost"]) == 0.0042


def test_unrelated_400_does_not_switch_off_structured_output(tmp_path, monkeypatch, fake_api, api_overrides):
    monkeypatch.chdir(tmp_path)
    provider = make_vision_provider(load_config(None, api_overrides))
    asset = Asset(id="p001_01", page=1, index=1, xref=1, bbox=[0, 0, 1, 1], page_size=[612, 792], width=8, height=8,
                  has_alpha=False, sha1="x", original="x.png")
    req = VisionRequest(asset, "Caption: Map 1: X\nNames on this page (stat blocks, bold names): (none found)",
                        Image.new("RGB", (8, 8)))
    fake_api.state.reject_all_chat = True
    with pytest.raises(ProviderError):
        provider.classify(req)
    fake_api.state.reject_all_chat = False
    assert provider.classify(req).type == "map"
    assert fake_api.state.vision_bodies[-1]["response_format"]["type"] == "json_schema"


# ---------------------------------------------------------------- CLI errors
def test_bad_input_is_a_clean_error(sample_pdf, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["scan", "missing.pdf", *OFFLINE]) == 1
    assert "file not found" in capsys.readouterr().err
    (tmp_path / "notes.pdf").write_text("not a pdf")
    assert main(["scan", "notes.pdf", *OFFLINE]) == 1
    assert "cannot open notes.pdf" in capsys.readouterr().err
    assert main(["scan", str(sample_pdf), "--pages", "abc", *OFFLINE]) == 1
    assert "--pages" in capsys.readouterr().err


def test_manifest_csv_saved_by_excel_as_ansi(sample_pdf, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["scan", str(sample_pdf), "-o", "out", *OFFLINE]) == 0
    book = tmp_path / "out" / "sample"
    _edit_csv(book, {"p003_01": {"name": "Käpt’n Vela"}}, encoding="cp1252", delimiter=";")
    assert main(["process", str(book), *OFFLINE]) == 0
    assert _rows(book)["p003_01"]["outputs"] == "npcs/Käpt’n_Vela.png"
