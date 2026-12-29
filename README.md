# tomeloot

Turn TTRPG PDFs into named, upscaled maps and transparent NPC portraits, optionally with a matching scene painted behind each portrait.

`tomeloot` pulls the artwork out of an adventure or sourcebook PDF and sorts maps from character portraits. It names every file from the book's own text (captions, headings, stat blocks, bold names), then upscales the maps and upscales and cuts out the portraits. If you turn on backdrops, each portrait also gets a copy in front of a background that fits where the book places the character, in Foundry VTT's 2:3 portrait format.

```
my-adventure/
├── maps/
│   ├── The_Sunken_Temple.webp
│   └── Harbour_District.webp
├── npcs/
│   ├── Captain_Vela_Thorne.png      ← upscaled, transparent background
│   ├── Captain_Vela_Thorne_backdrop.webp  ← optional: the same art in front of her harbour, 2:3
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
| Portrait backdrop (painted scene behind the cut-out, off by default) | `runware`, `deftrouter`, `none` |

For example: vision on OpenRouter, maps upscaled locally on your GPU, portraits upscaled on Runware and cut out locally.

> Use it on PDFs you own, and keep the results for your own games. The art belongs to its creators.

## Install

Requires Python 3.10+.

```bash
# cloud providers only (small install)
pip install "git+https://github.com/Q-efx/tomeloot"

