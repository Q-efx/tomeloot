# Known low-impact issues

Found in a code review on 2026-11-29. The high- and medium-impact findings from that review are
fixed (see `tests/test_regressions.py`); the ones below are still open. None of them loses data
silently in the default configuration.

## 1. A single caption on a page is attached to every image on it

- **Where:** `src/tomeloot/pdf/context.py`, `DocumentIndex.caption_for` (`or len(caps) == 1`)
- **What happens:** if a page has exactly one caption line ("Map 3: The Sunken Temple"), every
  image on that page gets it as its caption, however far away it is.
- **Effect:** with `vision.provider = "heuristic"`, a portrait on the same page as a map caption is
  classified as a map. With a vision model it is only a misleading hint in the prompt.
- **Possible fix:** drop the `len(caps) == 1` shortcut and always apply the distance limit
  (`page height / 3`), or require the caption to overlap the image horizontally.

## 2. `clean_name` strips prefixes inconsistently

- **Where:** `src/tomeloot/naming.py`, `_MAP_PREFIX`
- **What happens:** the roman-numeral class `[\dIVXLC]+` is matched case-insensitively and the
  space after the keyword is optional, so:
  - `"Area C: Crypt"` becomes `"Crypt"`, but `"Area A: Crypt"` stays as it is (A is not a roman
    numeral letter);
  - a name that merely starts with a keyword followed by the letters i, v, x, l, c is cut:
    `"Mapix - the Bold"` becomes `"the Bold"`, `"Partli. Something"` becomes `"Something"`.
- **Effect:** occasional wrong file names; visible and fixable in `manifest.csv`.
- **Possible fix:** require whitespace after the keyword, and match either digits, an upper-case
  roman numeral, or a single letter (`\s+(\d+[a-z]?|[IVXLC]+|[A-Z])\s*[:.\-–—]`), without `re.I`
  on the numeral part.

## 3. Example config and built-in defaults disagree

- **Where:** `src/tomeloot/tomeloot.example.toml` vs. `DEFAULTS` in `src/tomeloot/config.py`
- **What happens:** the example sets `portraits.upscale.provider = "runware"`, the built-in default
  is `"local"`. Running `tomeloot init` therefore changes behaviour (and needs a Runware key)
  compared with running without a config file.
- **Possible fix:** pick one and use it in both places.

## 4. Unknown image formats are saved as PNG with the wrong extension

- **Where:** `src/tomeloot/utils.py`, `save_image`; no check in `config.validate`
- **What happens:** `maps.format` / `portraits.format` accept any string. Something like `"tiff"`
  falls through to the PNG branch and produces a PNG file named `*.tiff`.
- **Possible fix:** validate both settings against `webp | png | jpg | jpeg` in `validate()`.

## 5. Reported API cost is cumulative

- **Where:** `src/tomeloot/pipeline.py`, end of `Pipeline.process` (`total_cost`)
- **What happens:** the "API cost about $…" line sums the stored cost of every asset in the
  manifest, including images finished (and skipped) in earlier runs.
- **Effect:** the figure is the total spent on the book so far, not the cost of this run.
- **Possible fix:** sum only the assets processed in this run, or word the message as a total.

## 6. Renaming or re-typing an asset leaves the old output file behind

- **Where:** `src/tomeloot/pipeline.py`, `_process_map` / `_process_portrait`
- **What happens:** after a name or type is changed in `manifest.csv`, `process` writes the new
  file but does not delete the one listed in the asset's previous `outputs`.
- **Related:** file names are handed out in manifest order, so un-keeping one of two assets with
  the same name shifts `Name_2` to `Name`; that asset is processed again (and billed again with a
  remote provider) and `Name_2.*` stays on disk.
- **Possible fix:** delete the previous outputs when they differ from the new ones; keep an
  asset's already assigned stem stable across runs.

## 7. Placeholder project URLs

- **Where:** `src/tomeloot/vision/providers.py` (`HTTP-Referer: https://github.com/tomeloot/tomeloot`),
  `pyproject.toml` (`YOUR-USER` in the URLs, `Your Name` as author)
- **What happens:** OpenRouter requests are attributed to a GitHub address that may not belong to
  this project, and the package metadata still has template values.
- **Possible fix:** fill in the real repository URL and author in both places before publishing.
