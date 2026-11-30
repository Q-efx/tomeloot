# Suggested models and providers

The cheapest remote setup that still gives good results, with setup steps and commands.

All numbers come from a test run on 2026-11-29 against `drift_crashers_2.pdf` (a 68-page Starfinder
adventure, 89 extracted images: 5 maps, 14 NPC portraits, about 12 creatures, the rest borders,
frames and ads). Vision costs are what the provider billed (OpenRouter) or tokens times list price
(MixRoute). Image costs are what Runware billed. Prices change, so treat them as a snapshot and
check the price links at the end before relying on them.

## Recommended setup

| Step | Provider | Model | Cost measured on the test book |
|---|---|---|---|
| Vision (sort and name) | OpenRouter | `qwen/qwen3.7-flash`, reasoning off | **$0.012 per book** (about $0.00013 per image) |
| Map upscale | Runware | `runware:504@1` (Real-ESRGAN), ×4 | $0.0006 – $0.0026 per map |
| Portrait upscale | Runware | `runware:504@1` (Real-ESRGAN), ×4 | $0.0006 – $0.0013 per portrait |
| Portrait background removal | Runware | `bria:2@1` (Bria RMBG 2.0), **the default** | $0.018 per image |
| … cheapest alternative | Runware | `runware:112@5` (BiRefNet General) | $0.0006 per image |
| Portrait backdrop (optional, off by default) | Runware | `google:nano-banana@2-lite`, mode `edit` | $0.034 per portrait |
| … cheapest alternative | Runware | `runware:400@2` (FLUX.2 [klein] 9B), mode `compose` | $0.003 per portrait |

