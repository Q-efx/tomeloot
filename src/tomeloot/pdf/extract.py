"""Pull embedded images out of a PDF at their stored resolution, with transparency."""

from __future__ import annotations

import hashlib
import io
from collections import defaultdict
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw

from tomeloot.errors import UserError
from tomeloot.models import Asset
from tomeloot.pdf.context import DocumentIndex
from tomeloot.utils import log


def parse_pages(expr: str | None, page_count: int) -> list[int]:
    """'1-5,8,10-' -> zero-based page numbers. Empty means all pages."""
    if not expr:
        return list(range(page_count))
    pages: set[int] = set()
    try:
        for part in str(expr).split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                a, b = part.split("-", 1)
                start = int(a) if a.strip() else 1
                end = int(b) if b.strip() else page_count
                pages.update(range(start - 1, min(end, page_count)))
            else:
                n = int(part)
                if 1 <= n <= page_count:
                    pages.add(n - 1)
    except ValueError:
        raise UserError(f"--pages: cannot read {expr!r}; use something like 1-20,35,40-") from None
    return sorted(p for p in pages if 0 <= p < page_count)


def _pixmap_to_pil(pix: pymupdf.Pixmap) -> Image.Image:
    color_n = pix.n - pix.alpha
    if color_n not in (1, 3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        color_n = pix.n - pix.alpha
    mode = {(1, 0): "L", (1, 1): "LA", (3, 0): "RGB", (3, 1): "RGBA"}[(color_n, pix.alpha)]
    img = Image.frombytes(mode, (pix.width, pix.height), pix.samples)
    return img.convert("RGBA" if pix.alpha else "RGB")


def load_image(doc: pymupdf.Document, xref: int, smask: int) -> Image.Image | None:
    """Decode an image XObject, merging its soft mask (transparency) when there is one."""
    try:
        pix = pymupdf.Pixmap(doc, xref)
        if pix.colorspace is not None and pix.colorspace.n not in (1, 3):
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        img = _pixmap_to_pil(pix)
    except Exception as exc:  # unusual colour spaces: fall back to the raw stream
        try:
            info = doc.extract_image(xref)
            img = Image.open(io.BytesIO(info["image"]))
            img.load()
            img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
        except Exception:
            log.debug("xref %s: cannot decode image (%s)", xref, exc)
            return None
    if smask and img.mode != "RGBA":
        try:
            mpix = pymupdf.Pixmap(doc, smask)
            mask = _pixmap_to_pil(mpix).convert("L")
            if mask.size != img.size:
                mask = mask.resize(img.size, Image.Resampling.LANCZOS)
            img = img.convert("RGBA")
            img.putalpha(mask)
        except Exception as exc:
            log.debug("xref %s: cannot apply soft mask %s (%s)", xref, smask, exc)
    return img


def transparent_fraction(img: Image.Image) -> float:
    if img.mode != "RGBA":
        return 0.0
    hist = img.getchannel("A").histogram()
    return sum(hist[:250]) / max(1, img.width * img.height)


def extract_assets(doc: pymupdf.Document, index: DocumentIndex, cfg: dict, book_dir: Path,
                   pages: list[int]) -> list[Asset]:
    ecfg = cfg["extract"]
    min_side = int(ecfg["min_side"])
    max_repeat = int(ecfg["max_repeat_pages"])
    min_transparent = float(ecfg["min_transparent_fraction"])
    originals = book_dir / "_originals"
    originals.mkdir(parents=True, exist_ok=True)

    # Count the pages an image is actually drawn on. page.get_images() would also list images that
    # only sit in a resource dictionary shared between pages, making every image look repeated.
    occurrences: dict[int, set[int]] = defaultdict(set)
    infos: dict[int, list[dict]] = {}
    for pno in range(len(doc)):
        infos[pno] = doc[pno].get_image_info(xrefs=True)
        for info in infos[pno]:
            if info.get("xref"):
                occurrences[info["xref"]].add(pno)

    seen_xrefs: set[int] = set()
    seen_hashes: set[str] = set()
    assets: list[Asset] = []
    skipped = defaultdict(int)
    for pno in pages:
        page = doc[pno]
        smasks = {img[0]: img[1] for img in page.get_images(full=True)}
        placements: dict[int, pymupdf.Rect] = {}
        for info in infos[pno]:
            xref = info.get("xref", 0)
            if not xref:
                continue
            rect = pymupdf.Rect(info["bbox"]) & page.rect
            if rect.is_empty:
                continue
            if xref not in placements or rect.get_area() > placements[xref].get_area():
                placements[xref] = rect
        index_on_page = 0
        for xref, rect in sorted(placements.items(), key=lambda kv: (kv[1].y0, kv[1].x0)):
            if xref in seen_xrefs:
                continue
            seen_xrefs.add(xref)
            if len(occurrences.get(xref, ())) > max_repeat:
                skipped["repeated on many pages"] += 1
                continue
            if rect.width < 20 or rect.height < 20:
                skipped["tiny on page"] += 1
                continue
            img = load_image(doc, xref, smasks.get(xref, 0))
            if img is None:
                skipped["undecodable"] += 1
                continue
            if min(img.size) < min_side:
                skipped[f"smaller than {min_side}px"] += 1
                continue
            frac = transparent_fraction(img)
            has_alpha = frac >= min_transparent
            if img.mode == "RGBA" and not has_alpha:
                img = img.convert("RGB")
            digest = hashlib.sha1(img.tobytes()).hexdigest()
            if digest in seen_hashes:
                skipped["duplicate"] += 1
                continue
            seen_hashes.add(digest)
            index_on_page += 1
            asset_id = f"p{pno + 1:03d}_{index_on_page:02d}"
            rel = f"_originals/{asset_id}.png"
            img.save(book_dir / rel, "PNG")
            ctx = index.context_for(pno, rect)
            assets.append(Asset(
                id=asset_id, page=pno + 1, index=index_on_page, xref=xref,
                bbox=[round(v, 2) for v in rect],
                page_size=[round(page.rect.width, 2), round(page.rect.height, 2)], width=img.width, height=img.height,
                has_alpha=has_alpha, sha1=digest, original=rel, **ctx,
            ))
    if skipped:
        log.info("Skipped images: %s", ", ".join(f"{n} {why}" for why, n in skipped.items()))
    return assets


def render_page_preview(doc: pymupdf.Document, pno: int, bbox: list[float], max_side: int) -> Image.Image:
    """The whole page, small, with the image outlined in red: gives the vision model the layout."""
    page = doc[pno]
    zoom = max_side / max(page.rect.width, page.rect.height)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    img = _pixmap_to_pil(pix)
    r = [v * zoom for v in bbox]
    draw = ImageDraw.Draw(img)
    width = max(3, int(max_side / 250))
    draw.rectangle(r, outline=(255, 0, 0), width=width)
    return img


def render_region(doc: pymupdf.Document, pno: int, bbox: list[float], native_width: int,
                  max_zoom: float = 8.0) -> Image.Image:
    """Render the image's area of the page, so labels drawn as text on top of a map are kept."""
    page = doc[pno]
    rect = pymupdf.Rect(bbox)
    zoom = max(1.0, min(max_zoom, native_width / max(1.0, rect.width)))
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=rect, alpha=False)
    return _pixmap_to_pil(pix)
