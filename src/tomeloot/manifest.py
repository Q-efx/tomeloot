"""manifest.json (everything) + manifest.csv (the part you review and edit)."""

from __future__ import annotations

import csv
import json
import shutil
import time
from pathlib import Path

from tomeloot.models import Asset

CSV_COLUMNS = ["id", "keep", "type", "name", "confidence", "page", "size", "transparent", "original", "outputs",
               "status", "cost", "caption", "heading", "reason", "framing", "scene"]
EDITABLE = ("keep", "type", "name", "framing", "scene")
TRUE = {"yes", "y", "true", "1", "x", "keep"}


def write_manifest(book_dir: Path, meta: dict, assets: list[Asset], backup: bool = False) -> None:
    book_dir.mkdir(parents=True, exist_ok=True)
    csv_path = book_dir / "manifest.csv"
    if backup and csv_path.is_file():
        shutil.copy2(csv_path, book_dir / f"manifest.backup-{time.strftime('%Y%m%d-%H%M%S')}.csv")
    data = {"version": 1, **meta, "assets": [a.to_dict() for a in assets]}
    tmp = book_dir / "manifest.json.tmp"
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(book_dir / "manifest.json")
    # utf-8-sig so Excel shows accented names correctly
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        w.writeheader()
        for a in assets:
            w.writerow({
                "id": a.id, "keep": "yes" if a.keep else "no", "type": a.type, "name": a.name,
                "confidence": f"{a.confidence:.2f}", "page": a.page, "size": f"{a.width}x{a.height}",
                "transparent": "yes" if a.has_alpha else "no", "original": a.original,
                "outputs": " ; ".join(a.outputs), "status": a.status, "cost": f"{a.cost:.4f}" if a.cost else "",
                "caption": a.caption, "heading": a.heading, "reason": a.reason,
                "framing": a.framing, "scene": a.scene,
            })


def _sniff_delimiter(sample: str) -> str:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        return ","


def read_manifest(path: Path) -> tuple[Path, dict, list[Asset]]:
    """Accepts the book folder, manifest.json or manifest.csv. Edits in the CSV win over the JSON."""
    path = Path(path)
    book_dir = path if path.is_dir() else path.parent
    jpath = book_dir / "manifest.json"
    if not jpath.is_file():
        raise FileNotFoundError(f"no manifest.json in {book_dir} (run 'tomeloot scan' first)")
    data = json.loads(jpath.read_text(encoding="utf-8"))
    assets = [Asset.from_dict(a) for a in data.pop("assets", [])]
    cpath = book_dir / "manifest.csv"
    if cpath.is_file():
        raw = cpath.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:  # Excel's plain "CSV" export uses the Windows code page
            text = raw.decode("cp1252", errors="replace")
        rows = csv.DictReader(text.splitlines(), delimiter=_sniff_delimiter(text[:2000]))
        edits = {r.get("id", "").strip(): r for r in rows if r.get("id")}
        for a in assets:
            row = edits.get(a.id)
            if not row:
                continue
            a.keep = str(row.get("keep", "")).strip().lower() in TRUE
            if row.get("type", "").strip():
                a.type = row["type"].strip().lower()
            if row.get("name") is not None:
                a.name = row["name"].strip()
            # absent in a CSV written before backdrops existed: keep what the JSON has
            if row.get("framing") is not None:
                a.framing = row["framing"].strip().lower()
            if row.get("scene") is not None:
                a.scene = " ".join(row["scene"].split())
    return book_dir, data, assets
