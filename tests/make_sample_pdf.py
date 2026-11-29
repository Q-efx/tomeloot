"""Build a small fake adventure PDF for tests and demos.

python tests/make_sample_pdf.py sample.pdf
"""

from __future__ import annotations

import io
import random
import sys
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _jpg(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=90)
    return buf.getvalue()


def make_map(w=1200, h=900) -> Image.Image:
    img = Image.new("RGB", (w, h), (236, 222, 190))
    d = ImageDraw.Draw(img)
    for x in range(0, w, 50):
        d.line([(x, 0), (x, h)], fill=(180, 165, 140), width=1)
    for y in range(0, h, 50):
        d.line([(0, y), (w, y)], fill=(180, 165, 140), width=1)
    rnd = random.Random(1)
    for _ in range(9):
        x0, y0 = rnd.randrange(0, w - 250, 50), rnd.randrange(0, h - 200, 50)
        d.rectangle([x0, y0, x0 + rnd.choice([150, 200, 250]), y0 + rnd.choice([100, 150, 200])],
                    outline=(60, 40, 20), width=6, fill=(210, 195, 160))
    d.ellipse([500, 350, 700, 550], outline=(30, 60, 120), width=8, fill=(120, 160, 200))
    return img


def make_portrait(w=600, h=800, bg=(40, 70, 140), transparent=False) -> Image.Image:
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0) if transparent else bg + (255,))
    d = ImageDraw.Draw(img)
    d.ellipse([w * 0.3, h * 0.12, w * 0.7, h * 0.45], fill=(230, 190, 160, 255))  # head
    d.rectangle([w * 0.2, h * 0.45, w * 0.8, h], fill=(120, 30, 30, 255))  # body
    d.ellipse([w * 0.4, h * 0.25, w * 0.45, h * 0.29], fill=(20, 20, 20, 255))
    d.ellipse([w * 0.55, h * 0.25, w * 0.6, h * 0.29], fill=(20, 20, 20, 255))
    return img


def make_scene(w=1000, h=500) -> Image.Image:
    img = Image.new("RGB", (w, h), (140, 180, 220))
    d = ImageDraw.Draw(img)
    d.polygon([(0, h), (300, 150), (600, h)], fill=(90, 100, 90))
    d.polygon([(400, h), (750, 100), (1000, h)], fill=(70, 80, 75))
    d.rectangle([0, h * 0.8, w, h], fill=(40, 90, 50))
    return img


def make_logo(size=300) -> Image.Image:
    img = Image.new("RGB", (size, size), (255, 255, 255))
    ImageDraw.Draw(img).ellipse([20, 20, size - 20, size - 20], fill=(150, 20, 20))
    return img


def html(page, rect, text, size=10, bold_all=False):
    style = f"font-family: sans-serif; font-size: {size}pt;" + (" font-weight: bold;" if bold_all else "")
    page.insert_htmlbox(pymupdf.Rect(rect), f'<div style="{style}">{text}</div>')


def build(path: Path) -> Path:
    doc = pymupdf.open()
    logo = _png(make_logo())

    def new_page():
        p = doc.new_page(width=612, height=792)
        p.insert_image(pymupdf.Rect(540, 740, 590, 790), stream=logo)  # repeated on every page
        return p

    # page 1: title + intro
    p = new_page()
    html(p, (60, 60, 550, 120), "The Sunken Temple of Ys", size=26, bold_all=True)
    html(p, (60, 140, 550, 400),
         "This adventure takes the heroes from the harbour of Ys to the drowned temple beneath it. "
         "Along the way they meet <b>Captain Vela Thorne</b> of the harbour watch and the mysterious "
         "<b>Brother Aldous</b>, keeper of the tide bells.")

    # page 2: map with caption and a label drawn on top
    p = new_page()
    html(p, (60, 50, 550, 90), "Chapter 1: The Sunken Temple", size=20, bold_all=True)
    html(p, (60, 95, 550, 140), "The temple lies under twenty feet of water at high tide.")
    map_rect = pymupdf.Rect(60, 150, 552, 519)
    p.insert_image(map_rect, stream=_jpg(make_map()))
    p.insert_text((80, 180), "Entrance", fontsize=12, fontname="hebo", color=(0.6, 0, 0))
    html(p, (60, 525, 552, 545), "Map 1: The Sunken Temple", size=9)
    html(p, (60, 560, 550, 700), "<b>Area 1. Flooded Nave.</b> Water laps at the broken pews.")

    # page 3: portrait next to a stat block
    p = new_page()
    html(p, (60, 50, 550, 90), "The Harbour Watch", size=18, bold_all=True)
    p.insert_image(pymupdf.Rect(60, 110, 270, 390), stream=_jpg(make_portrait()))
    html(p, (290, 110, 552, 400),
         '<p style="font-weight:bold; font-size:13pt">Captain Vela Thorne</p>'
         "<p><i>Medium humanoid (human), lawful neutral</i></p>"
         "<p><b>Armor Class</b> 15 (breastplate)</p><p><b>Hit Points</b> 58 (9d8 + 18)</p>"
         "<p><b>Speed</b> 30 ft.</p><p>STR 16 DEX 14 CON 14 INT 11 WIS 13 CHA 15</p>")
    html(p, (60, 420, 550, 600), "<b>Captain Vela Thorne</b> has commanded the watch for ten years. "
                                 "She distrusts the temple priests.")

    # page 4: portrait that already has a transparent background (stored with a soft mask)
    p = new_page()
    html(p, (60, 50, 550, 90), "Appendix: Allies", size=18, bold_all=True)
    p.insert_image(pymupdf.Rect(330, 110, 540, 390), stream=_png(make_portrait(transparent=True)))
    html(p, (60, 110, 320, 400),
         '<p style="font-weight:bold; font-size:13pt">Brother Aldous</p>'
         "<p><i>Medium humanoid (elf), neutral good</i></p>"
         "<p><b>Armor Class</b> 12</p><p><b>Hit Points</b> 27 (6d8)</p>")

    # page 5: scene illustration and a tiny icon
    p = new_page()
    html(p, (60, 50, 550, 90), "Chapter 2: The Road to the Coast", size=20, bold_all=True)
    p.insert_image(pymupdf.Rect(60, 110, 552, 356), stream=_jpg(make_scene()))
    p.insert_image(pymupdf.Rect(60, 400, 90, 430), stream=_png(make_logo(100)))
    html(p, (60, 450, 550, 600), "The coast road winds between the Grey Peaks.")

    doc.set_toc([[1, "Introduction", 1], [1, "Chapter 1: The Sunken Temple", 2],
                 [2, "The Harbour Watch", 3], [1, "Appendix: Allies", 4],
                 [1, "Chapter 2: The Road to the Coast", 5]])
    doc.set_metadata({"title": "The Sunken Temple of Ys"})
    doc.save(path)
    return path


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "sample.pdf")
    print(build(out))
