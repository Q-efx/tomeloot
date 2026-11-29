"""The prompt and JSON schema used by every vision provider."""

from __future__ import annotations

import json
import re

from tomeloot.models import ASSET_TYPES, Asset

PROMPT_VERSION = 1

SYSTEM = (
    "You catalogue artwork extracted from tabletop role-playing game (TTRPG) books. "
    "For each image you get the picture itself, often a small preview of the page it sits on "
    "(the image is outlined in red), and text from the book. Decide what the image shows and what "
    "the book calls it. Reply with a single JSON object and nothing else."
)

INSTRUCTIONS = """Classify the image as exactly one type:
- "map": any map: world, region, city, dungeon, building floor plan, battle map, hex or grid map.
- "npc": a portrait or figure of one specific character (person or humanoid) the book describes.
- "creature": a monster or animal illustration.
- "item": an object, weapon, treasure, handout or prop.
- "scene": an illustration of a scene or landscape without a single subject.
- "decoration": borders, textures, page backgrounds, ornaments, logos, icons.
- "other": anything else.

Name rules:
- Use the name exactly as the book prints it, and prefer a name from the lists above.
- Map: use its title or caption without numbering ("Map 3: The Sunken Temple" -> "The Sunken Temple").
  If it has no title, use the place it shows.
- NPC or creature: the character's or creature's name only, no stats or text in parentheses.
- The nearest stat block or the name printed next to the picture is usually the right one.
- If you cannot tell, use "" for the name and a low confidence.

Return JSON: {"type": "...", "name": "...", "confidence": 0.0 to 1.0, "reason": "max 20 words"}"""

SCHEMA = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": list(ASSET_TYPES)},
        "name": {"type": "string"},
        "confidence": {"type": "number"},
        "reason": {"type": "string"},
    },
    "required": ["type", "name", "confidence", "reason"],
    "additionalProperties": False,
}


def _join(items: list[str], limit_chars: int) -> str:
    out, total = [], 0
    for it in items:
        if total + len(it) + 2 > limit_chars:
            break
        out.append(it)
        total += len(it) + 2
    return "; ".join(out) if out else "(none found)"


def build_prompt(asset: Asset, book_title: str, page_count: int, characters: list[str],
                 places: list[str]) -> str:
    parts = [
        f"Book: {book_title}",
        f"Page: {asset.page} of {page_count}",
        f"Image size: {asset.width} x {asset.height} px"
        + (" (has a transparent background)" if asset.has_alpha else ""),
        f"Book section: {asset.section or '(unknown)'}",
        f"Heading above the image: {asset.heading or '(none)'}",
        f"Caption: {asset.caption or '(none)'}",
        f"Names on this page (stat blocks, bold names): {_join(asset.page_names, 600)}",
        "Text around the image (closest first):",
        '"""',
        asset.nearby_text or "(no text)",
        '"""',
        f"Named characters in the whole book: {_join(characters, 2500)}",
        f"Places and map titles in the whole book: {_join(places, 2500)}",
        "",
        INSTRUCTIONS,
    ]
    return "\n".join(parts)


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


def parse_json_loose(text: str) -> dict:
    """Get a JSON object out of a model reply that may have fences or chatter around it."""
    if not text:
        raise ValueError("empty reply")
    text = text.strip()
    m = _FENCE.search(text)
    if m:
        text = m.group(1).strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    # last balanced {...} block
    depth, start, last = 0, None, None
    for i, ch in enumerate(text):
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                last = text[start:i + 1]
    if last:
        return json.loads(last)
    raise ValueError(f"no JSON object in reply: {text[:200]}")