# with local upscaling and background removal
pip install "tomeloot[local] @ git+https://github.com/Q-efx/tomeloot"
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
   - Backdrops (if turned on): the cut-out is placed on a 2:3 canvas and an image model paints the scene around it. See [Backdrops](#backdrops).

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

### Backdrops

With backdrops on, every portrait also gets `<name>_backdrop.webp`: the same character in front of a painted background that fits where the book places it (1365 × 2048, Foundry VTT's 2:3 portrait format). The transparent PNG stays as it is.

```toml
[portraits.backdrop]
provider = "runware"      # off ("none") by default
mode = "edit"             # or "compose", see below
aspect = "2:3"
style = "sf2e"            # art style of the backgrounds, see below
hint = ""                 # optional notes for the scene writer, e.g. "set on Absalom Station"
```

or `--portrait-backdrop runware` on the command line.

**Art style.** `style` picks a preset for the game system, so the backgrounds look like that game's books and fit its world:

| `style` | System | World the scene writer picks from | Look of the painted background |
| --- | --- | --- | --- |
| `sf2e` (default) | Starfinder 2e | Science fantasy: space station cities, starships, neon alien markets, alien worlds | Polished digital painting, saturated teal/magenta/amber, holograms and neon, strong rim light |
| `pf2e` | Pathfinder 2e | Heroic high fantasy: cosmopolitan cities, temples, ruins, wilds, gothic towns | Detailed hand-painted look, warm earthy palette with vivid magic, dramatic light with soft bounce light |
| `dnd5e` | D&D 5e | Classic high fantasy: castles, taverns, dungeons, the Underdark, enchanted forests | Realistic painterly fantasy, rich colour, cinematic light, atmospheric haze |
| `none` | any | Guessed from the book | The scene writer describes the picture's own style |

Pick one per run with `--backdrop-style pf2e`. The scene writer is told the game's world and leaves the art style to the preset, and the preset's art description is added to the image model's prompt. The presets describe the look in plain words (palette, light, brushwork). They don't name publishers or artists, because image models follow concrete descriptions better and this avoids copying a living artist. Changing the style paints the backdrops again. Scenes already in `manifest.csv` are kept, so to have them written again for a different game's world, clear the `scene` column and run `process`. To define your own style or replace a built-in one:

```toml
[portraits.backdrop.styles.noir]
label = "Pulp noir"
genre = "1920s occult investigation: rain-slick city streets, speakeasies, libraries, lonely docks."
art = "Art style: moody ink-and-wash illustration, muted sepia and teal, hard shadows, film grain."
```

1. **Scene.** At scan time the vision model reads the text around each portrait and looks at the picture. It writes the `scene` (one paragraph describing only the background: place, light, palette and the art style of the picture) and the `framing` (`bust`, `full` or `floating`). Both are columns in `manifest.csv`, so you can review and rewrite them before anything is painted. An empty `scene` is written again on the next run; one you typed is kept.
2. **Layout.** The cut-out is placed on the canvas: busts sit on the bottom edge, figures stand a little above it, flying creatures float in the middle.
3. **Painting.**
   - `edit` (default): an image-editing model gets the character on a grey canvas and replaces the grey with the scene, so light, shadows and perspective fit. If the model left the character in place (the default model did in all 12 test runs), the original pixels are laid back over it. The character stays exactly as drawn, and only its outer edge comes from the model.
   - `compose`: a text-to-image model paints the empty scene and the cut-out is laid on top, with a soft shadow under standing figures. About 10× cheaper with the default Runware models, but the light on the character does not react to the scene.

Defaults on Runware: Nano Banana 2 Lite (`google:nano-banana@2-lite`, $0.034 per portrait) for `edit`, FLUX.2 [klein] 9B (`runware:400@2`, $0.003) for `compose`. Other models and the test results are in [docs/suggested_models_providers.md](docs/suggested_models_providers.md#portrait-backdrops).

```toml
[runware.backdrop]
edit_model = "google:nano-banana@2-lite"   # or bytedance:seedream@5.0-flash ($0.019), google:4@3 (Nano Banana 2, $0.069)
compose_model = "runware:400@2"
# width = 848                              # generation size; 0 = picked for the model and aspect ratio
# height = 1264
```

For Nano Banana 3, set `DEFTROUTER_API_KEY` and select `--portrait-backdrop deftrouter`. The default `edit` mode sends the scene prompt and the character on a grey canvas to Deftrouter. To keep the cut-out local during painting, use `compose`. Only the scene prompt and generation settings go to the painter. Vision and cut-out providers are configured separately.

```toml
[portraits.backdrop]
provider = "deftrouter"
mode = "compose"

[deftrouter.backdrop]
resolution = "2K"         # 1K, 2K, 4K or 8K. max_side still controls the final file.
```

Both modes request one paid image per changed backdrop. The manifest estimates $0.019 at 2K using the [rate card](https://api.deftrouter.com/v1/pricing) as of 2026-12-29. If a request is interrupted, check History and Usage before starting a new one.

When you change a scene or framing in `manifest.csv` and run `process` again, only that backdrop is painted again. The cut-out is reused. To get a new take with the same scene, delete the backdrop file and run `process`. Portraits without transparency (background removal off, or a wrong pick) and empty cut-outs get no backdrop and cost nothing. `--local` turns backdrops off, because there is no local painter yet.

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

**Runware.** Uses the `upscale` and `removeBackground` tasks, and `imageInference` for backdrops. Defaults are Real-ESRGAN (`runware:504@1`) and Bria RMBG 2.0 (`bria:2@1`, $0.018 per image). For cut-outs at $0.0006, set `[runware.background] model = "runware:112@5"` (BiRefNet General); it cuts nearly as well but with harder edges on smoke and glow. Images are sent inline, so nothing needs to be hosted. Set `api_style = "legacy"` for the older `imageUpscale` / `imageBackgroundRemoval` task names. Costs reported by Runware are recorded in the manifest.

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
- **Backdrops: review the scenes first.** `tomeloot scan` writes them (cheap). Fix wrong settings in `manifest.csv`, then `tomeloot process` paints them. Set `style` to your game system (`sf2e`, `pf2e`, `dnd5e`). The `hint` setting steers every scene, for example `"the whole adventure takes place in Absalom"` or `"keep backgrounds dark and simple"`.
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

The tests build a small sample adventure PDF (`tests/make_sample_pdf.py`) and run the whole pipeline against a local fake of the Runware, MuAPI, Deftrouter, OpenRouter and MixRoute APIs (`tests/fake_server.py`), so no keys or network are needed.

### Code layout for API calls

All HTTP goes through [`src/tomeloot/api/`](src/tomeloot/api/):

| Module | What it does |
|---|---|
| `http.py` | `ApiClient` base class (base URL, API key, timeout, session), retries that never resend a paid job, `ApiError` with the HTTP status |
| `chat.py` | `ChatClient` for any OpenAI-compatible Chat Completions API (OpenRouter, MixRoute, local servers) |
| `runware.py`, `muapi.py` | One client per image API: tasks and polling for Runware (upscale, cut-out, backdrop), upload/submit/poll for MuAPI |
| `deftrouter.py` | Synchronous backdrop generation and image decoding |
| `services.py` | `SERVICES`: which provider name uses which client, for which steps |

`vision/` and `imaging/` decide what to ask; they get a ready client from `api.connect(provider, options)`.

To add a provider: reuse a client (any OpenAI-compatible API is a `ChatClient`) or subclass `ApiClient`, add a `Service` to `SERVICES`, add its table to `DEFAULTS` in `config.py` (at least `api_key_env` and `base_url`), add an adapter in `imaging/remote.py` if it runs an image step, and add a stand-in to `tests/fake_server.py`. The command-line choices, `tomeloot check` and the `.env` written by `tomeloot init` pick it up from the registry. `tests/test_api.py` fails if one of these pieces is missing.

## License

MIT
