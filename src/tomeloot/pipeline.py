"""scan = extract images + read context + classify/name; process = upscale / cut out / save."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pymupdf
from PIL import Image

from tomeloot.errors import ConfigError, UserError
from tomeloot.imaging import (backdrop_key, background_step, make_backdrop, make_backdrop_painter,
                              make_background_remover, make_upscaler, upscale_step)
from tomeloot.manifest import read_manifest, write_manifest
from tomeloot.models import Asset
from tomeloot.naming import NameRegistry, clean_name, folder_for, safe_filename
from tomeloot.pdf import DocumentIndex, extract_assets, parse_pages, render_page_preview, render_region
from tomeloot.styles import resolve_style
from tomeloot.utils import log, save_image, thumbnail, with_ext
from tomeloot.vision import (PROMPT_VERSION, SCENE_VERSION, HeuristicVision, Scene, VisionRequest, build_prompt,
                             build_scene_prompt, fallback_scene, make_vision_provider)

# Status of a portrait whose cut-out is saved but whose backdrop failed: the next run only retries the backdrop.
BACKDROP_FAILED = "error: backdrop failed"


class VisionCache:
    def __init__(self, path: Path, enabled: bool):
        self.path = path
        self.enabled = enabled
        self.lock = threading.Lock()
        self.data: dict = {}
        if enabled and path.is_file():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                self.data = {}

    def get(self, key: str):
        return self.data.get(key) if self.enabled else None

    def put(self, key: str, value: dict) -> None:
        if not self.enabled:
            return
        with self.lock:
            self.data[key] = value
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, indent=1, ensure_ascii=False), encoding="utf-8")


class Pipeline:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.doc_lock = threading.Lock()  # PyMuPDF documents are not thread-safe

    # ================================================================ scan
    def scan(self, pdf_path: str | Path, pages_expr: str | None = None, out_dir: str | Path | None = None) -> Path:
        pdf_path = Path(pdf_path).resolve()
        try:  # PyMuPDF's own FileNotFoundError is not the builtin one
            doc = pymupdf.open(pdf_path)
        except pymupdf.FileNotFoundError:
            raise UserError(f"file not found: {pdf_path}") from None
        except (pymupdf.FileDataError, pymupdf.EmptyFileError) as exc:
            raise UserError(f"cannot open {pdf_path.name} as a PDF: {exc}") from None
        if doc.needs_pass:
            raise UserError(f"{pdf_path.name} is password protected")
        t0 = time.monotonic()
        index = DocumentIndex(doc, self.cfg)
        book_slug = safe_filename(Path(pdf_path).stem, "_", 80) or "book"
        book_dir = Path(out_dir or self.cfg["output"]["dir"]) / book_slug
        pages = parse_pages(pages_expr, len(doc))
        log.info("%s: %d pages, title %r", pdf_path.name, len(doc), index.title)
        assets = extract_assets(doc, index, self.cfg, book_dir, pages)
        log.info("Found %d images worth looking at (%.1fs)", len(assets), time.monotonic() - t0)

        provider = make_vision_provider(self.cfg)
        self._classify(assets, doc, index, book_dir, provider)

        map_types = set(self.cfg["pipeline"]["map_types"])
        portrait_types = set(self.cfg["pipeline"]["portrait_types"])
        for a in assets:
            a.keep = a.type in map_types or a.type in portrait_types
        self._carry_over_edits(book_dir, assets, map_types | portrait_types)
        if self.cfg["portraits"]["backdrop"]["provider"] != "none":
            self._describe_scenes([a for a in assets if a.keep and a.type in portrait_types], book_dir, provider,
                                  index.title)
        meta = {"pdf": str(pdf_path), "book": index.title, "book_slug": book_slug, "page_count": len(doc),
                "vision": provider.cache_key, "kept_types": sorted(map_types | portrait_types),
                "characters": index.character_candidates(), "places": index.place_candidates()}
        write_manifest(book_dir, meta, assets, backup=True)
        self._print_scan_summary(assets, book_dir)
        return book_dir

    def _classify(self, assets: list[Asset], doc, index: DocumentIndex, book_dir: Path, provider) -> None:
        vcfg = self.cfg["vision"]
        cache = VisionCache(book_dir / ".cache" / "vision.json", bool(vcfg["cache"]))
        characters, places = index.character_candidates(), index.place_candidates()
        heuristic = isinstance(provider, HeuristicVision)
        done = 0
        lock = threading.Lock()

        def work(asset: Asset) -> None:
            key = f"{asset.sha1}:{provider.cache_key}:p{PROMPT_VERSION}"
            cached = cache.get(key)
            if cached:
                result = cached
            else:
                img = Image.open(book_dir / asset.original)
                thumb = thumbnail(img, int(vcfg["image_max_side"]))
                preview = None
                if vcfg["send_page_preview"] and not heuristic:
                    with self.doc_lock:
                        preview = render_page_preview(doc, asset.page - 1, asset.bbox, int(vcfg["page_max_side"]))
                prompt = build_prompt(asset, index.title, len(doc), characters, places)
                c = provider.classify(VisionRequest(asset, prompt, thumb, preview))
                result = {"type": c.type, "name": clean_name(c.name), "confidence": c.confidence, "reason": c.reason}
                if not heuristic:
                    cache.put(key, result)
            asset.type, asset.name = result["type"], result["name"]
            asset.vision_type, asset.vision_name = asset.type, asset.name
            asset.confidence, asset.reason = float(result["confidence"]), result["reason"]

        workers = 1 if heuristic else max(1, int(vcfg["concurrency"]))
        log.info("Classifying with %s ...", provider.cache_key)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(work, a): a for a in assets}
            try:
                for fut in as_completed(futures):
                    a = futures[fut]
                    try:
                        fut.result()
                    except Exception as exc:  # keep going; the asset can be fixed by hand in the CSV
                        a.type, a.name, a.confidence = "other", "", 0.0
                        # record it as the vision result, or the next scan would take this for a
                        # manual edit and keep it over a classification that worked
                        a.vision_type, a.vision_name = a.type, a.name
                        a.status = f"vision error: {exc}"
                        log.warning("%s: vision failed: %s", a.id, exc)
                    with lock:
                        done += 1
                        log.info("[%d/%d] %s page %d: %s %r (%.2f)", done, len(assets), a.id, a.page, a.type,
                                 a.name, a.confidence)
            except KeyboardInterrupt:
                pool.shutdown(wait=False, cancel_futures=True)  # drop what has not started yet
                raise

    @staticmethod
    def _carry_over_edits(book_dir: Path, assets: list[Asset], wanted: set[str]) -> None:
        """On a re-scan keep what you changed by hand in manifest.csv, and what was already processed."""
        if not (book_dir / "manifest.json").is_file():
            return
        try:
            _, old_meta, old_assets = read_manifest(book_dir)
        except (OSError, ValueError, TypeError) as exc:
            log.warning("Could not read the previous manifest (%s); starting fresh", exc)
            return
        # "keep" counts as edited when it differs from what the scan that wrote it would have set, so
        # compare with the types wanted back then: changing pipeline.*_types must apply on a re-scan.
        prev_wanted = set(old_meta.get("kept_types") or wanted)
        old = {(a.id, a.sha1): a for a in old_assets}
        kept = 0
        for a in assets:
            prev = old.get((a.id, a.sha1))
            if prev is None:
                continue
            relabeled = prev.type != prev.vision_type or prev.name != prev.vision_name
            keep_edited = prev.keep != (prev.type in prev_wanted)
            if relabeled:
                a.type, a.name = prev.type, prev.name
                a.keep = prev.keep if keep_edited else a.type in wanted
            elif keep_edited:
                a.keep = prev.keep
            if relabeled or keep_edited:
                kept += 1
            a.framing, a.scene = prev.framing, prev.scene  # written for this very image; maybe edited by hand
            if (prev.status.startswith(("done", BACKDROP_FAILED)) and (a.type, a.name) == (prev.type, prev.name)):
                a.outputs, a.status, a.cost = prev.outputs, prev.status, prev.cost
                a.backdrop_key = prev.backdrop_key
        if kept:
            log.info("Kept %d manual edits from the previous manifest.csv", kept)

    def _describe_scenes(self, assets: list[Asset], book_dir: Path, provider, book_title: str) -> None:
        """Write the backdrop scene (and framing) for portraits that have none yet. An empty scene in
        manifest.csv is written again; one you typed is kept."""
        todo = [a for a in assets if not a.scene]
        if not todo:
            return
        vcfg = self.cfg["vision"]
        hint = " ".join(str(self.cfg["portraits"]["backdrop"].get("hint") or "").split())
        style = resolve_style(self.cfg["portraits"]["backdrop"])
        if isinstance(provider, HeuristicVision):
            for a in todo:
                a.scene = fallback_scene(a, hint, style).scene
            log.info("Backdrop scenes: %d generic ones (no vision model); write your own in manifest.csv", len(todo))
            return
        cache = VisionCache(book_dir / ".cache" / "vision.json", bool(vcfg["cache"]))
        # the hint and the style's world steer the scene writer: a change writes the scenes again
        steer = "\x1f".join(x for x in (hint, style.genre, style.art and "no-art") if x)
        tag = f":{hashlib.sha1(steer.encode('utf-8')).hexdigest()[:8]}" if steer else ""
        done = 0
        lock = threading.Lock()

        def work(asset: Asset) -> Scene:
            key = f"scene:{asset.sha1}:{provider.cache_key}:s{SCENE_VERSION}{tag}"
            cached = cache.get(key)
            if cached:
                return Scene.coerce(cached)
            img = Image.open(book_dir / asset.original)  # the original: it may show more of the setting
            prompt = build_scene_prompt(asset, book_title, hint, style)
            scene = provider.describe_scene(VisionRequest(asset, prompt, thumbnail(img, int(vcfg["image_max_side"]))))
            if not scene.scene:
                raise ValueError("the model wrote no scene")
            cache.put(key, {"framing": scene.framing, "setting": scene.setting, "scene": scene.scene})
            return scene

        log.info("Writing backdrop scenes for %d portraits with %s ...", len(todo), provider.cache_key)
        with ThreadPoolExecutor(max_workers=max(1, int(vcfg["concurrency"]))) as pool:
            futures = {pool.submit(work, a): a for a in todo}
            try:
                for fut in as_completed(futures):
                    a = futures[fut]
                    try:
                        scene = fut.result()
                    except Exception as exc:  # left empty: tried again on the next run, generic until then
                        log.warning("%s: scene writer failed (%s); tried again on the next run", a.id, exc)
                        continue
                    a.scene = scene.scene
                    a.framing = a.framing or scene.framing
                    with lock:
                        done += 1
                        log.info("[%d/%d] %s %r: %s, %s", done, len(todo), a.id, a.name, a.framing or "framing ?",
                                 scene.setting or a.scene[:60])
            except KeyboardInterrupt:
                pool.shutdown(wait=False, cancel_futures=True)
                raise

    @staticmethod
    def _print_scan_summary(assets: list[Asset], book_dir: Path) -> None:
        kept = [a for a in assets if a.keep]
        by_type: dict[str, int] = {}
        for a in assets:
            by_type[a.type] = by_type.get(a.type, 0) + 1
        log.info("Types: %s", ", ".join(f"{n} {t}" for t, n in sorted(by_type.items())) or "none")
        unsure = [a for a in kept if not a.name or a.confidence < 0.5]
        log.info("%d images will be processed; %d have no name or low confidence. Review: %s",
                 len(kept), len(unsure), book_dir / "manifest.csv")

    # ================================================================ process
    def process(self, manifest: str | Path, force: bool = False) -> int:
        """Returns the number of images that failed."""
        book_dir, meta, assets = read_manifest(Path(manifest))
        cfg = self.cfg
        map_types = set(cfg["pipeline"]["map_types"])
        portrait_types = set(cfg["pipeline"]["portrait_types"])
        todo = [a for a in assets if a.keep and (a.type in map_types or a.type in portrait_types)]
        if not todo:
            log.info("Nothing to process (no kept maps or portraits in the manifest).")
            write_manifest(book_dir, meta, assets)
            return 0

        need_maps = any(a.type in map_types for a in todo)
        need_portraits = any(a.type in portrait_types for a in todo)
        map_up = make_upscaler(cfg, cfg["maps"]["upscale"]) if need_maps else None
        por_up = make_upscaler(cfg, cfg["portraits"]["upscale"]) if need_portraits else None
        por_bg = make_background_remover(cfg, cfg["portraits"]["background"]) if need_portraits else None
        painter = make_backdrop_painter(cfg, cfg["portraits"]["backdrop"]) if need_portraits else None
        if painter is not None:
            portraits = [a for a in todo if a.type in portrait_types]
            if any(not a.scene for a in portraits):  # made a portrait after the scan, or scanned without backdrops
                try:
                    writer = make_vision_provider(cfg)
                except ConfigError as exc:
                    log.warning("Cannot write backdrop scenes with the vision provider (%s); using generic ones", exc)
                    writer = HeuristicVision()
                self._describe_scenes(portraits, book_dir, writer, meta.get("book") or book_dir.name)

        doc = None
        if need_maps and cfg["maps"]["source"] != "embedded":
            pdf = Path(meta.get("pdf", ""))
            if pdf.is_file():
                doc = pymupdf.open(pdf)
            else:
                log.warning("PDF %s not found: maps.source=%s needs it, using embedded images",
                            pdf, cfg["maps"]["source"])

        registry = NameRegistry(cfg, meta.get("book_slug", book_dir.name))
        plan = []
        for a in todo:
            folder = folder_for(a.type)
            stem = registry.stem(folder, name=a.name, type=a.type, page=a.page, index=a.index)
            plan.append((a, folder, stem))

        log.info("Processing %d images (maps: %s, portraits: upscale %s, background %s, backdrop %s)", len(plan),
                 cfg["maps"]["upscale"]["provider"], cfg["portraits"]["upscale"]["provider"],
                 cfg["portraits"]["background"]["provider"], cfg["portraits"]["backdrop"]["provider"])
        counter = {"n": 0}
        lock = threading.Lock()

        def work(item):
            a, folder, stem = item
            if a.type in map_types:
                self._process_map(a, book_dir, folder, stem, map_up, doc, force)
            else:
                self._process_portrait(a, book_dir, folder, stem, por_up, por_bg, painter, force)

        with ThreadPoolExecutor(max_workers=max(1, int(cfg["pipeline"]["concurrency"]))) as pool:
            futures = {pool.submit(work, item): item[0] for item in plan}
            try:
                for fut in as_completed(futures):
                    a = futures[fut]
                    try:
                        fut.result()
                    except Exception as exc:
                        a.status = f"error: {exc}"
                        log.error("%s: %s", a.id, exc)
                    with lock:
                        counter["n"] += 1
                        log.info("[%d/%d] %s -> %s (%s)", counter["n"], len(plan), a.id,
                                 " ; ".join(a.outputs) or "-", a.status)
                        write_manifest(book_dir, meta, assets)
            except KeyboardInterrupt:
                # Do not start (and pay for) the images still queued; let the ones in progress finish
                # so their results are recorded and skipped on the next run.
                log.warning("Stopping: finishing the images in progress, the rest is left for the next run")
                pool.shutdown(wait=True, cancel_futures=True)
                write_manifest(book_dir, meta, assets)
                raise

        errors = [a for a in plan if a[0].status.startswith("error")]
        total_cost = sum(a.cost for a in assets)
        log.info("Done: %d saved, %d errors%s. Output: %s", len(plan) - len(errors), len(errors),
                 f", API cost about ${total_cost:.4f}" if total_cost else "", book_dir)
        if errors:
            log.info("Fix the cause and run 'tomeloot process %s' again; finished images are skipped.", book_dir)
        return len(errors)

    def _existing(self, a: Asset, paths: list[Path], book_dir: Path, force: bool) -> bool:
        if force or not a.status.startswith("done"):
            return False
        rel = [str(p.relative_to(book_dir)).replace("\\", "/") for p in paths]
        return all(p.is_file() for p in paths) and sorted(rel) == sorted(a.outputs)

    def _process_map(self, a: Asset, book_dir: Path, folder: str, stem: str, upscaler, doc, force: bool) -> None:
        mcfg = self.cfg["maps"]
        fmt = mcfg["format"]
        source = mcfg["source"] if doc is not None else "embedded"
        sep = self.cfg["naming"]["space"] if self.cfg["naming"]["space"] not in ("", " ") else "_"
        variants = []
        if source in ("embedded", "both"):
            variants.append(("", None))
        if source in ("render", "both"):
            variants.append((f"{sep}labeled" if source == "both" else "", "render"))
        bases = [book_dir / folder / (stem + suffix) for suffix, _ in variants]
        if self._existing(a, [with_ext(b, fmt) for b in bases], book_dir, force):
            return
        outputs, notes, cost = [], [], 0.0
        for (_suffix, kind), path in zip(variants, bases):
            if kind == "render":
                with self.doc_lock:
                    img = render_region(doc, a.page - 1, a.bbox, a.width)
            else:
                img = Image.open(book_dir / a.original)
                img.load()
            out, c, note = upscale_step(img, upscaler, mcfg["upscale"])
            saved = save_image(out, path, fmt, int(mcfg["quality"]))
            outputs.append(str(saved.relative_to(book_dir)).replace("\\", "/"))
            notes.append(note)
            cost += c
        a.outputs, a.cost = outputs, cost
        a.status = "done: " + "; ".join(dict.fromkeys(notes))

    def _process_portrait(self, a: Asset, book_dir: Path, folder: str, stem: str, upscaler, remover, painter,
                          force: bool) -> None:
        pcfg = self.cfg["portraits"]
        bcfg = pcfg["backdrop"]
        cut_path = with_ext(book_dir / folder / stem, pcfg["format"])
        cut_rel = _rel(cut_path, book_dir)
        cut_done = (not force and cut_path.is_file() and cut_rel in a.outputs
                    and a.status.startswith(("done", BACKDROP_FAILED)))
        if painter is None:
            if cut_done:
                if a.status.startswith(BACKDROP_FAILED):  # backdrops were switched off since
                    a.outputs, a.status = [cut_rel], "done: cut-out from an earlier run"
                return
        else:
            bd_base = book_dir / folder / f"{stem}{bcfg['suffix']}"
            key = backdrop_key(bcfg, painter.model(bcfg["mode"]), a.scene, a.framing,
                               _rel(with_ext(bd_base, bcfg["format"]), book_dir))
            if (cut_done and a.status.startswith("done") and a.backdrop_key == key
                    and all((book_dir / o).is_file() for o in a.outputs)):
                return

        if cut_done:  # only the backdrop is (re)made: the cut-out from the last run is used as it is
            img = Image.open(cut_path)
            img.load()
            notes, cost = ["cut-out from an earlier run"], a.cost
        else:
            img = Image.open(book_dir / a.original)
            img.load()
            if pcfg["order"] == "upscale_then_remove":
                img, c1, n1 = upscale_step(img, upscaler, pcfg["upscale"])
                img, c2, n2 = background_step(img, remover, a.has_alpha, pcfg["background"])
            else:
                img, c1, n1 = background_step(img, remover, a.has_alpha, pcfg["background"])
                img, c2, n2 = upscale_step(img, upscaler, pcfg["upscale"])
            save_image(img, book_dir / folder / stem, pcfg["format"], int(pcfg["quality"]))
            notes, cost = [n1, n2], c1 + c2
        # recorded before the backdrop, so a backdrop that fails does not cost the cut-out again
        a.outputs, a.cost, a.backdrop_key = [cut_rel], cost, ""
        a.status = "done: " + "; ".join(notes)
        if painter is None:
            return
        hint = " ".join(str(bcfg.get("hint") or "").split())
        scene = a.scene or fallback_scene(a, hint, resolve_style(bcfg)).scene  # the scene writer failed
        try:
            out, c3, n3 = make_backdrop(img, painter, scene, a.framing, bcfg)
        except Exception as exc:
            a.status = f"{BACKDROP_FAILED}: {exc}"
            log.error("%s: backdrop failed: %s", a.id, exc)
            return
        if out is not None:
            saved = save_image(out, bd_base, bcfg["format"], int(bcfg["quality"]))
            a.outputs.append(_rel(saved, book_dir))
        a.cost, a.backdrop_key = cost + c3, key
        a.status = "done: " + "; ".join([*notes, n3])


def _rel(path: Path, book_dir: Path) -> str:
    return str(path.relative_to(book_dir)).replace("\\", "/")