**The whole test book costs about $0.05 with BiRefNet**: $0.012 for vision, plus $0.038 on
Runware for 37 images (6 maps, 18 NPCs, 13 creatures; 7 of them needed a cut-out). The end-to-end
test below used `gemini-2.5-flash-lite` for vision and came to $0.065. With the RMBG 2.0 default,
the 7 cut-outs cost $0.126 instead of $0.004, so the book comes to about $0.17. RMBG 2.0 gives
cleaner soft edges (smoke, glow, fur); BiRefNet leaves a light fringe there (see
[Background removal](#background-removal)). In this book every NPC portrait is already transparent
in the PDF, so with the default `portrait_types = ["npc"]` no cut-out runs at all.

If you prefer a vision model that needs no extra settings and answers faster, use
**`google/gemini-2.5-flash-lite`**. It costs $0.027 per book, about 1 s per image, and was just as
accurate (see [Vision models](#vision-models)). It runs on OpenRouter and on MixRoute at the same
price.

Don't keep the current built-in default `google/gemini-3.1-flash-lite`. It costs **4× as much** as
`gemini-2.5-flash-lite` ($0.107 per book) and was not more accurate on this book. It sends about
4,600 input tokens per image against about 2,800, because it spends more tokens on each image.

## Setup

```bash
# 1. Virtual environment and install (cloud providers only, small install)
uv venv --python 3.12 .venv                      # or: python3 -m venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
#    without uv: .venv/bin/pip install -e ".[dev]"

# 2. API keys: only OpenRouter and Runware are needed for the recommended setup
cp .env.example .env
#    OPENROUTER_API_KEY=...   from your OpenRouter account settings
#    RUNWARE_API_KEY=...      from the Runware dashboard
#    MIXROUTE_API_KEY=...     optional, alternative for vision
#    MUAPI_API_KEY=...        optional, needs a credit balance > 0 (see Known issues)

# 3. Config: write tomeloot.toml (git-ignored), then put the settings below in it
.venv/bin/tomeloot init
```

`tomeloot.toml` for the cheapest setup. These keys override the ones `tomeloot init` writes:

```toml
[vision]
provider = "openrouter"

[openrouter]
model = "qwen/qwen3.7-flash"
extra_body = { reasoning = { enabled = false } }   # required, see "Reasoning models" below

[maps.upscale]
provider = "runware"          # runware:504@1 Real-ESRGAN by default

[portraits.upscale]
provider = "runware"

[portraits.background]
provider = "runware"          # bria:2@1 (Bria RMBG 2.0, $0.018) by default

# Optional: 30x cheaper cut-outs with slightly harder edges
# [runware.background]
# model = "runware:112@5"     # BiRefNet General, $0.0006
```

Gemini instead of Qwen:

```toml
[openrouter]
model = "google/gemini-2.5-flash-lite"
extra_body = {}

# or the same model through MixRoute:
# [vision]
# provider = "mixroute"
# [mixroute]
# model = "gemini-2.5-flash-lite"
# structured_output = false   # MixRoute rejects response_format for this model (HTTP 400)
```

Check that every step is ready:

```bash
.venv/bin/tomeloot check
# ok vision               openrouter  qwen/qwen3.7-flash
# ok map upscale          runware     runware:504@1
# ok portrait upscale     runware     runware:504@1
# ok portrait background  runware     bria:2@1
```

## Commands

With the `tomeloot.toml` above:

```bash
# All in one go
.venv/bin/tomeloot run drift_crashers_2.pdf

# Or in two steps, with a review in between (recommended)
.venv/bin/tomeloot scan drift_crashers_2.pdf      # vision only, about $0.01
#   check tomeloot-output/drift_crashers_2/manifest.csv: fix names, set keep=no on wrong picks
.venv/bin/tomeloot process tomeloot-output/drift_crashers_2
```

The same without a config file, using only flags (tested exactly as written):

```bash
.venv/bin/tomeloot run drift_crashers_2.pdf \
  --vision openrouter \
  --set 'openrouter.model="qwen/qwen3.7-flash"' \
  --set 'openrouter.extra_body={reasoning={enabled=false}}' \
  --map-upscale runware --portrait-upscale runware --portrait-background runware
```

Useful variations:

```bash
# Gemini 2.5 Flash-Lite instead of Qwen
--set 'openrouter.model="google/gemini-2.5-flash-lite"' --set 'openrouter.extra_body={}'

# Gemini 2.5 Flash-Lite through MixRoute
--vision mixroute --set 'mixroute.model="gemini-2.5-flash-lite"' --set 'mixroute.structured_output=false'

# Cheapest cut-outs (BiRefNet General instead of the RMBG 2.0 default)
--set 'runware.background.model="runware:112@5"'

# Also cut out creatures (saved to creatures/)
--set 'pipeline.portrait_types=["npc","creature"]'

# Cheaper portraits: run the cut-out on the small original, before upscaling
--set 'portraits.order="remove_then_upscale"'

# Much smaller portrait files (WebP keeps transparency)
--set 'portraits.format="webp"'
```

## Vision models

Each model ran the real `tomeloot scan` on all 89 images, with the page preview on and 6 calls at
a time.

How to read the table:

- **Maps** and **NPCs** count how many of the true maps (5) and NPC portraits (14) were found.
  The ground truth was labelled by hand.
- **Wrong** counts other images given that type, such as the cover, a blue panel, a planet or an
  ad. Three images that could go either way were not counted against any model.
- **Failed** counts images whose reply could not be parsed. Those images end up as `other` and
  have to be fixed by hand.

| Provider | Model | Cost per book | Maps (wrong) | NPCs (wrong) | Failed | s per call | Notes |
|---|---|---|---|---|---|---|---|
| OpenRouter | `qwen/qwen3.7-flash` + reasoning off | **$0.012** | 5/5 (1) | 14/14 (0) | 0 | 4.1 | Cheapest. 13/14 NPCs in a second run. Slower |
| OpenRouter | `google/gemma-4-26b-a4b-it` | $0.020 | 5/5 (0) | 12/14 (0) | 0 | 1.1 | Cheap and fast, misses a few NPCs |
| OpenRouter | `openai/gpt-5-nano` + reasoning minimal | $0.023 | 4/5 (0) | 12/14 (6) | 0 | 1.4 | Too many false picks |
| OpenRouter | `qwen/qwen3.5-flash-02-23` + reasoning off | $0.024 | 5/5 (1) | 13/14 (1) | 0 | 4.4 | |
| OpenRouter | `google/gemini-2.5-flash-lite` | **$0.027** | 5/5 (1) | 14/14 (1) | 0 | **1.0** | Best value with no tuning |
| MixRoute | `gemini-2.5-flash-lite` | $0.027 | 5/5 (0) | 14/14 (2) | 0 | 1.8 | Set `structured_output = false` |
| OpenRouter | `mistralai/mistral-small-3.2-24b-instruct` | $0.034 | 4/5 (2) | 13/14 (5) | 0 | 2.7 | |
| MixRoute | `gpt-4.1-nano` | $0.048 | 5/5 (28) | 10/14 (2) | 0 | 2.6 | Calls borders and ads "map" |
| OpenRouter | `meta-llama/llama-4-scout` | $0.054 | 4/5 (1) | 14/14 (2) | 0 | 2.2 | |
| OpenRouter | `qwen/qwen3-vl-30b-a3b-instruct` | $0.055 | 5/5 (0) | 14/14 (1) | 0 | 2.2 | Best Qwen VL; as accurate as Haiku |
| OpenRouter | `openai/gpt-6-luna` | $0.057 | 5/5 (1) | 13/14 (2) | 0 | 3.1 | |
| OpenRouter | `anthropic/claude-haiku-5.5` | $0.059 | 5/5 (0) | 14/14 (1) | 0 | 1.8 | Fewest false picks |
| MixRoute | `claude-haiku-5-5` | $0.061 | 5/5 (0) | 13/14 (0) | 0 | 2.7 | |
| OpenRouter | `openai/gpt-5-nano` (default reasoning) | $0.061 | 5/5 (0) | 14/14 (3) | 5 | 10.0 | Reasoning uses the token budget |
| OpenRouter | `qwen/qwen3.7-flash` (default reasoning) | $0.031 | 4/5 (0) | 6/14 (0) | 61 | 16.1 | Unusable without reasoning off |
| OpenRouter | `qwen/qwen3.5-flash-02-23` (default reasoning) | $0.062 | 3/5 (0) | 8/14 (0) | 57 | 18.6 | Unusable without reasoning off |
| OpenRouter | `qwen/qwen3-vl-235b-a22b-instruct` | $0.080 | 5/5 (0) | 12/14 (0) | 0 | 2.7 | |
| OpenRouter | `qwen/qwen3-vl-8b-instruct` | $0.089 | 5/5 (1) | 14/14 (3) | 0 | 2.5 | Costs more than the 30B on OpenRouter |
| OpenRouter | `google/gemini-3.1-flash-lite` (current default) | $0.107 | 5/5 (0) | 13/14 (1) | 0 | 1.6 | 4× the cost of 2.5 Flash-Lite |
| MixRoute | `gemini-3.5-flash-lite` (current MixRoute default) | $0.135 | 5/5 (1) | 11/14 (3) | 0 | 1.6 | Most expensive Gemini, less accurate |
| MixRoute | `qwen3.6-flash` | $0.234 | 3/5 (1) | 11/14 (1) | 0 | 18.7 | Reasons by default, expensive |

Names were nearly the same across the good models. For example:

- p030_01: "B. Somnium Spire" or "Somnium Spire"
- p018_01: "Sister Baraga" or "Baraga"
- p055_01: "Jayven Encantu"
- p051_02: "Gambler"

The models disagree on a few lesser-known characters (Triffy or Adzu, Munol or Safano), which is
what the `manifest.csv` review is for.

Per image, the prompt is about 2,400 tokens of text (book context and lists of names) plus 400 to
3,900 tokens for the two images, depending on the model. Output is under 100 tokens. Input tokens
make up nearly the whole bill, so a model with a cheap input price that uses few tokens per image
wins.

### Qwen VL models

The dedicated Qwen3-VL models are instruct models with no reasoning, so they need no
`extra_body`. `qwen3-vl-30b-a3b-instruct` was the most accurate of the three. It found every map
and every NPC, and its only wrong pick was a scene with two characters. At $0.055 per book it
costs 2× `gemini-2.5-flash-lite` and about 5× `qwen3.7-flash` with reasoning off, which were just as
accurate here. The newer general Qwen models (`qwen3.5`/`qwen3.7` flash) also accept images,
so a separate VL model isn't needed for this job.

`qwen3-vl:8b` is also tomeloot's local default (Ollama). It runs for free on a GPU with 8 GB or
more:

```bash
ollama pull qwen3-vl:8b
.venv/bin/tomeloot scan drift_crashers_2.pdf --vision local
```

The local model was not part of this test. Through OpenRouter, the 8B found every NPC but made 3
false picks.

### Reasoning models

Hybrid reasoning models (`qwen3.5-flash`, `qwen3.7-flash`, `gpt-5-nano`, `qwen3.6-flash`) think
before they answer by default. They used 1,100 to 1,800 output tokens per image, often ran out of
the 2,000-token `max_tokens` budget and returned an empty reply. The log then shows
`could not read JSON from reply`. Turn reasoning off through `extra_body`:

```toml
[openrouter]
extra_body = { reasoning = { enabled = false } }     # Qwen hybrid models
# extra_body = { reasoning = { effort = "minimal" } } # OpenAI gpt-5 family
```

## Image upscaling

| Provider | Model / endpoint | Price | Notes |
|---|---|---|---|
| **Runware** | `runware:504@1` Real-ESRGAN | **measured $0.0006 – $0.0026** per image (×4) | Billed by GPU time, so it varies: $0.0006 or $0.0013 for inputs under 1 MP, $0.0019–0.0026 for 1.6–2 MP inputs. 5–40 s each. Faithful: grid lines stay straight, nothing invented. **Recommended for maps and portraits.** |
| Runware | `runware:503@1` SwinIR | measured $0.0019 (901×545 ×4) | 3× Real-ESRGAN, no visible gain on the test map |
| Runware | `prunaai:p-image@upscale` | listed $0.005 (1–4 MP out) to $0.02 (9–16 MP out) | Not tested |
| Runware | `runware:500@1` Clarity, `runware:501@1` CCSR, `runware:502@1` SD latent | listed about $0.01 – $0.03 | Diffusion-based, can invent detail. Avoid for maps |
| Runware | `bria:52@1` Bria Increase Resolution | listed $0.018 | Not tested |
| Runware | `topazlabs:wonder@4` Topaz Wonder | listed $0.043 (up to 8 MP out) | Not tested |
| MuAPI | `ai-image-upscale` | **measured $0.02** flat | Always ×4, 12–16 s. More texture and fine hair detail than Real-ESRGAN, 33× the price |
| MuAPI | `seedvr2-image-upscale` | measured $0.02 | Generative. `params = { resolution = "4k" }` with `factor = 0` turned 326×563 into 3117×5383 in 28 s. Not for maps |
| MuAPI | `topaz-image-upscale` | listed $0.075 | `factor_param = "upscale_factor"`. **Failed twice** on MuAPI's side (`ConnectException: Operation timed out`) |
| local | `RealESRGAN_x4plus` via spandrel | free | Needs `pip install -e ".[local-upscale]"` and a CUDA build of PyTorch. Not tested here |

MuAPI's catalogue names the upscaler `ai-image-upscaler`, but the API path is `ai-image-upscale`,
which is the tomeloot default. `POST /api/v1/ai-image-upscaler` returns 404.

## Background removal

| Provider | Model / endpoint | Price | Notes |
|---|---|---|---|
| **Runware** | `bria:2@1` Bria RMBG 2.0 (**default**) | **measured $0.018** | About 6 s, also on a 4617×6000 input. Softest, most natural edges on smoke and glow, with no fringe. Same as BiRefNet on hair and clean outlines |
| **Runware** | `runware:112@5` BiRefNet General | **measured $0.0006** | 3–5 s. **Cheapest.** Clean on portraits, but a light fringe of the old background on soft, smoky edges |
| Runware | `runware:112@10` BiRefNet Portrait | measured $0.0006 | Same result as General on the test images |
| Runware | `runware:109@1` RemBG 1.4 | measured $0.0006 | Slower (3–9 s), similar result |
| Runware | `ideogram:remove-background@0` | listed $0.01 | Not tested |
| MuAPI | `ai-background-remover` | measured $0.01 | 5.5 s. Similar to BiRefNet, slight white fringe on soft edges |
| local | rembg `birefnet-general` (auto on CUDA) or `bria-rmbg` (RMBG 2.0) | free | Needs `pip install -e ".[local-background]"`. The RMBG 2.0 weights are licensed for non-commercial use only. Not tested here |

In this book every NPC portrait is already stored with transparency, so tomeloot skips the cut-out
for them (`skip_if_transparent`). Background removal only ran on creatures and full-page art
stored without transparency.

## Anime, comic and line art

None of the remote providers has a model made for anime or comic art. On Runware and MuAPI,
"anime" only appears in image generators, which don't help here. The specialised models exist
only as local models, and tomeloot can run them on your own GPU:

| Step | Model | How |
|---|---|---|
| Upscale | `RealESRGAN_x4plus_anime_6B`: Real-ESRGAN trained on anime, small and fast | Built in: `--map-upscale local --portrait-upscale local --set 'local.upscale.model="RealESRGAN_x4plus_anime_6B"'` |
| Upscale | 4x-AnimeSharp, Real-ESRGAN AnimeVideo v3, and other anime/cartoon models from [OpenModelDB](https://openmodeldb.info) | `--set 'local.upscale.model="https://…/model.pth"'` (any URL or path to a model spandrel can load) |
| Background | `isnet-anime` (rembg), trained on anime characters | `--portrait-background local --set 'local.background.model="isnet-anime"'` |

Use these for cel-shaded art, flat colours and hard ink lines: manga, comics and anime-style
portraits. There the general models can smear lines or add photo-like texture. The diffusion
upscalers (SeedVR2, Clarity, CCSR) are the worst for this, because they invent texture in flat
colour areas.

For painted digital art like this test book, the general models are the better choice. The anime
upscalers flatten painted texture. Real-ESRGAN, RMBG 2.0 and BiRefNet all gave clean results on
this book.

Local setup (needs a CUDA build of PyTorch, see the README):

```bash
uv pip install --python .venv/bin/python -e ".[local]"
.venv/bin/tomeloot check --local
```

The anime models were not tested in this run.

## Portrait backdrops

Tested on 2026-11-29 with 8 characters from the same Starfinder book: 3 busts, 3 standing figures, a four-legged
creature and a floating one. Each model got the same 2:3 canvas and the same scene text. Prices are what Runware billed, and
times are per image. All tested models are on Runware, so they need only the key tomeloot already uses. The comparison
sheets are in `tomeloot-output/backdrop-test/comparison/` (not in the repository; they contain the book's art).

### Approaches

| Approach | How | Character | Fit with the scene |
|---|---|---|---|
| **Edit** (`mode = "edit"`) | The character on a grey canvas goes to an image-editing model: "replace the grey with …" | Redrawn by the model; tomeloot lays the original back over it when it stayed in place | Best: light, shadows and perspective match, and cut-off busts can be continued |
| **Compose** (`mode = "compose"`) | A text-to-image model paints the empty scene; the cut-out is laid on top | Untouched | Good backgrounds, but the light on the character does not react to them |
| Background replacement | A model keeps the subject's pixels and generates the rest (Bria) | Untouched | Weak for painted art, see below |
| Inpainting | Inverse cut-out mask, the model fills the background (FLUX Fill) | Untouched | Artefacts, see below |

Whether the edit model left the character in place is measured by comparing fine detail inside the
character with the original. This "drift" is about 0.6–0.9 when the model only relit or softened it, and
1.4–2.2 when it moved, rescaled or redrew it. At 1.0 or below (`max_drift`), the original is laid back over it.

### Models tested

| Mode | Model | Price | Time | Result |
|---|---|---|---|---|
| edit | **`google:nano-banana@2-lite`** Nano Banana 2 Lite (**default**) | **$0.034** | 6–7 s | Character left in place on **12 of 12** runs, 7 characters (drift 0.60–0.89 where logged). Painterly scenes that match book art. Busts are continued down a little |
| edit | `bytedance:seedream@5.0-flash` Seedream 5.0 Flash | $0.019 | 15–18 s | In place on 4 of 4 (drift 0.50–0.66). Cheapest edit model that works. More saturated, sparkly backgrounds |
| edit | `google:4@3` Nano Banana 2 | $0.069 | 9–10 s | Best-looking scenes, in place on 7 of 7. But **2 of 9 calls failed** with `providerNotFound` (a Google 404 on Runware's side) |
| edit | `google:nano-banana@2.1` Nano Banana 2.1 | $0.035 | 11–13 s | In place on 3 of 4; zoomed out once (drift 1.78) |
| edit | `alibaba:qwen-image@2.1-turbo` Qwen-Image 2.1 Turbo | $0.014 | 13–18 s | Nice scenes, but redrew the character on 3 of 5 runs (drift 1.4–1.6): slightly different faces |
| edit | `bytedance:seedream@5.5` Seedream 5.5 | $0.028 | 24 s | Moved and shrank the character (drift 2.15) |
| edit | `runware:400@2` FLUX.2 [klein] 9B | $0.004 | 5 s | Changed the character's colours (drift 1.4) |
| compose | **`runware:400@2`** FLUX.2 [klein] 9B (**default for compose**) | **$0.0027** | 3–4 s | Good painterly scenes for the price. The character can look pasted on |
| compose | `bytedance:seedream@5.5` Seedream 5.5 | $0.020 | 18–37 s | Detailed, but busy behind the character |
| compose | `bfl:5@1` FLUX.2 [pro] | $0.045 | 12 s | Busy, no better than klein here |
| replace | `bria:11@1` Bria Replace Background | $0.04 | 13–16 s | Keeps the subject's pixels, but stock-photo backgrounds (a big moon, neon, a stage floor). In `high_control` mode it painted extra shapes next to a bust. **Not for painted art** |
| inpaint | `bfl:1@2` FLUX.1 Fill [pro] | $0.05 | 11 s | Good corridor, but painted a fake signature and an inset picture into it |
| inpaint | `runware:102@1` FLUX.1 Fill [dev] | $0.007 | 24 s | Washed out, grey |

The end-to-end test (`tomeloot run` on pages 8, 12, 25, 55 and 58 with the `run-best.sh` settings and
`--portrait-backdrop runware`) made 5 backdrops for $0.17 in total, upscaling included. That was about a minute.

Settings for the alternatives:

```toml
[runware.backdrop]
edit_model = "bytedance:seedream@5.0-flash"   # cheapest edit model that keeps the character
# edit_model = "google:4@3"                   # Nano Banana 2: best looking, but some calls fail

# or: background only, about 10x cheaper
# [portraits.backdrop]
# mode = "compose"
```

### Scene writer

The scene and framing come from the vision model (`vision.provider`). With `anthropic/claude-haiku-5.5` the framing was right for all
8 test characters (3 busts, 4 on the ground, 1 floating), and the settings came from the book: "bridge of
a derelict freighter" for Tolarus, a lounge for Munol from the dating-app section, Cynosure's Shadow for Jayven Encantu.
It cost **$0.0003 per portrait** on OpenRouter (`gemini-2.5-flash-lite` $0.00014, `qwen3.7-flash` with reasoning off
$0.00004). The heuristic (`--vision heuristic`) writes a generic scene, and the framing is then guessed from the
cut-out's shape.

Hybrid reasoning models need reasoning off here too. With a 600-token budget, Haiku 5.5 spent everything on
reasoning and returned nothing; with tomeloot's default `max_tokens = 2000` it worked.

### Style: Pathfinder, Starfinder, D&D

None of these models has a "Paizo" or "D&D" style, and naming one in the prompt does not help. What works is
what the scene writer does: it looks at the picture and describes its style ("painterly digital illustration with
soft brushwork", palette, light direction). The edit models also see the art itself, which is why they match it best.
For a book in a different style, steer every scene with `portraits.backdrop.hint`, for example
`"Pathfinder: high fantasy, Golarion"` or `"ink and watercolour, muted colours"`. For anime-style books, Runware also
has anime checkpoints (`Illustrious XL`, `NoobAI XL`) usable in `compose` mode; they were not tested.

### Not wired up (yet)

- **MuAPI** has the same model families as edit endpoints (`seedream-5.5-edit` $0.028, `qwen2-1-image-to-image` $0.03,
  `flux-kontext-pro-i2i` $0.03, `gpt-image-1.5-edit` $0.054) and `seedream-5.5` for text-to-image ($0.02). An adapter
  would pass the uploaded image as `images_list`.
- **OpenRouter** serves image output through chat completions (`google/gemini-3.1-flash-image` is Nano Banana 2,
  `google/gemini-3.1-flash-lite-image`, `openai/gpt-5-image-mini`), with the aspect ratio set in `image_config`.
- **Local**: FLUX.2 [klein] and Z-Image-Turbo are open-weight and small enough for a consumer GPU through ComfyUI or
  diffusers. tomeloot has no local painter yet, so `--local` turns backdrops off.

## Test run results

The command:

```bash
.venv/bin/tomeloot run drift_crashers_2.pdf --vision openrouter \
  --set 'openrouter.model="google/gemini-2.5-flash-lite"' \
  --map-upscale runware --portrait-upscale runware --portrait-background runware \
  --set 'pipeline.portrait_types=["npc","creature"]'
```

| | |
|---|---|
| Extracted | 89 images (of 781 image references in the PDF; tiny and repeated ones skipped) |
| Processed | 37: 6 maps, 18 NPCs, 13 creatures; 0 errors |
| Runware cost | $0.0379 (maps $0.0069, portraits and creatures $0.031) |
| Vision cost | about $0.027 |
| Time | 5 min 14 s: vision about 30 s, image steps about 4.5 min (`pipeline.concurrency = 2`) |
| Output | `maps/` 7 MB (WebP, up to 4956×6548), `npcs/` 97 MB and `creatures/` 62 MB (PNG with transparency, up to 13 MB each) |

The same run with `qwen/qwen3.7-flash` (reasoning off) as the vision model was checked with
`tomeloot scan`: 21 images kept, 0 errors, 1 min 50 s.

After the switch to RMBG 2.0, the default was checked end to end on pages 42 and 63 (both stored
without transparency). Both were upscaled and cut out with no errors, for $0.039. p042_01 was
upscaled to 4617×6000 first, so RMBG 2.0 also handles large inputs.

### Known issues found

1. **MuAPI needs a credit balance.** With a zero balance, every call fails at the upload step with
   `HTTP 403 INSUFFICIENT_CREDITS`. Nothing is billed, but no MuAPI step can run. After a top-up,
   `ai-image-upscale`, `seedvr2-image-upscale` and `ai-background-remover` all worked.
   `topaz-image-upscale` failed twice with an error on MuAPI's side
   (`ConnectException: Operation timed out`). Check the MuAPI usage page to see whether failed jobs
   were charged.
2. **A wrong vision pick plus a cut-out gives an empty file.** p022_01, a plain blue panel, was
   called an NPC. Background removal then removed everything and left a fully transparent
   `npcs/Lovely_Ria.png`. Reviewing `manifest.csv` before `process` catches this. A possible code
   fix is to flag cut-outs that come back more than 99% transparent.
3. **`portrait_types = ["npc","creature"]` also picks up ad art.** The product ads on the last
   pages were classified as creatures. Set `keep = no` on those rows in `manifest.csv`.
4. **The planet illustration (p064_02, "Joyview-5") was called a map** in 8 of the 18 vision runs,
   including by `qwen3.7-flash` and `gemini-2.5-flash-lite`.
5. **"Event 14:" prefixes are kept in names** (`Event_14_Sleepless_Streets.webp`). `clean_name`
   only strips map and area numbering.
6. **MixRoute rejects `response_format` for `gemini-2.5-flash-lite`** (both `json_schema` and
   `json_object` return HTTP 400). tomeloot steps down to plain JSON automatically after two
   rejected calls, but `structured_output = false` avoids them. During the test MixRoute also stalled on
   some requests, and the run took 11 minutes against 27 s on OpenRouter.
7. **MixRoute does not report cost** in its responses, so its costs above are tokens times the
   list price. MixRoute says it charges no markup.

## Prices and where they come from

| Provider | Price list | Machine-readable |
|---|---|---|
| OpenRouter | https://openrouter.ai/models | `GET https://openrouter.ai/api/v1/models` (`pricing.prompt` / `pricing.completion` in USD per token). Responses include `usage.cost` |
| MixRoute | https://console.mixroute.ai/models ("zero markup", https://mixroute.ai/pricing) | none; `GET /v1/models` has no prices |
| Runware | https://runware.ai/pricing | `https://runware.ai/docs/models/index.json`, then each model's `schema.json` → `info["x-pricing"]`; the allowed sizes are in the schema's `allOf` rules. tomeloot records the billed cost in the manifest |
| MuAPI | https://muapi.ai/pricing | `GET https://api.muapi.ai/api/v1/models` (`cost` per model), `POST /api/v1/models/<name>/estimate-cost` |
