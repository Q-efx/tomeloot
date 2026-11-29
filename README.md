# tomeloot

Turn TTRPG PDFs into named, upscaled maps and transparent NPC portraits.

`tomeloot` pulls the artwork out of an adventure or sourcebook PDF and sorts maps from character portraits. It names every file from the book's own text (captions, headings, stat blocks, bold names), then upscales the maps and upscales and cuts out the portraits.

```
my-adventure/
├── maps/
│   ├── The_Sunken_Temple.webp
│   └── Harbour_District.webp
├── npcs/
│   ├── Captain_Vela_Thorne.png      ← upscaled, transparent background
│   └── Brother_Aldous.png
├── _originals/                      ← every extracted image, untouched
├── manifest.csv                     ← review and fix names here
└── manifest.json
```

**Every step can use a different provider**, so you can mix local and cloud however you like:

| Step | Providers |
|---|---|
| Vision (sort and name images) | `openrouter`, `mixroute`, `local` (Ollama, LM Studio, any OpenAI-compatible server), `heuristic` (no AI) |
| Map upscaling | `runware`, `muapi`, `local`, `none` |
| Portrait upscaling | `runware`, `muapi`, `local`, `none` |
| Portrait background removal | `runware`, `muapi`, `local`, `none` |

For example: vision on OpenRouter, maps upscaled locally on your GPU, portraits upscaled on Runware and cut out locally.

> Use it on PDFs you own, and keep the results for your own games. The art belongs to its creators.

## Install

Requires Python 3.10+.

```bash
# cloud providers only (small install)
pip install "git+https://github.com/YOUR-USER/tomeloot"

# with local upscaling and background removal
pip install "tomeloot[local] @ git+https://github.com/YOUR-USER/tomeloot"
```

