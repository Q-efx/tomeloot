"""Portrait backdrops: layout, the paste-back check, the scene writer and the pipeline step."""

import csv
import random

import pytest
from PIL import Image, ImageChops, ImageDraw

from tomeloot.cli import main
from tomeloot.config import load_config
from tomeloot.errors import ConfigError
from tomeloot.imaging.backdrop import (detail_drift, fit_aspect, guess_framing, layer, make_backdrop, on_grey,
                                       parse_aspect, paste_back)
from tomeloot.imaging.remote import RunwareBackdropPainter

STEP = {"mode": "edit", "aspect": "2:3", "max_side": 600, "keep_character": True, "max_drift": 1.0,
        "shadow": True}


def _rows(book_dir):
    with (book_dir / "manifest.csv").open(encoding="utf-8-sig") as fh:
        return {r["id"]: r for r in csv.DictReader(fh)}


def _edit_csv(book_dir, edits: dict):
    rows = list(_rows(book_dir).values())
    for r in rows:
        r.update(edits.get(r["id"], {}))
    with (book_dir / "manifest.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def figure(w=300, h=600, bust=False) -> Image.Image:
    """A detailed cut-out: a striped body on a transparent background; a bust is wide at its bottom edge."""
    img = Image.new("RGB", (w, h), (0, 0, 0))
    mask = Image.new("L", (w, h), 0)
    d, m = ImageDraw.Draw(img), ImageDraw.Draw(mask)
    if bust:
        shapes = [("e", (w * 0.3, 0, w * 0.7, h * 0.4), (220, 180, 150)), ("r", (0, h * 0.4, w, h), (90, 40, 40))]
    else:
        shapes = [("e", (w * 0.35, 0, w * 0.65, h * 0.2), (220, 180, 150)),
                  ("r", (0, h * 0.22, w, h * 0.3), (90, 40, 40)),  # arms out
                  ("r", (w * 0.3, h * 0.2, w * 0.7, h * 0.7), (90, 40, 40)),
                  ("r", (w * 0.36, h * 0.7, w * 0.46, h), (40, 40, 90)),
                  ("r", (w * 0.54, h * 0.7, w * 0.64, h), (40, 40, 90))]
    for kind, box, colour in shapes:
        (d.ellipse if kind == "e" else d.rectangle)(box, fill=colour)
        (m.ellipse if kind == "e" else m.rectangle)(box, fill=255)
    rnd = random.Random(7)  # fine, irregular detail, so moving the figure shows up in detail_drift
    for _ in range(w * h // 40):
        x, y = rnd.randrange(w), rnd.randrange(h)
        d.rectangle((x, y, x + 1, y + 1), fill=(240, 240, 240) if rnd.random() < 0.5 else (10, 10, 10))
    img.putalpha(mask)
    return img


class FakePainter:
    """Edit: returns the reference with the grey turned blue (or moved, ``redraw``). Compose: plain blue."""

    def __init__(self, redraw=False, relight=0):
        self.redraw, self.relight, self.calls = redraw, relight, []

    def model(self, mode):
        return f"fake-{mode}"

    def size(self, mode, aspect):
        return (424, 632) if mode == "edit" else fit_aspect(aspect, 640, 64)

    def paint(self, mode, prompt, size, reference=None):
        self.calls.append((mode, prompt, size, reference is not None))
        out = Image.new("RGB", size, (20, 30, 90))
        if reference is not None:
            assert reference.size == size and reference.getpixel((0, 0)) == (128, 128, 128)
            ref = reference.point(lambda v: min(255, v + self.relight))
            if self.redraw:
                ref = ImageChops.offset(ref, 9, 5)
            mask = reference.convert("L").point(lambda v: 0 if v == 128 else 255)
            out.paste(ref, mask=mask)
        return out, 0.01


# ---------------------------------------------------------------- layout
def test_aspect_and_sizes():
    assert parse_aspect("2:3") == (2, 3)
    assert fit_aspect((2, 3), 2048) == (1365, 2048)
    assert fit_aspect((2, 3), 1536, 64) == (1024, 1536)
    assert fit_aspect((1, 1), 1000) == (1000, 1000)
    with pytest.raises(ConfigError):
        parse_aspect("portrait")


def test_layout_per_framing():
    size = (400, 600)
    bust = layer(figure(bust=True), size, "bust").getchannel("A").getbbox()
    assert bust[3] == 600  # sits on the bottom edge
    full = layer(figure(), size, "full").getchannel("A").getbbox()
    assert 560 <= full[3] <= 575 and full[1] > 0  # stands a little above it, with headroom
    floating = layer(figure(), size, "floating").getchannel("A").getbbox()
    assert abs((floating[1] + floating[3]) / 2 - 300) <= 2  # centred
    for box in (bust, full, floating):
        assert abs((box[0] + box[2]) / 2 - 200) <= 2


def test_guess_framing():
    assert guess_framing(figure(bust=True)) == "bust"
    assert guess_framing(figure()) == "full"


# ---------------------------------------------------------------- paste-back
def test_detail_drift_tells_relit_from_moved():
    lay = layer(figure(), (400, 600), "full")
    same = on_grey(lay)
    relit = same.point(lambda v: min(255, v + 25))
    moved = ImageChops.offset(same, 8, 0)
    assert detail_drift(same, lay) < 0.05
    assert detail_drift(relit, lay) < 0.3
    assert detail_drift(moved, lay) > 1.0


def test_paste_back_restores_the_original_inside():
    lay = layer(figure(), (400, 600), "full")
    edited = Image.new("RGB", (200, 300), (0, 200, 0))  # the model's picture, at its own size
    out = paste_back(edited, lay)
    assert out.size == (400, 600)
    inside = (200, 300)  # middle of the body
    assert out.getpixel(inside) == lay.getpixel(inside)[:3]
    assert out.getpixel((5, 5)) == (0, 200, 0)


# ---------------------------------------------------------------- make_backdrop
def test_edit_keeps_the_character_when_the_model_left_it_in_place():
    painter = FakePainter(relight=30)
    cut = figure()
    out, cost, note = make_backdrop(cut, painter, "a harbour", "full", STEP)
    assert out.size == (400, 600) and cost == 0.01 and "original character kept" in note
    lay = layer(cut, (400, 600), "full")
    assert out.getpixel((200, 300)) == lay.getpixel((200, 300))[:3]  # not the relit model version
    mode, prompt, size, has_ref = painter.calls[0]
    assert (mode, size, has_ref) == ("edit", (424, 632), True)
    assert "a harbour" in prompt and "floor" in prompt


def test_edit_keeps_the_models_picture_when_it_redrew_the_character():
    out, _, note = make_backdrop(figure(), FakePainter(redraw=True), "a harbour", "full", STEP)
    assert "redrew" in note and out.size == (400, 600)
    out, _, note = make_backdrop(figure(), FakePainter(), "x", "full", {**STEP, "keep_character": False})
    assert "kept" not in note and "redrew" not in note


def test_compose_lays_the_character_on_the_painted_scene():
    painter = FakePainter()
    cut = figure()
    out, cost, note = make_backdrop(cut, painter, "a harbour", "", {**STEP, "mode": "compose"})
    assert "composed" in note and "full" in note  # framing guessed from the cut-out
    assert painter.calls[0][0] == "compose" and not painter.calls[0][3]
    assert out.getpixel((5, 5)) == (20, 30, 90)
    assert out.getpixel((200, 300)) == layer(cut, (400, 600), "full").getpixel((200, 300))[:3]


def test_cut_out_read_back_as_grey_with_alpha_still_gets_a_backdrop():
    cut = figure().convert("LA")
    out, _, note = make_backdrop(cut, FakePainter(), "x", "full", STEP)
    assert out is not None and "kept" in note


def test_no_backdrop_without_a_cut_out():
    painter = FakePainter()
    assert make_backdrop(Image.new("RGB", (100, 100)), painter, "x", "full", STEP)[0] is None
    assert make_backdrop(Image.new("RGBA", (100, 100), (0, 0, 0, 0)), painter, "x", "full", STEP)[0] is None
    assert not painter.calls  # nothing paid for


def test_runware_sizes_per_model():
    painter = RunwareBackdropPainter(None, "google:nano-banana@2-lite", "runware:400@2")
    assert painter.size("edit", (2, 3)) == (848, 1264)
    assert painter.size("edit", (4, 6)) == (848, 1264)
    assert painter.size("compose", (2, 3)) == (1024, 1536)
    assert RunwareBackdropPainter(None, width=832, height=1248).size("edit", (2, 3)) == (832, 1248)


def test_config_validation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for bad in ('portraits.backdrop.mode="inpaint"', 'portraits.backdrop.aspect="tall"',
                'portraits.backdrop.provider="muapi"', 'portraits.backdrop.format="tiff"', 'maps.format="tiff"'):
        with pytest.raises(ConfigError):
            load_config(None, [bad])
    assert load_config(None, ['portraits.backdrop.provider="runware"'])["portraits"]["backdrop"]["mode"] == "edit"


# ---------------------------------------------------------------- pipeline
def _backdrop_tasks(fake_api):
    return [t for t in fake_api.state.runware_tasks if t["taskType"] == "imageInference"]


def test_backdrops_end_to_end(sample_pdf, tmp_path, monkeypatch, fake_api, api_overrides):
    monkeypatch.chdir(tmp_path)
    sets = [x for o in api_overrides for x in ("--set", o)]
    flags = ["--vision", "openrouter", "--map-upscale", "none", "--portrait-upscale", "none",
             "--portrait-background", "none", "--portrait-backdrop", "runware", *sets]
    assert main(["run", str(sample_pdf), "-o", "out", *flags]) == 0
    book = tmp_path / "out" / "sample"
    rows = _rows(book)
    # p004_01 is transparent in the PDF: cut-out and backdrop
    assert rows["p004_01"]["outputs"] == "npcs/Brother_Aldous.png ; npcs/Brother_Aldous_backdrop.webp"
    assert rows["p004_01"]["scene"].startswith("A misty harbour at dusk behind Brother Aldous")
    assert rows["p004_01"]["framing"] == "full"
    assert "original character kept" in rows["p004_01"]["status"]
    backdrop = Image.open(book / "npcs" / "Brother_Aldous_backdrop.webp")
    assert backdrop.size == (1365, 2048) and backdrop.mode == "RGB"
    # p003_01 is not transparent and background removal is off: no backdrop, and no call for one
    assert rows["p003_01"]["outputs"] == "npcs/Captain_Vela_Thorne.png"
    assert "no backdrop" in rows["p003_01"]["status"]
    tasks = _backdrop_tasks(fake_api)
    assert len(tasks) == 1
    assert tasks[0]["model"] == "google:nano-banana@2-lite" and (tasks[0]["width"], tasks[0]["height"]) == (848, 1264)
    assert tasks[0]["inputs"] == ["referenceImages"]
    # the scene went to the vision model with the scene writer's prompt; maps got none
    assert not rows["p002_01"]["scene"]

    # nothing to do on a second run
    cut = book / "npcs" / "Brother_Aldous.png"
    mtime = cut.stat().st_mtime_ns
    assert main(["process", str(book), *flags]) == 0
    assert len(_backdrop_tasks(fake_api)) == 1

    # a scene edited in the CSV redoes only the backdrop
    _edit_csv(book, {"p004_01": {"scene": "A snowy mountain pass at noon.", "framing": "bust"}})
    n_chat = sum(1 for _, p in fake_api.state.calls if p.endswith("/chat/completions"))
    assert main(["process", str(book), *flags]) == 0
    tasks = _backdrop_tasks(fake_api)
    assert len(tasks) == 2 and "snowy mountain pass" in tasks[-1]["positivePrompt"]
    assert cut.stat().st_mtime_ns == mtime
    assert sum(1 for _, p in fake_api.state.calls if p.endswith("/chat/completions")) == n_chat  # kept, not rewritten
    assert "bust" in _rows(book)["p004_01"]["status"]

    # a deleted backdrop is made again
    (book / "npcs" / "Brother_Aldous_backdrop.webp").unlink()
    assert main(["process", str(book), *flags]) == 0
    assert len(_backdrop_tasks(fake_api)) == 3 and (book / "npcs" / "Brother_Aldous_backdrop.webp").is_file()

    # a re-scan keeps the edited scene
    assert main(["scan", str(sample_pdf), "-o", "out", *flags]) == 0
    assert _rows(book)["p004_01"]["scene"] == "A snowy mountain pass at noon."


def test_failed_backdrop_is_retried_without_redoing_the_cut_out(sample_pdf, tmp_path, monkeypatch, fake_api,
                                                                 api_overrides):
    monkeypatch.chdir(tmp_path)
    sets = [x for o in api_overrides for x in ("--set", o)]
    flags = ["--pages", "4", "--vision", "heuristic", "--map-upscale", "none", "--portrait-upscale", "runware",
             "--portrait-background", "none", "--portrait-backdrop", "runware", *sets]
    fake_api.state.backdrop_fail = True
    assert main(["run", str(sample_pdf), "-o", "out", *flags]) == 1
    book = tmp_path / "out" / "sample"
    row = _rows(book)["p004_01"]
    assert row["status"].startswith("error: backdrop failed") and "providerNotFound" not in row["outputs"]
    assert row["outputs"] == "npcs/Brother_Aldous.png"
    assert row["scene"]  # generic scene from the heuristic
    upscales = sum(1 for t in fake_api.state.runware_tasks if t["taskType"] == "upscale")

    fake_api.state.backdrop_fail = False
    assert main(["process", str(book), *flags[2:]]) == 0
    assert sum(1 for t in fake_api.state.runware_tasks if t["taskType"] == "upscale") == upscales
    row = _rows(book)["p004_01"]
    assert row["status"].startswith("done") and row["outputs"].endswith("Brother_Aldous_backdrop.webp")


def test_failed_scene_is_written_on_the_next_run(sample_pdf, tmp_path, monkeypatch, fake_api, api_overrides):
    monkeypatch.chdir(tmp_path)
    sets = [x for o in api_overrides for x in ("--set", o)]
    flags = ["--vision", "openrouter", "--portrait-backdrop", "runware", *sets]
    fake_api.state.reject_scenes = True
    assert main(["scan", str(sample_pdf), "-o", "out", "--pages", "4", *flags]) == 0
    book = tmp_path / "out" / "sample"
    assert _rows(book)["p004_01"]["scene"] == ""  # not a generic scene that would stick
    fake_api.state.reject_scenes = False
    assert main(["process", str(book), "--map-upscale", "none", "--portrait-upscale", "none",
                 "--portrait-background", "none", *flags]) == 0
    assert "behind Brother Aldous" in _rows(book)["p004_01"]["scene"]
    assert "behind Brother Aldous" in _backdrop_tasks(fake_api)[0]["positivePrompt"]


def test_compose_mode_with_a_written_scene(sample_pdf, tmp_path, monkeypatch, fake_api, api_overrides):
    monkeypatch.chdir(tmp_path)
    sets = [x for o in api_overrides for x in ("--set", o)]
    fake_api.state.scene_framing = "floating"
    rc = main(["run", str(sample_pdf), "-o", "out", "--pages", "4", "--vision", "openrouter", "--map-upscale", "none",
               "--portrait-upscale", "none", "--portrait-background", "none", "--portrait-backdrop", "runware",
               "--set", 'portraits.backdrop.mode="compose"', "--set", 'portraits.backdrop.aspect="1:1"',
               "--set", "portraits.backdrop.max_side=512", "--set", 'portraits.backdrop.format="png"',
               "--set", 'portraits.backdrop.hint="Pirate campaign"', *sets])
    assert rc == 0
    book = tmp_path / "out" / "sample"
    assert Image.open(book / "npcs" / "Brother_Aldous_backdrop.png").size == (512, 512)
    task = _backdrop_tasks(fake_api)[0]
    assert task["model"] == "runware:400@2" and task["inputs"] == [] and (task["width"], task["height"]) == (1536, 1536)
    assert "Open space around the centre" in task["positivePrompt"]  # floating framing
    writer = [b for b in fake_api.state.vision_bodies if "art director" in b["messages"][0]["content"]]
    writer_text = writer[0]["messages"][1]["content"][0]["text"]
    assert len(writer) == 1 and "Pirate campaign" in writer_text
    assert "Starfinder Second Edition: science fantasy" in writer_text  # the default style's world
    assert "science-fantasy digital painting" in task["positivePrompt"]  # and its art style


def test_local_turns_backdrops_off(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "tomeloot.toml").write_text('[portraits.backdrop]\nprovider = "runware"\n', encoding="utf-8")
    main(["check", "--local"])
    assert "portrait backdrop    none" in capsys.readouterr().out


# ---------------------------------------------------------------- art style presets
def test_style_presets_and_custom_styles():
    from tomeloot.styles import STYLES, resolve_style

    assert set(STYLES) == {"sf2e", "pf2e", "dnd5e"}
    for s in STYLES.values():
        assert s.genre and s.art and s.label
    assert resolve_style({"style": "PF2E"}).name == "pf2e"
    assert not resolve_style({"style": "none"}).active and not resolve_style({}).active
    custom = {"style": "Noir", "styles": {"Noir": {"genre": "1920s  occult city", "art": "Ink wash."}}}
    assert resolve_style(custom).genre == "1920s occult city"
    with pytest.raises(ConfigError):
        resolve_style({"style": "gurps"})
    with pytest.raises(ConfigError):
        resolve_style({"style": "x", "styles": {"x": {"colour": "red"}}})


def test_style_in_config_and_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert load_config()["portraits"]["backdrop"]["style"] == "sf2e"  # Starfinder 2e is the default
    with pytest.raises(ConfigError):
        load_config(None, ['portraits.backdrop.style="gurps"'])
    (tmp_path / "tomeloot.toml").write_text(
        '[portraits.backdrop]\nprovider = "runware"\nstyle = "pf2e"\n', encoding="utf-8")
    main(["check"])
    assert "style pf2e" in capsys.readouterr().out
    main(["check", "--backdrop-style", "dnd5e"])  # the flag beats the file
    assert "style dnd5e" in capsys.readouterr().out
    assert main(["check", "--backdrop-style", "gurps"]) == 2


def test_style_goes_into_the_image_prompt_and_the_backdrop_key():
    from tomeloot.imaging.backdrop import backdrop_key
    from tomeloot.styles import STYLES

    painter = FakePainter()
    make_backdrop(figure(), painter, "a harbour", "full", {**STEP, "style": "dnd5e"})
    assert STYLES["dnd5e"].art in painter.calls[0][1]
    make_backdrop(figure(), painter, "a harbour", "full", {**STEP, "style": "none"})
    assert "Art style" not in painter.calls[1][1]
    keys = {backdrop_key({**STEP, "style": s}, "m", "scene", "full") for s in ("sf2e", "pf2e", "dnd5e", "none")}
    assert len(keys) == 4  # switching the style paints the backdrop again
    assert backdrop_key({**STEP, "style": "none"}, "m", "scene", "full") == backdrop_key(STEP, "m", "scene", "full")


def test_scene_writer_gets_the_games_world():
    from tomeloot.models import Asset
    from tomeloot.styles import STYLES, resolve_style
    from tomeloot.vision.scene import build_scene_prompt, fallback_scene

    asset = Asset(id="p1", page=1, index=1, xref=1, bbox=[0, 0, 1, 1], page_size=[1, 1], width=10, height=10,
                  has_alpha=True, sha1="x", original="o.png", type="npc", name="Navasi")
    with_style = build_scene_prompt(asset, "Book", style=STYLES["sf2e"])
    assert STYLES["sf2e"].genre in with_style and "no art style" in with_style
    assert "the art style of the picture" not in with_style
    without = build_scene_prompt(asset, "Book", style=resolve_style({"style": "none"}))
    assert "the art style of the picture" in without and "Game system" not in without
    assert "Starfinder Second Edition" in fallback_scene(asset, style=STYLES["sf2e"]).scene
