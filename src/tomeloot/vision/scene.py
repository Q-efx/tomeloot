"""The scene writer: where in the book a character is met, as a prompt for the backdrop painter.

It runs on the vision provider, looks at the picture and the text around it, and returns how the
subject is framed (bust, full figure, floating) and one paragraph describing only the background.
"""

from __future__ import annotations

from dataclasses import dataclass

from tomeloot.models import FRAMINGS, Asset
from tomeloot.styles import Style

SCENE_VERSION = 1

SCENE_SYSTEM = (
    "You are the art director for character portraits from tabletop role-playing game (TTRPG) books. "
    "A character or creature was cut out of a book illustration; an image model will paint a new "
    "background behind it. Reply with a single JSON object and nothing else."
)

SCENE_INSTRUCTIONS = """Find out from the book text where this character or creature is met: a ship, a city district,
a temple, a plane, a wilderness ...
If the text does not say, pick a setting that fits the character and the book's genre ({genre_rule}).

Write "scene": one paragraph of 40 to 70 words for the image model, describing ONLY the background environment:
- the place, with two or three concrete features (architecture, props, sky, terrain)
- time of day, light sources and light direction that match the light on the character, colour palette and mood
{art_rule}
- keep the middle of the picture behind the character calm and slightly out of focus
Never mention the character, people, creatures, text, logos, frames or borders.

Also say how the subject is framed:
- "bust": cut off at the chest or waist (head and shoulders, half figure)
- "full": the whole body, standing or sitting on the ground
- "floating": flying, swimming or hovering, not touching the ground

Return JSON: {"framing": "bust" | "full" | "floating", "setting": "2 to 6 words naming the place", "scene": "..."}"""

SCENE_SCHEMA = {
    "type": "object",
    "properties": {
        "framing": {"type": "string", "enum": list(FRAMINGS)},
        "setting": {"type": "string"},
        "scene": {"type": "string"},
    },
    "required": ["framing", "setting", "scene"],
    "additionalProperties": False,
}


@dataclass
class Scene:
    framing: str  # one of FRAMINGS, or "" = work it out from the cut-out
    scene: str
    setting: str = ""

    @classmethod
    def coerce(cls, data: dict) -> "Scene":
        framing = str(data.get("framing") or "").strip().lower()
        return cls(framing=framing if framing in FRAMINGS else "",
                   scene=" ".join(str(data.get("scene") or "").split()),
                   setting=str(data.get("setting") or "").strip())


GENRE_GUESS = "science fantasy for Starfinder, high fantasy for Pathfinder or D&D, and so on"
ART_FROM_PICTURE = ('- the art style of the picture (for example "painterly digital illustration with soft brushwork"), '
                    "so the\n  background matches the character")
ART_FROM_STYLE = "- no art style, medium or brushwork: that is added separately"


def scene_instructions(style: Style | None = None) -> str:
    """The instructions, adapted to the art style preset: with one, the scene writer is told the game's
    world and leaves the art style out (the preset's own description is added to the image prompt)."""
    active = style is not None and style.active
    genre = "the game system and world described above" if active and style.genre else GENRE_GUESS
    art = ART_FROM_STYLE if active and style.art else ART_FROM_PICTURE
    # replace, not format: the JSON example below has braces of its own
    return SCENE_INSTRUCTIONS.replace("{genre_rule}", genre).replace("{art_rule}", art)


def build_scene_prompt(asset: Asset, book_title: str, hint: str = "", style: Style | None = None) -> str:
    parts = [
        f"Book: {book_title}",
        f"Subject: {asset.name or '(unnamed)'} ({asset.type}), page {asset.page}",
        f"Book section: {asset.section or '(unknown)'}",
        f"Heading above the image: {asset.heading or '(none)'}",
        f"Caption: {asset.caption or '(none)'}",
        "Text around the image (closest first):",
        '"""',
        asset.nearby_text or "(no text)",
        '"""',
    ]
    if style is not None and style.genre:
        parts.append(f"Game system and world: {style.genre}")
    if hint:
        parts.append(f"Notes from the reader about this book: {hint}")
    parts += ["", scene_instructions(style)]
    return "\n".join(parts)


def fallback_scene(asset: Asset, hint: str = "", style: Style | None = None) -> Scene:
    """Without a vision model (heuristic), or when the model failed: a neutral, atmospheric setting."""
    subject = asset.name or ("this creature" if asset.type == "creature" else "this character")
    world = f" in the world of {style.label}" if style is not None and style.genre and style.label else ""
    look = ("The middle of the picture is calm and slightly out of focus." if style is not None and style.art else
            "Painterly digital illustration in the style of tabletop role-playing game book art, the middle of "
            "the picture calm and slightly out of focus.")
    text = (f"An atmospheric environment{world} that suits {subject}, with soft directional light and gentle "
            f"atmospheric haze. {look}")
    if hint:
        text += f" {hint}"
    return Scene(framing="", scene=text)
