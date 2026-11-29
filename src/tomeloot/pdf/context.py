"""Read the PDF's text once and answer "what does the book say around this image?".

The index collects, for the whole document:
  * the table of contents (bookmarks),
  * headings (lines in a larger or bold font),
  * stat-block names (the line above "Armor Class", "Hit Points", "STR DEX CON" ...),
  * bold names in running text ("**Captain Vela Thorne** greets the party"),
  * captions ("Map 3: The Sunken Temple").
For a single image it returns the closest heading, a caption, nearby text, text printed on top of
the image, and the names found on the same page.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

CAPTION_RE = re.compile(r"^(map|figure|fig\.|plate|handout|illustration|diagram)\s*[\dIVXLC]+[a-z]?\b", re.I)
TYPE_LINE_RE = re.compile(
    r"\b(tiny|small|medium|large|huge|gargantuan)\b.*\b(humanoid|beast|undead|fiend|celestial|construct|dragon"
    r"|elemental|fey|giant|monstrosity|ooze|plant|aberration|swarm)\b", re.I)
STRUCTURE_RE = re.compile(
    r"^(chapter|part|appendix|area|section|act|scene|book|introduction|room|level|location|encounter)\b|^\d", re.I)
LEVEL_SUFFIX_RE = re.compile(r"\s+(creature|npc|hazard|level)\s*[-–]?\d+\s*$", re.I)
CONNECTORS = {"of", "the", "de", "von", "van", "du", "da", "la", "le", "al", "ibn", "and", "der", "den", "y", "el"}
GENERIC_LABELS = {
    "treasure", "development", "creatures", "creature", "trap", "traps", "hazard", "reward", "rewards", "note",
    "notes", "tactics", "morale", "area", "actions", "action", "reactions", "legendary actions", "armor class",
    "hit points", "speed", "senses", "languages", "challenge", "skills", "saving throws", "damage", "immunities",
    "resistances", "features", "description", "roleplaying", "personality", "ideal", "bond", "flaw",
    "appearance", "background", "goals", "secrets", "read aloud", "read-aloud", "sidebar", "table", "example",
    "level", "xp", "str", "dex", "con", "int", "wis", "cha", "ac", "hp", "perception", "items", "melee", "ranged",
}


@dataclass
class Line:
    text: str
    rect: pymupdf.Rect
    size: float
    bold: bool
    block: int
    bold_runs: list[str] = field(default_factory=list)


def _rect_distance(a: pymupdf.Rect, b: pymupdf.Rect) -> float:
    dx = max(a.x0 - b.x1, b.x0 - a.x1, 0.0)
    dy = max(a.y0 - b.y1, b.y0 - a.y1, 0.0)
    return math.hypot(dx, dy)


def _h_overlap(a: pymupdf.Rect, b: pymupdf.Rect) -> float:
    inter = min(a.x1, b.x1) - max(a.x0, b.x0)
    return max(0.0, inter) / max(1.0, min(a.width, b.width))


def _is_bold(span: dict) -> bool:
    font = span.get("font", "").lower()
    return bool(span.get("flags", 0) & 16) or any(w in font for w in ("bold", "black", "heavy", "semibold", "demi"))


def looks_like_name(text: str, max_words: int = 6) -> bool:
    t = text.strip().strip(".:,;")
    if not (2 <= len(t) <= 50) or not t[0].isalpha() or not t[0].isupper():
        return False
    if t.lower() in GENERIC_LABELS:
        return False
    words = t.split()
    if len(words) > max_words:
        return False
    for w in words:
        w2 = w.strip("(),'’\"")
        if not w2:
            continue
        if w2.lower() in CONNECTORS:
            continue
        if not (w2[0].isupper() or w2[0].isdigit()):
            return False
    return any(len(w) >= 3 for w in words)


class DocumentIndex:
    def __init__(self, doc: pymupdf.Document, cfg: dict):
        self.doc = doc
        self.cfg = cfg["context"]
        meta_title = (doc.metadata or {}).get("title") or ""
        self.title = meta_title.strip() or Path(doc.name or "book").stem
        self.toc = [(lvl, title.strip(), page) for lvl, title, page in doc.get_toc(simple=True) if title.strip()]
        self.markers = [re.compile(m, re.I) for m in self.cfg["statblock_markers"]]
        self.lines: dict[int, list[Line]] = {}
        self.blocks: dict[int, list[tuple[pymupdf.Rect, str]]] = {}
        self.headings: dict[int, list[Line]] = defaultdict(list)
        self.statblock_names: dict[int, list[str]] = defaultdict(list)
        self.bold_names: dict[int, list[str]] = defaultdict(list)
        self.captions: dict[int, list[Line]] = defaultdict(list)
        self.structure_names: dict[int, list[str]] = defaultdict(list)
        self.image_rects: dict[int, list[pymupdf.Rect]] = {}
        self.body_size = 10.0
        self._build()

    # ------------------------------------------------------------ building
    def _build(self) -> None:
        sizes: Counter[float] = Counter()
        for pno in range(len(self.doc)):
            page = self.doc[pno]
            # Images that text can be "printed on". Page backgrounds (parchment textures and the
            # like) are left out, otherwise every line of the page would count as an image label.
            page_area = max(1.0, page.rect.get_area())
            rects = [pymupdf.Rect(i["bbox"]) for i in page.get_image_info()]
            self.image_rects[pno] = [r for r in rects
                                     if r.get_area() > 2500 and (r & page.rect).get_area() < 0.8 * page_area]
            data = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)
            lines: list[Line] = []
            blocks: list[tuple[pymupdf.Rect, str]] = []
            for bno, block in enumerate(data.get("blocks", [])):
                if block.get("type", 0) != 0:
                    continue
                block_text = []
                for ln in block.get("lines", []):
                    spans = [s for s in ln.get("spans", []) if s.get("text", "").strip()]
                    if not spans:
                        continue
                    text = "".join(s["text"] for s in ln["spans"]).strip()
                    size = max(s.get("size", 0.0) for s in spans)
                    bold_chars = sum(len(s["text"].strip()) for s in spans if _is_bold(s))
                    total_chars = sum(len(s["text"].strip()) for s in spans) or 1
                    runs, current = [], []
                    for s in ln["spans"]:
                        if _is_bold(s) and s["text"].strip():
                            current.append(s["text"])
                        elif current:
                            runs.append("".join(current).strip())
                            current = []
                    if current:
                        runs.append("".join(current).strip())
                    lines.append(Line(text, pymupdf.Rect(ln["bbox"]), size, bold_chars / total_chars > 0.6, bno, runs))
                    block_text.append(text)
                    for s in spans:
                        sizes[round(s.get("size", 0.0), 1)] += len(s["text"].strip())
                if block_text:
                    blocks.append((pymupdf.Rect(block["bbox"]), " ".join(block_text)))
            self.lines[pno] = lines
            self.blocks[pno] = blocks
        if sizes:
            self.body_size = sizes.most_common(1)[0][0] or 10.0
        for pno, lines in self.lines.items():
            self._scan_page(pno, lines)

    def _scan_page(self, pno: int, lines: list[Line]) -> None:
        block_line_count = Counter(ln.block for ln in lines)
        toc_titles = {t.lower() for _, t, _ in self.toc} | {self.title.lower()}
        images = self.image_rects.get(pno, [])
        for i, ln in enumerate(lines):
            text = ln.text
            if any(r.contains(ln.rect) for r in images):
                continue  # labels printed on a map or picture
            if CAPTION_RE.match(text) and len(text) <= 160:
                self.captions[pno].append(ln)
            is_big = ln.size >= self.body_size * 1.2
            is_bold_alone = ln.bold and block_line_count[ln.block] <= 2 and ln.size >= self.body_size * 0.95
            if (is_big or is_bold_alone) and 3 <= len(text) <= 90 and any(c.isalpha() for c in text):
                if not any(m.search(text) for m in self.markers):
                    self.headings[pno].append(ln)
            if any(m.search(text) for m in self.markers):
                name = self._statblock_name(lines, i)
                if name and name not in self.statblock_names[pno]:
                    self.statblock_names[pno].append(name)
            for run in ln.bold_runs:
                run = run.strip().rstrip(".:,;")
                if not run or run.lower() in toc_titles or any(m.search(run) for m in self.markers):
                    continue
                if STRUCTURE_RE.search(run) or ":" in run:
                    if len(run) <= 60 and run not in self.structure_names[pno]:
                        self.structure_names[pno].append(run)  # "Area 1. Flooded Nave" is a place
                    continue
                if ln.size >= self.body_size * 1.5 and run == text:
                    continue  # a big heading, not a character
                if looks_like_name(run, 5) and run not in self.bold_names[pno]:
                    self.bold_names[pno].append(run)

    def _statblock_name(self, lines: list[Line], idx: int) -> str:
        marker_line = lines[idx]
        for j in range(idx - 1, max(-1, idx - 7), -1):
            cand = lines[j]
            if _h_overlap(cand.rect, marker_line.rect) < 0.2 and abs(cand.rect.x0 - marker_line.rect.x0) > 40:
                continue  # different column
            text = LEVEL_SUFFIX_RE.sub("", cand.text).strip()
            if any(m.search(text) for m in self.markers) or TYPE_LINE_RE.search(text):
                continue
            first = text.split()[0].strip(".:,;").lower() if text.split() else ""
            if first in GENERIC_LABELS:
                continue  # another stat-block line: "Languages Common, Elvish", "Skills Stealth +4"
            if looks_like_name(text):
                return text
            if len(text) > 60:  # hit running text: no name above this stat block
                break
        return ""

    # ------------------------------------------------------------ queries
    def section_for(self, pno: int) -> str:
        """Deepest table-of-contents entry that starts on or before this page."""
        best = ""
        best_key = (-1, -1)
        for lvl, title, page in self.toc:
            if page - 1 <= pno and (page, lvl) >= best_key:
                best, best_key = title, (page, lvl)
        return best

    def heading_for(self, pno: int, rect: pymupdf.Rect) -> str:
        above = [h for h in self.headings.get(pno, []) if h.rect.y1 <= rect.y0 + 6]
        if above:
            return max(above, key=lambda h: (h.rect.y1, h.size)).text
        for prev in range(pno - 1, max(-1, pno - 15), -1):
            if self.headings.get(prev):
                return max(self.headings[prev], key=lambda h: h.rect.y1).text
        hs = self.headings.get(pno, [])
        return hs[0].text if hs else ""

    def caption_for(self, pno: int, rect: pymupdf.Rect) -> str:
        page_h = self.doc[pno].rect.height
        caps = [c for c in self.captions.get(pno, [])]
        if caps:
            best = min(caps, key=lambda c: _rect_distance(c.rect, rect))
            if _rect_distance(best.rect, rect) <= page_h / 3 or len(caps) == 1:
                return best.text
        best_txt, best_d = "", 1e9
        for brect, text in self.blocks.get(pno, []):
            if len(text) > 80 or rect.contains(brect):
                continue
            gap_below = brect.y0 - rect.y1
            gap_above = rect.y0 - brect.y1
            gap = gap_below if gap_below >= 0 else gap_above
            if 0 <= gap <= 30 and _h_overlap(brect, rect) > 0.3 and gap < best_d:
                best_txt, best_d = text, gap
        return best_txt

    def overlay_text(self, pno: int, rect: pymupdf.Rect) -> str:
        inner = rect + (2, 2, -2, -2)
        parts = [ln.text for ln in self.lines.get(pno, []) if inner.contains(ln.rect)]
        return " | ".join(parts)[:600]

    def nearby_text(self, pno: int, rect: pymupdf.Rect) -> str:
        margin = float(self.cfg["nearby_margin"])
        limit = int(self.cfg["nearby_chars"])
        near = []
        for brect, text in self.blocks.get(pno, []):
            if rect.contains(brect):
                continue
            d = _rect_distance(brect, rect)
            if d <= margin:
                near.append((d, text))
        near.sort(key=lambda t: t[0])
        out, total = [], 0
        for _, text in near:
            if total + len(text) > limit:
                out.append(text[: max(0, limit - total)])
                break
            out.append(text)
            total += len(text) + 1
        return "\n".join(t for t in out if t)

    def page_names(self, pno: int) -> list[str]:
        names = list(self.statblock_names.get(pno, []))
        for n in self.bold_names.get(pno, []):
            if n not in names:
                names.append(n)
        return names

    def character_candidates(self) -> list[str]:
        counts: Counter[str] = Counter()
        statblock = set()
        for names in self.statblock_names.values():
            for n in names:
                counts[n] += 3
                statblock.add(n)
        for names in self.bold_names.values():
            for n in names:
                counts[n] += 1
        ranked = sorted(counts, key=lambda n: (n in statblock, counts[n]), reverse=True)
        return ranked[: int(self.cfg["max_candidates"])]

    def place_candidates(self) -> list[str]:
        out: list[str] = []
        for caps in self.captions.values():
            for c in caps:
                if c.text not in out:
                    out.append(c.text)
        for _, title, _ in self.toc:
            if title not in out:
                out.append(title)
        for pno in sorted(self.structure_names):
            for n in self.structure_names[pno]:
                if n not in out:
                    out.append(n)
        people = {n for names in self.statblock_names.values() for n in names}
        for pno in sorted(self.headings):
            for h in self.headings[pno]:
                if h.text not in out and h.text not in people and len(h.text) <= 60:
                    out.append(h.text)
        return out[: int(self.cfg["max_candidates"])]

    def context_for(self, pno: int, rect: pymupdf.Rect) -> dict:
        overlay = self.overlay_text(pno, rect)
        nearby = self.nearby_text(pno, rect)
        if overlay:
            nearby = f"[Text printed on the image] {overlay}\n{nearby}".strip()
        return {
            "heading": self.heading_for(pno, rect),
            "section": self.section_for(pno),
            "caption": self.caption_for(pno, rect),
            "nearby_text": nearby,
            "page_names": self.page_names(pno),
        }
