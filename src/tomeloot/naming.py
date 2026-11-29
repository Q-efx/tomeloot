"""Turn names from the book into safe, unique file names."""

from __future__ import annotations

import re
import unicodedata

_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_MAP_PREFIX = re.compile(r"^\s*(map|area|figure|fig\.?|plate|chapter|part)\s*[\dIVXLC]+[a-z]?\s*[:.\-–—]\s*", re.I)


def clean_name(name: str) -> str:
    """Strip numbering like 'Map 3: ' and surrounding punctuation from a name."""
    name = unicodedata.normalize("NFC", name or "").strip()
    name = _MAP_PREFIX.sub("", name)
    name = re.sub(r"\s+", " ", name)
    return name.strip(" .,;:-–—\"'“”‘’")


def safe_filename(name: str, space: str = "_", max_length: int = 80) -> str:
    name = _ILLEGAL.sub("", name)
    name = re.sub(r"\s+", " ", name).strip().rstrip(".")
    if space != " ":
        name = name.replace(" ", space)
        if space:
            name = re.sub(re.escape(space) + "{2,}", space, name)
    name = name[:max_length].rstrip(" ._-")
    if name.upper() in _RESERVED:
        name += "_"
    return name


class NameRegistry:
    """Hands out unique file stems per output folder: Name, Name_2, Name_3 ..."""

    def __init__(self, cfg: dict, book: str):
        self.cfg = cfg["naming"]
        self.book = book
        self.used: dict[str, set[str]] = {}

    def stem(self, folder: str, *, name: str, type: str, page: int, index: int, suffix: str = "") -> str:
        fields = {"type": type, "page": page, "index": index, "book": self.book}
        cleaned = clean_name(name)
        if cleaned:
            raw = self.cfg["template"].format(name=cleaned, **fields)
        else:
            raw = self.cfg["unknown"].format(name="", **fields)
        stem = safe_filename(raw + suffix, self.cfg["space"], int(self.cfg["max_length"]))
        stem = stem or f"{type}_p{page:03d}_{index:02d}"
        taken = self.used.setdefault(folder, set())
        candidate, n = stem, 2
        while candidate.lower() in taken:
            sep = self.cfg["space"] if self.cfg["space"] not in ("", " ") else "_"
            candidate = f"{stem}{sep}{n}"
            n += 1
        taken.add(candidate.lower())
        return candidate


def folder_for(asset_type: str) -> str:
    return {"npc": "npcs", "map": "maps", "creature": "creatures", "item": "items",
            "scene": "scenes"}.get(asset_type, asset_type + "s")
