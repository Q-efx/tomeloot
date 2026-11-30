#!/usr/bin/env bash
# Run tomeloot on one PDF with the best-quality settings from docs/suggested_models_providers.md
# (quality over price).
#
#   ./run-best.sh my-adventure.pdf               # output: tomeloot-output/<pdf name>/
#   ./run-best.sh my-adventure.pdf --pages 1-20  # any further tomeloot run flags are passed on
#
#   Vision      OpenRouter  anthropic/claude-haiku-5.5  all maps + NPCs found, fewest false picks
#   Upscale     Runware     runware:504@1 Real-ESRGAN   x4, faithful (no invented detail), maps + portraits
#   Background  Runware     bria:2@1 Bria RMBG 2.0      softest edges on smoke, hair and glow
#   Portraits   NPCs and creatures get the upscale + cut-out treatment
#   Backdrop    Runware     google:nano-banana@2-lite   each portrait also as <name>_backdrop.webp, 2:3, in front
#                                                       of its scene from the book (about $0.034 per portrait)
#
# Needs OPENROUTER_API_KEY and RUNWARE_API_KEY in .env (next to this script) or the environment.
set -euo pipefail

if [[ $# -lt 1 || "$1" == -* ]]; then
    echo "usage: $0 <file.pdf> [extra tomeloot run flags]" >&2
    exit 2
fi

pdf="$(realpath -- "$1")"
shift
[[ -f "$pdf" ]] || { echo "error: no such file: $pdf" >&2; exit 1; }

# Run from the project folder so .env, .venv and tomeloot-output/ are found there.
cd -- "$(dirname -- "$(realpath -- "${BASH_SOURCE[0]}")")"

settings=(
    --vision openrouter
    --set 'openrouter.model="anthropic/claude-haiku-5.5"'
    --set 'openrouter.extra_body={}'
    --map-upscale runware
    --portrait-upscale runware
    --portrait-background runware
    --set 'runware.upscale.model="runware:504@1"'
    --set 'runware.background.model="bria:2@1"'
    --set 'pipeline.portrait_types=["npc","creature"]'
    --portrait-backdrop runware
)

.venv/bin/tomeloot check "${settings[@]}"
.venv/bin/tomeloot run "$pdf" "${settings[@]}" "$@"
