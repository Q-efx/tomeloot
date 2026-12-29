"""Configuration: built-in defaults, TOML file, .env file and command-line overrides."""

from __future__ import annotations

import copy
import os
import sys
from pathlib import Path
from typing import Any

from tomeloot.api.services import KINDS, SERVICES, providers_for
from tomeloot.errors import ConfigError

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

# The remote APIs come from api.SERVICES; "local", "heuristic" and "none" run on this machine.
VISION_PROVIDERS = (*providers_for("vision"), "local", "heuristic")
UPSCALE_PROVIDERS = (*providers_for("upscale"), "local", "none")
BACKGROUND_PROVIDERS = (*providers_for("background"), "local", "none")
BACKDROP_PROVIDERS = (*providers_for("backdrop"), "none")  # no local painter yet
IMAGE_FORMATS = ("webp", "png", "jpg", "jpeg")

# Every key that can be set is listed here, so this dict doubles as documentation.
DEFAULTS: dict[str, Any] = {
    "output": {
        "dir": "tomeloot-output",  # one sub-folder per book is created inside
    },
    "extract": {
        "min_side": 200,  # skip images whose shorter side is below this many pixels
        "max_repeat_pages": 3,  # an image shown on more pages than this is decoration
        "min_transparent_fraction": 0.01,  # share of see-through pixels to count as "has transparency"
    },
    "context": {
        "nearby_margin": 300,  # points around the image to collect text from (closest first)
        "nearby_chars": 1500,
        "max_candidates": 150,  # names from the whole book passed to the vision model
        "statblock_markers": [
            r"^Armor Class\b", r"^AC\s*\d", r"^Hit Points\b", r"^HP\s*\d", r"^STR\b.*\bDEX\b",
            r"^Perception\s*[+-]?\d", r"^Defen[cs]e\b", r"^Toughness\b", r"^SIZ\b", r"^Challenge\b",
        ],
    },
    "vision": {
        "provider": "openrouter",  # openrouter | mixroute | local | heuristic
        "send_page_preview": True,  # also send the page with the image outlined in red
        "image_max_side": 1024,
        "page_max_side": 1280,
        "concurrency": 4,
        "cache": True,
    },
    "pipeline": {
        "map_types": ["map"],
        "portrait_types": ["npc"],  # add "creature" to also cut out monsters
        "concurrency": 2,  # assets processed in parallel (local models still run one at a time)
    },
    "maps": {
        "source": "embedded",  # embedded | render | both  (render keeps text labels drawn on top)
        "format": "webp",  # webp | png | jpg
        "quality": 92,
        # factor 0 = keep whatever size the provider returns (for presets like SeedVR2's "4k")
        "upscale": {"provider": "local", "factor": 4, "skip_above": 6000, "max_side": 12000},
    },
    "portraits": {
        "format": "png",
        "quality": 95,
        "order": "upscale_then_remove",  # or remove_then_upscale
        "upscale": {"provider": "local", "factor": 4, "skip_above": 3000, "max_side": 6000},
        "background": {"provider": "local", "skip_if_transparent": True},
        # A second copy of each portrait in front of a painted background that fits the scene the
        # character is met in, saved next to the cut-out as <name>_backdrop.webp. Off by default: it
        # costs a cloud image model call per portrait (about $0.03 for the default edit model).
        "backdrop": {
            "provider": "none",  # runware | none
            "mode": "edit",  # edit: an edit model paints the scene around the character | compose: background only
            "aspect": "2:3",  # Foundry VTT's portrait format
            "max_side": 2048,  # saved size, longer side (2:3 -> 1365 x 2048)
            "format": "webp",
            "quality": 90,
            "suffix": "_backdrop",  # Name.png -> Name_backdrop.webp
            "keep_character": True,  # edit: paste the original character back when the model left it in place
            "max_drift": 1.0,  # edit: how much the model may change the character's detail and still be replaced
            "shadow": True,  # compose: soft ground shadow under standing figures
            # Art style preset for the painted background, one per game system (see tomeloot.styles):
            # sf2e (Starfinder 2e) | pf2e (Pathfinder 2e) | dnd5e (D&D 5e) | none | a name from "styles"
            "style": "sf2e",
            # your own presets, or replacements for the built-in ones: {name = {label, genre, art}}
            "styles": {},
            "hint": "",  # notes for the scene writer about this book, e.g. "set on Absalom Station"
        },
    },
    "naming": {
        "template": "{name}",  # fields: {name} {type} {page} {index} {book}
        "unknown": "{type}_p{page:03d}_{index:02d}",
        "space": "_",  # what spaces in names become; use " " to keep them
        "max_length": 80,
    },
    # ---- providers -------------------------------------------------------
    "openrouter": {
        "api_key_env": "OPENROUTER_API_KEY",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "google/gemini-3.1-flash-lite",
        "structured_output": True,
        "temperature": 0,
        "max_tokens": 2000,
        "timeout": 120,
        "extra_body": {},  # passed through, e.g. {"reasoning": {"effort": "low"}}
    },
    "mixroute": {
        # OpenAI-compatible gateway to 250+ models at the providers' own prices: https://mixroute.ai
        "api_key_env": "MIXROUTE_API_KEY",
        "base_url": "https://api.mixroute.ai/v1",
        "model": "gemini-3.5-flash-lite",  # any model from the MixRoute model list that accepts images
        "structured_output": True,
        "temperature": 0,
        "max_tokens": 2000,
        "timeout": 120,
        "extra_body": {},
    },
    "local": {
        # Any OpenAI-compatible server: Ollama, LM Studio, llama.cpp server, vLLM ...
        "vision": {
            "base_url": "http://localhost:11434/v1",
            "model": "qwen3-vl:8b",
            "api_key": "local",
            "structured_output": True,
            "temperature": 0,
            "max_tokens": 2000,
            "timeout": 300,
        },
        "upscale": {
            # A path to a .pth/.safetensors file, a URL, or one of the built-in names:
            # RealESRGAN_x4plus, RealESRGAN_x4plus_anime_6B, RealESRGAN_x2plus
            "model": "RealESRGAN_x4plus",
            "device": "auto",  # auto | cuda | mps | cpu
            "tile": 512,  # 0 = no tiling (needs lots of VRAM)
            "tile_pad": 16,
            "half": True,  # fp16 on CUDA
        },
        "background": {
            # "auto" = birefnet-general with a CUDA GPU, isnet-general-use on CPU.
            # Or any rembg model: birefnet-general, birefnet-portrait, isnet-anime, bria-rmbg, u2net ...
            "model": "auto",
            "alpha_matting": False,
        },
    },
    "runware": {
        "api_key_env": "RUNWARE_API_KEY",
        "base_url": "https://api.runware.ai/v1",
        "timeout": 300,
        "max_upload_mb": 9.5,
        "api_style": "v2",  # v2 (taskType upscale/removeBackground) | legacy (imageUpscale/...)
        "upscale": {"model": "runware:504@1", "allowed_factors": [2, 4], "params": {}},
        # Bria RMBG 2.0 ($0.018/image): softest edges on smoke, hair and glow. runware:112@5 is
        # BiRefNet General, 30x cheaper ($0.0006) and nearly as good on clean outlines.
        "background": {"model": "bria:2@1", "params": {}},
        "backdrop": {
            # Nano Banana 2 Lite ($0.034, about 6 s) keeps the character in place and matches painted
            # book art; FLUX.2 [klein] 9B ($0.003) paints the empty scene for mode "compose".
            "edit_model": "google:nano-banana@2-lite",
            "compose_model": "runware:400@2",
            "width": 0,  # 0 = a size the model accepts for the aspect ratio (848 x 1264 or 1024 x 1536 for 2:3)
            "height": 0,
            "params": {},  # extra task fields, passed through as-is
        },
    },
    "deftrouter": {
        "api_key_env": "DEFTROUTER_API_KEY",
        "base_url": "https://api.deftrouter.com/v1",
        "timeout": 300,
        "backdrop": {"resolution": "2K"},
    },
    "muapi": {
        "api_key_env": "MUAPI_API_KEY",
        "base_url": "https://api.muapi.ai/api/v1",
        "timeout": 600,
        "poll_interval": 3,
        "max_upload_mb": 9.5,
        "upscale": {"endpoint": "ai-image-upscale", "factor_param": "", "params": {}},
        "background": {"endpoint": "ai-background-remover", "params": {}},
    },
}