For local processing on an NVIDIA GPU, install the CUDA build of PyTorch first ([pytorch.org](https://pytorch.org/get-started/locally/)), then use `rembg[gpu]` instead of the CPU build. Without a GPU, everything still works, just more slowly.

## Quick start

```bash
tomeloot init                 # writes tomeloot.toml and .env in the current folder
# put your API keys in .env (only for the providers you use)
tomeloot check                # shows which provider runs each step and whether it's ready
tomeloot run my-adventure.pdf
```

Everything local, no API keys:

```bash
ollama pull qwen3-vl:8b
tomeloot run my-adventure.pdf --local
```

Free and offline, no AI at all. The heuristic uses captions and stat blocks only, so expect to fix more names by hand:

```bash
tomeloot run my-adventure.pdf --vision heuristic --local
```

## Recommended workflow: scan, review, process

Naming is the step most likely to need a human eye, so you can split the run in two:

```bash
tomeloot scan my-adventure.pdf          # extract + classify + name; no image processing, no image costs
# open tomeloot-output/my-adventure/manifest.csv in Excel / LibreOffice / a text editor:
#   fix names, change the type, set keep=yes/no
tomeloot process tomeloot-output/my-adventure
```

- Rows with `keep = yes` and type `map` (or `npc`) are processed.
- `confidence` and `reason` show how sure the vision model was. Sort by confidence to check the shaky ones first.
- Running `process` again skips images that are already done. Use `--force` to redo them.
- Running `scan` again keeps your manual edits. Vision results are cached, so a re-scan costs nothing.
- The CSV can be saved with commas or semicolons.

## How it works

1. **Extract.** Every embedded image is pulled out at its stored resolution (not a screenshot of the page). Images with a transparency mask in the PDF keep it. Small images, duplicates, and images repeated on many pages (borders, parchment backgrounds, logos) are skipped.
2. **Read the book.** The whole PDF's text is indexed once: bookmarks, headings, captions ("Map 3: …"), stat-block names (the line above "Armor Class", "Hit Points", "STR DEX CON" …) and bold names in running text.
3. **Classify and name.** Each image goes to the vision model with a small preview of its page (the image outlined in red), the nearby text, any text printed on the image, and the lists of characters and places from the whole book. The model returns a type (`map`, `npc`, `creature`, `item`, `scene`, `decoration`, `other`), a name, a confidence and a short reason.
4. **Process.**
   - Maps: upscale, then save (WebP by default; big maps stay small).
   - Portraits: upscale, then remove the background, then save as a PNG with transparency. Portraits that are already transparent in the PDF skip the cut-out.

## Configuration

`tomeloot init` writes a commented [`tomeloot.toml`](src/tomeloot/tomeloot.example.toml). Anything left out uses the built-in defaults (see [`config.py`](src/tomeloot/config.py)).

Choose a provider per step:

```toml
[vision]
provider = "openrouter"

[maps.upscale]
provider = "local"
factor = 4
skip_above = 6000      # don't upscale maps that are already this big (longest side, px)
max_side = 12000

[portraits.upscale]
provider = "runware"
factor = 4

[portraits.background]
provider = "local"
```

Provider settings live in their own tables. A step can override them just for itself:

```toml
[runware.upscale]
model = "runware:504@1"            # Real-ESRGAN

[portraits.upscale.runware]        # only for portraits
model = "some-other-runware-model"

[muapi.upscale]
endpoint = "seedvr2-image-upscale"
params = { resolution = "4k" }

[maps.upscale]
provider = "muapi"
factor = 0                         # 0 = keep the size the provider returns
```

Command-line flags override the file:

```bash
tomeloot run book.pdf --vision local --map-upscale runware --portrait-background muapi
tomeloot run book.pdf --set maps.upscale.factor=2 --set 'naming.template="{page:03d}_{name}"'
```

### API keys

Set them as environment variables or in a `.env` file next to `tomeloot.toml`:

```
OPENROUTER_API_KEY=...
MIXROUTE_API_KEY=...
RUNWARE_API_KEY=...
MUAPI_API_KEY=...
```

### Providers

**OpenRouter (vision).** Any model that accepts images. The default is `google/gemini-3.1-flash-lite`, which is cheap. Structured JSON output is used when the model supports it; otherwise it falls back automatically.

**MixRoute (vision).** [MixRoute](https://mixroute.ai) is an OpenAI-compatible gateway to 250+ models, billed at each provider's own price. Use model names exactly as the MixRoute model list spells them (`gemini-3.5-flash-lite` by default, `claude-haiku-5-5`, `gpt-6-luna` ...) and pick one that accepts images. Same JSON-output fallback as OpenRouter. MixRoute has no upscaling or background-removal endpoints, so it is for the vision step only.

```toml
[vision]
provider = "mixroute"

[mixroute]
model = "gemini-3.5-flash-lite"
```

**Local vision.** Any OpenAI-compatible server: [Ollama](https://ollama.com) (`http://localhost:11434/v1`, default model `qwen3-vl:8b`), LM Studio (`http://localhost:1234/v1`), llama.cpp server, vLLM.

**Runware.** Uses the `upscale` and `removeBackground` tasks. Defaults are Real-ESRGAN (`runware:504@1`) and Bria RMBG 2.0 (`bria:2@1`, $0.018 per image). For cut-outs at $0.0006, set `[runware.background] model = "runware:112@5"` (BiRefNet General); it cuts nearly as well but with harder edges on smoke and glow. Images are sent inline, so nothing needs to be hosted. Set `api_style = "legacy"` for the older `imageUpscale` / `imageBackgroundRemoval` task names. Costs reported by Runware are recorded in the manifest.

**MuAPI.** Uploads the image, submits it to an endpoint and polls for the result. Defaults are `ai-image-upscale` and `ai-background-remover`; `seedvr2-image-upscale` and `topaz-image-upscale` also work. Extra request fields go in `params`.

**Local upscaling.** Uses [spandrel](https://github.com/chaiNNer-org/spandrel), so any ESRGAN-family model works: Real-ESRGAN, 4x-UltraSharp, models from [OpenModelDB](https://openmodeldb.info) … Built-in names (downloaded on first use) are `RealESRGAN_x4plus`, `RealESRGAN_x4plus_anime_6B` (good for illustrations) and `RealESRGAN_x2plus`. Or give a path or URL to a `.pth` / `.safetensors` file. Large images are processed in tiles; lower `tile` if you run out of VRAM.

**Local background removal.** Uses [rembg](https://github.com/danielgatis/rembg). `auto` picks `birefnet-general` with a CUDA GPU and `isnet-general-use` on CPU. BiRefNet needs over 6 GB of RAM on CPU. Other good choices: `birefnet-portrait`, `isnet-anime` (illustrations), `bria-rmbg` (RMBG 2.0; its weights are licensed for non-commercial use only).

### Naming

```toml
[naming]
template = "{name}"                      # fields: {name} {type} {page} {index} {book}
unknown = "{type}_p{page:03d}_{index:02d}"
space = "_"                              # " " keeps spaces in file names
```

Numbering like "Map 3:" or "Area 12." is stripped. Names are made safe for Windows, macOS and Linux, and duplicates get `_2`, `_3` ….

## Tips

- **Maps: avoid generative upscalers** (SeedVR2, diffusion-based "creative" upscalers) unless you've checked the results. They can invent texture, bend grid lines and garble labels. Real-ESRGAN-type models keep maps faithful.
- **Map labels.** Many PDFs print room numbers and names as text on top of the map art. `maps.source = "embedded"` gives you the clean art (good for players). `render` keeps the labels. `both` saves both (`Name.webp` and `Name_labeled.webp`).
- **Maps split into tiles.** Some PDFs build a map from several image strips. Use `maps.source = "render"` so the area is captured as one picture.
- **Cheaper portraits.** `portraits.order = "remove_then_upscale"` runs the cut-out on the small original. That's faster and cheaper, and the transparency mask is upscaled with the image.
- **Creatures too.** Add `"creature"` to `pipeline.portrait_types` to cut out monster art as well (saved to `creatures/`).
- **Check for official map packs.** Many publishers sell or include full-resolution maps, which beat any upscale.

## Known limitations

- Scanned PDFs (each page is one big picture) give one image per page; the vision step will mostly call them `scene` or `other`.
- Inline images (rare, usually tiny icons) and pure vector maps are not extracted. Vector maps work with `maps.source = "render"` if you mark them as maps in the CSV.
- Stat-block detection is tuned for D&D-style blocks and common markers from other systems. Add your system's keywords to `context.statblock_markers`.

## Development

```bash
pip install -e ".[dev]"
pytest
```

The tests build a small sample adventure PDF (`tests/make_sample_pdf.py`) and run the whole pipeline against a local fake of the Runware, MuAPI, OpenRouter and MixRoute APIs (`tests/fake_server.py`), so no keys or network are needed.

### Code layout for API calls

All HTTP goes through [`src/tomeloot/api/`](src/tomeloot/api/):

| Module | What it does |
|---|---|
| `http.py` | `ApiClient` base class (base URL, API key, timeout, session), retries that never resend a paid job, `ApiError` with the HTTP status |
| `chat.py` | `ChatClient` for any OpenAI-compatible Chat Completions API (OpenRouter, MixRoute, local servers) |
| `runware.py`, `muapi.py` | One client per image API: tasks and polling for Runware, upload/submit/poll for MuAPI |
| `services.py` | `SERVICES`: which provider name uses which client, for which steps |

`vision/` and `imaging/` decide what to ask; they get a ready client from `api.connect(provider, options)`.

To add a provider: reuse a client (any OpenAI-compatible API is a `ChatClient`) or subclass `ApiClient`, add a `Service` to `SERVICES`, add its table to `DEFAULTS` in `config.py` (at least `api_key_env` and `base_url`), add an adapter in `imaging/remote.py` if it runs an image step, and add a stand-in to `tests/fake_server.py`. The command-line choices, `tomeloot check` and the `.env` written by `tomeloot init` pick it up from the registry. `tests/test_api.py` fails if one of these pieces is missing.

## License

MIT
