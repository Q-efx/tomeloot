"""Art style presets for portrait backdrops, one per game system.

A style has two parts:

- ``genre``: told to the scene writer, so it picks settings that belong in the game's world when the
  book text does not say where a character is met.
- ``art``: added to the image model's prompt, so the painted background looks like the system's
  sourcebook art.

The prompts describe the look in plain words instead of naming publishers or artists: image models
follow concrete descriptions (palette, light, brushwork) far better than a product name, and it
keeps them from imitating any one living artist.

Research behind the presets (November 2026):

- Starfinder 2e: science fantasy where magic and high technology meet ("fantasy and sci-fi elements
  harmonize", Paizo on the Player Core cover). Clean, colourful digital painting with glowing tech and
  neon accents, sleek starship and station architecture with an arcane touch.
- Pathfinder 2e: heroic high fantasy, set by the iconic character art: dense, angular, gear-heavy
  figures painted traditionally, with second-edition art moving to more realistic lighting with bounce
  light and fewer solid blacks. Warm, earthy, lived-in world with vivid magic.
- D&D 5e: "generally rather painterly, more realistic than cartoony/stylized, and richly colorful"
  (a Wizards of the Coast illustrator), with cinematic heroic-fantasy lighting.
"""

from __future__ import annotations

from dataclasses import dataclass

from tomeloot.errors import ConfigError

NO_STYLE = "none"


@dataclass(frozen=True)
class Style:
    name: str
    label: str = ""
    genre: str = ""  # for the scene writer: the world and the kind of places in it
    art: str = ""  # for the image model: how the background is painted

    @property
    def active(self) -> bool:
        return bool(self.genre or self.art)


STYLES: dict[str, Style] = {
    "sf2e": Style(
        name="sf2e",
        label="Starfinder Second Edition",
        genre=(
            "Starfinder Second Edition: science fantasy where magic and high technology exist side by side. "
            "Typical places: a vast, crowded space station city with layered walkways and holographic signs, "
            "starship bridges, corridors and cargo holds, neon-lit alien markets and cantinas, corporate labs, "
            "frontier colonies on alien worlds with strange plants, odd skies and several moons, ancient alien "
            "ruins, and the shimmering void of hyperspace."
        ),
        art=(
            "Art style: polished science-fantasy digital painting like a modern tabletop RPG sourcebook "
            "illustration. Clean, readable shapes and crisp edges, saturated colours with teal, cyan, magenta "
            "and warm amber accents, glowing holographic screens and neon light sources, strong rim light "
            "against cooler ambient shadows, sleek curved sci-fi architecture with subtle arcane details, smooth "
            "painterly rendering with soft gradients, not photorealistic."
        ),
    ),
    "pf2e": Style(
        name="pf2e",
        label="Pathfinder Second Edition",
        genre=(
            "Pathfinder Second Edition: heroic high fantasy in a rich, diverse, lived-in world. Typical places: "
            "a sprawling cosmopolitan city with stacked old-world architecture, market squares and harbours, "
            "temples to many gods, crumbling ancient ruins and dungeons, dense forests, misty swamps, deserts "
            "with sun-baked monuments, frozen mountain passes, and gothic towns where the adventure turns dark."
        ),
        art=(
            "Art style: richly detailed heroic fantasy painting like a modern tabletop RPG sourcebook "
            "illustration. Dynamic, slightly angular forms, warm earthy palette of ochre, umber, brick red and "
            "deep green with vivid jewel-toned magical light, dramatic directional light with soft bounce light "
            "and few pure blacks, weathered stone, wood, cloth and metal with tactile texture, visible hand-painted "
            "brushwork, not photorealistic."
        ),
    ),
    "dnd5e": Style(
        name="dnd5e",
        label="Dungeons & Dragons 5th Edition",
        genre=(
            "Dungeons & Dragons fifth edition: classic heroic high fantasy. Typical places: castles and keeps, "
            "cosy taverns and market towns, torch-lit dungeons and vast underground caverns, enchanted forests, "
            "windswept mountain passes, wizard towers, dragon lairs heaped with treasure, and strange otherworldly "
            "planes."
        ),
        art=(
            "Art style: painterly high-fantasy illustration like a modern tabletop RPG sourcebook painting. "
            "Realistic proportions, perspective and light rather than cartoonish or stylised, rich saturated "
            "colours, cinematic lighting with warm key light, cool shadows and glowing magical highlights, deep "
            "atmospheric perspective with haze and light rays, detailed but soft brushwork like a digital oil "
            "painting."
        ),
    ),
}


def _custom_styles(step_cfg: dict) -> dict[str, Style]:
    """Styles defined in ``[portraits.backdrop.styles.<name>]`` (they may also replace a built-in one)."""
    out = {}
    for raw, entry in (step_cfg.get("styles") or {}).items():
        name = str(raw).strip().lower()
        if not isinstance(entry, dict):
            raise ConfigError(f"portraits.backdrop.styles.{name} must be a table with genre and art")
        unknown = set(entry) - {"label", "genre", "art"}
        if unknown:
            raise ConfigError(f"portraits.backdrop.styles.{name}: unknown keys {sorted(unknown)} "
                              "(allowed: label, genre, art)")
        out[name] = Style(name=name, label=str(entry.get("label") or raw),
                               genre=" ".join(str(entry.get("genre") or "").split()),
                               art=" ".join(str(entry.get("art") or "").split()))
    return out


def style_names(step_cfg: dict | None = None) -> list[str]:
    return [*dict.fromkeys([*STYLES, *_custom_styles(step_cfg or {})]), NO_STYLE]


def resolve_style(step_cfg: dict) -> Style:
    """The style chosen in ``portraits.backdrop.style``; ``"none"`` (or empty) = no preset."""
    name = str(step_cfg.get("style") or NO_STYLE).strip().lower()
    if name == NO_STYLE:
        return Style(name=NO_STYLE)
    styles = {**STYLES, **_custom_styles(step_cfg)}
    if name not in styles:
        raise ConfigError(f"portraits.backdrop.style must be one of {style_names(step_cfg)}, got {name!r}")
    return styles[name]
