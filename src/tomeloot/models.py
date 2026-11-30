"""Data passed between the pipeline stages."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

ASSET_TYPES = ("map", "npc", "creature", "item", "scene", "decoration", "other")
FRAMINGS = ("full", "bust", "floating")  # how a portrait's subject sits in its backdrop


@dataclass
class Asset:
    """One image found in the PDF, plus everything we learned about it."""

    id: str
    page: int  # 1-based
    index: int  # position on the page, 1-based
    xref: int
    bbox: list[float]  # x0, y0, x1, y1 in PDF points
    page_size: list[float]  # width, height in PDF points
    width: int
    height: int
    has_alpha: bool
    sha1: str
    original: str  # path relative to the book's output folder
    # context from the PDF text
    heading: str = ""
    section: str = ""
    caption: str = ""
    nearby_text: str = ""
    page_names: list[str] = field(default_factory=list)
    # classification
    type: str = "other"
    name: str = ""
    confidence: float = 0.0
    reason: str = ""
    keep: bool = False
    vision_type: str = ""  # what the vision step said, to tell your manual edits apart on a re-scan
    vision_name: str = ""
    # backdrop (portraits only): where the character is met and how it is framed, written by the
    # scene writer at scan time and editable in manifest.csv; "" = write / work out when needed
    framing: str = ""  # full | bust | floating
    scene: str = ""
    backdrop_key: str = ""  # what the saved backdrop was made from; a change redoes just the backdrop
    # results
    outputs: list[str] = field(default_factory=list)
    status: str = ""
    cost: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Asset":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class Classification:
    type: str
    name: str
    confidence: float
    reason: str = ""

    @classmethod
    def coerce(cls, data: dict) -> "Classification":
        t = str(data.get("type", "other")).strip().lower()
        if t not in ASSET_TYPES:
            t = {"portrait": "npc", "character": "npc", "monster": "creature", "battlemap": "map",
                 "illustration": "scene", "texture": "decoration", "border": "decoration"}.get(t, "other")
        try:
            conf = float(data.get("confidence", 0.0))
        except (TypeError, ValueError):
            conf = 0.0
        return cls(type=t, name=str(data.get("name") or "").strip(),
                   confidence=max(0.0, min(1.0, conf)), reason=str(data.get("reason") or "").strip())