def api_key_envs(cfg: dict = DEFAULTS) -> dict[str, str]:
    """Remote provider name -> the environment variable that holds its API key."""
    return {name: cfg[name]["api_key_env"] for name in SERVICES}


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load_dotenv(path: Path) -> None:
    """Minimal .env reader: KEY=VALUE lines, existing environment variables win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def parse_set(expr: str) -> tuple[list[str], Any]:
    """Parse ``a.b.c=value``; the value is read as TOML when possible, else as a string."""
    if "=" not in expr:
        raise ConfigError(f"--set expects key=value, got {expr!r}")
    key, raw = expr.split("=", 1)
    try:
        value = tomllib.loads(f"v = {raw.strip()}")["v"]
    except tomllib.TOMLDecodeError:
        value = raw.strip()
    return [k for k in key.strip().split(".") if k], value


def set_path(cfg: dict, keys: list[str], value: Any) -> None:
    node = cfg
    for key in keys[:-1]:
        node = node.setdefault(key, {})
        if not isinstance(node, dict):
            raise ConfigError(f"cannot set {'.'.join(keys)}: {key} is not a table")
    node[keys[-1]] = value


def load_config(path: str | os.PathLike | None = None, overrides: list[str] | None = None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    load_dotenv(Path.cwd() / ".env")
    if path is None:
        candidate = Path.cwd() / "tomeloot.toml"
        path = candidate if candidate.is_file() else None
    if path is not None:
        p = Path(path)
        if not p.is_file():
            raise ConfigError(f"config file not found: {p}")
        with p.open("rb") as fh:
            cfg = deep_merge(cfg, tomllib.load(fh))
        load_dotenv(p.parent / ".env")
    for expr in overrides or []:
        keys, value = parse_set(expr)
        set_path(cfg, keys, value)
    validate(cfg)
    return cfg


def validate(cfg: dict) -> None:
    vp = cfg["vision"]["provider"]
    if vp not in VISION_PROVIDERS:
        raise ConfigError(f"vision.provider must be one of {VISION_PROVIDERS}, got {vp!r}")
    for section, step, allowed in (("maps", "upscale", UPSCALE_PROVIDERS), ("portraits", "upscale", UPSCALE_PROVIDERS),
                                   ("portraits", "background", BACKGROUND_PROVIDERS),
                                   ("portraits", "backdrop", BACKDROP_PROVIDERS)):
        p = cfg[section][step]["provider"]
        if p not in allowed:
            raise ConfigError(f"{section}.{step}.provider must be one of {allowed}, got {p!r}")
    if cfg["maps"]["source"] not in ("embedded", "render", "both"):
        raise ConfigError("maps.source must be embedded, render or both")
    if cfg["portraits"]["order"] not in ("upscale_then_remove", "remove_then_upscale"):
        raise ConfigError("portraits.order must be upscale_then_remove or remove_then_upscale")
    for key, fmt in (("maps.format", cfg["maps"]["format"]), ("portraits.format", cfg["portraits"]["format"]),
                     ("portraits.backdrop.format", cfg["portraits"]["backdrop"]["format"])):
        if str(fmt).lower().lstrip(".") not in IMAGE_FORMATS:
            raise ConfigError(f"{key} must be one of webp, png, jpg; got {fmt!r}")
    bd = cfg["portraits"]["backdrop"]
    if bd["mode"] not in ("edit", "compose"):
        raise ConfigError("portraits.backdrop.mode must be edit or compose")
    from tomeloot.imaging.backdrop import parse_aspect  # here, not at the top: imaging imports config

    aspect = parse_aspect(bd["aspect"])
    if bd["provider"] == "deftrouter":
        from tomeloot.imaging.remote import DeftrouterBackdropPainter

        DeftrouterBackdropPainter.ratio(aspect)
        opts = provider_options(cfg, "deftrouter", "backdrop", bd)
        if str(opts["resolution"]) not in DeftrouterBackdropPainter.prices:
            raise ConfigError("Nano Banana 3 resolution must be 1K, 2K, 4K or 8K")
    from tomeloot.styles import resolve_style

    resolve_style(bd)  # an unknown style name or a malformed custom style is a config error
    if int(bd["max_side"]) < 256:
        raise ConfigError("portraits.backdrop.max_side must be at least 256")


def provider_options(cfg: dict, provider: str, kind: str, step_cfg: dict | None = None) -> dict:
    """Options for one provider doing one kind of work ("vision", "upscale", "background", "backdrop").

    Merges, in order: the provider's shared settings (api key, base url ...), its settings for this
    kind of work, and an optional per-step override table such as ``[portraits.upscale.runware]``.
    """
    block = cfg.get(provider, {})
    # everything except the per-kind tables is shared (this keeps dict values such as extra_body)
    shared = {k: v for k, v in block.items() if k not in KINDS}
    opts = deep_merge(shared, block.get(kind, {}))
    if step_cfg and isinstance(step_cfg.get(provider), dict):
        opts = deep_merge(opts, step_cfg[provider])
    return opts


def apply_cli_providers(cfg: dict, *, vision=None, map_upscale=None, portrait_upscale=None,
                        portrait_background=None, portrait_backdrop=None, backdrop_style=None,
                        all_local=False) -> None:
    if all_local:
        cfg["vision"]["provider"] = "local"
        cfg["maps"]["upscale"]["provider"] = "local"
        cfg["portraits"]["upscale"]["provider"] = "local"
        cfg["portraits"]["background"]["provider"] = "local"
        cfg["portraits"]["backdrop"]["provider"] = "none"  # there is no local painter: nothing leaves the machine
    if vision:
        cfg["vision"]["provider"] = vision
    if map_upscale:
        cfg["maps"]["upscale"]["provider"] = map_upscale
    if portrait_upscale:
        cfg["portraits"]["upscale"]["provider"] = portrait_upscale
    if portrait_background:
        cfg["portraits"]["background"]["provider"] = portrait_background
    if portrait_backdrop:
        cfg["portraits"]["backdrop"]["provider"] = portrait_backdrop
    if backdrop_style:
        cfg["portraits"]["backdrop"]["style"] = backdrop_style
    validate(cfg)
