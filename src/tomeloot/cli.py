"""Command line: tomeloot run | scan | process | check | init"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

from tomeloot import __version__
from tomeloot.api import SERVICES, api_key
from tomeloot.config import (BACKDROP_PROVIDERS, BACKGROUND_PROVIDERS, UPSCALE_PROVIDERS, VISION_PROVIDERS,
                             api_key_envs, apply_cli_providers, load_config, provider_options)
from tomeloot.errors import ConfigError, ProviderError, UserError
from tomeloot.styles import NO_STYLE, STYLES, resolve_style
from tomeloot.utils import setup_logging

EXAMPLE_CONFIG = Path(__file__).with_name("tomeloot.example.toml")


def _add_common(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("settings")
    g.add_argument("-c", "--config", help="TOML config file (default: ./tomeloot.toml if present)")
    g.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                   help="override any config value, e.g. --set maps.upscale.factor=2 (repeatable)")
    g.add_argument("-v", "--verbose", action="store_true")
    s = p.add_argument_group("providers per step (override the config)")
    s.add_argument("--vision", choices=VISION_PROVIDERS, help="who names and sorts the images")
    s.add_argument("--map-upscale", choices=UPSCALE_PROVIDERS)
    s.add_argument("--portrait-upscale", choices=UPSCALE_PROVIDERS)
    s.add_argument("--portrait-background", choices=BACKGROUND_PROVIDERS)
    s.add_argument("--portrait-backdrop", choices=BACKDROP_PROVIDERS,
                   help="also save each portrait in front of a painted background that fits its scene")
    styles = ", ".join(f"{k} ({v.label})" for k, v in STYLES.items())
    s.add_argument("--backdrop-style", metavar="STYLE",
                   help=f"art style of the painted backgrounds: {styles}, {NO_STYLE}, or a style from "
                        "[portraits.backdrop.styles] in the config (default: sf2e)")
    s.add_argument("--local", action="store_true",
                   help="run every step locally (no backdrops: they need a cloud model)")


def _scan_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("pdf", nargs="+", help="one or more PDF files")
    p.add_argument("-o", "--out", help="output folder (default: output.dir from the config)")
    p.add_argument("--pages", help="only these pages, e.g. 1-20,35,40-")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tomeloot",
        description="Extract maps and NPC portraits from TTRPG PDFs, upscale them, remove portrait "
                    "backgrounds, optionally paint a fitting backdrop behind each portrait, and name each "
                    "file from the book's own text.")
    parser.add_argument("--version", action="version", version=f"tomeloot {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="scan and process in one go")
    _scan_args(p)
    p.add_argument("--force", action="store_true", help="redo images that are already done")
    _add_common(p)

    p = sub.add_parser("scan", help="extract and name images, write manifest.csv for review (no image processing)")
    _scan_args(p)
    _add_common(p)

    p = sub.add_parser("process", help="upscale / cut out / save everything marked keep=yes in a manifest")
    p.add_argument("manifest", help="book output folder, manifest.csv or manifest.json")
    p.add_argument("--force", action="store_true", help="redo images that are already done")
    _add_common(p)

    p = sub.add_parser("check", help="show which provider runs each step and whether it is ready")
    _add_common(p)

    p = sub.add_parser("init", help="write an example tomeloot.toml and .env")
    p.add_argument("path", nargs="?", default="tomeloot.toml")
    return parser


def _load(args) -> dict:
    cfg = load_config(args.config, args.set)
    apply_cli_providers(cfg, vision=args.vision, map_upscale=args.map_upscale,
                        portrait_upscale=args.portrait_upscale, portrait_background=args.portrait_background,
                        portrait_backdrop=args.portrait_backdrop, backdrop_style=args.backdrop_style,
                        all_local=args.local)
    return cfg


def cmd_init(path: str) -> int:
    target = Path(path)
    if target.exists():
        print(f"{target} already exists, not overwriting.")
    else:
        target.write_text(EXAMPLE_CONFIG.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"Wrote {target}")
    env = target.parent / ".env"
    if not env.exists():
        keys = "".join(f"{var}=\n" for var in api_key_envs().values())
        env.write_text("# API keys (only needed for the providers you use)\n" + keys, encoding="utf-8")
        print(f"Wrote {env} - add your API keys there")
    return 0


def cmd_check(cfg: dict) -> int:
    rows = [("vision", cfg["vision"]["provider"], "vision", cfg["vision"]),
            ("map upscale", cfg["maps"]["upscale"]["provider"], "upscale", cfg["maps"]["upscale"]),
            ("portrait upscale", cfg["portraits"]["upscale"]["provider"], "upscale", cfg["portraits"]["upscale"]),
            ("portrait background", cfg["portraits"]["background"]["provider"], "background",
             cfg["portraits"]["background"]),
            ("portrait backdrop", cfg["portraits"]["backdrop"]["provider"], "backdrop", cfg["portraits"]["backdrop"])]
    ok = True
    for label, provider, kind, step in rows:
        status, detail = "ok", ""
        if provider in ("none", "heuristic"):
            detail = "off" if provider == "none" else "no AI, offline"
        elif provider == "local":
            opts = provider_options(cfg, "local", kind, step)
            if kind == "vision":
                detail = f"{opts['model']} at {opts['base_url']}"
                try:
                    import requests
                    requests.get(opts["base_url"].rstrip("/") + "/models", timeout=3)
                except Exception:
                    status, ok = "server not reachable", False
            elif kind == "upscale":
                detail = f"model {opts['model']}"
                missing = [m for m in ("torch", "spandrel") if importlib.util.find_spec(m) is None]
                if missing:
                    status, ok = f'missing {", ".join(missing)}: pip install "tomeloot[local-upscale]"', False
                else:
                    import torch
                    dev = "cuda" if torch.cuda.is_available() else (
                        "mps" if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available()
                        else "cpu (slow)")
                    detail += f", device {dev}"
            else:
                detail = f"rembg model {opts['model']}"
                if importlib.util.find_spec("rembg") is None:
                    status, ok = 'missing rembg: pip install "tomeloot[local-background]"', False
        else:  # a remote API from api.SERVICES
            opts = provider_options(cfg, provider, kind, step)
            detail = opts.get("model") or opts.get("endpoint") or ""
            if kind == "backdrop":
                mode = step["mode"]
                model = opts.get(mode + "_model", "")
                if provider == "deftrouter":
                    model = f"nano-banana-3 {opts['resolution']}"
                detail = (f"{mode} {model}, {step['aspect']}, "
                          f"style {resolve_style(step).name}, scenes by {cfg['vision']['provider']}")
            try:
                api_key(opts, provider)
            except ConfigError:
                status, ok = f"{opts.get('api_key_env')} is not set (see {SERVICES[provider].docs})", False
        mark = "ok " if status == "ok" else "!! "
        print(f"{mark}{label:<20} {provider:<11} {detail}")
        if status != "ok":
            print(f"   {'':<20} {'':<11} -> {status}")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "init":
        return cmd_init(args.path)
    setup_logging(getattr(args, "verbose", False))
    try:
        cfg = _load(args)
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    if args.command == "check":
        return cmd_check(cfg)

    from tomeloot.pipeline import Pipeline

    pipe = Pipeline(cfg)
    try:
        if args.command == "process":
            return 1 if pipe.process(args.manifest, force=args.force) else 0
        failed = 0
        for pdf in args.pdf:
            book_dir = pipe.scan(pdf, args.pages, args.out)
            if args.command == "run":
                failed += pipe.process(book_dir, force=args.force)
        if failed:
            return 1
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    except (ProviderError, UserError, FileNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Stopped. Run the same command again to continue; finished images are skipped.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
