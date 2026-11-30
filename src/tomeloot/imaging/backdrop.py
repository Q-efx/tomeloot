"""Backdrops: put a cut-out portrait in front of a painted background that fits its scene.

The cut-out is placed on a canvas in the portrait aspect ratio (2:3 by default, Foundry VTT's
portrait format), an image model paints the background, and the original cut-out is laid on top
again so the character stays exactly as drawn. Two ways to get the background:

- ``edit``: an image-editing model gets the character on a plain grey canvas and is asked to replace
  the grey with the scene. Lighting, shadows and perspective fit, and a bust cut off at the chest
  is continued to the frame. When the model left the character where it was (most do), the
  original pixels are pasted back over it; otherwise the model's picture is kept as it is.
- ``compose``: a text-to-image model paints the empty scene, the cut-out is laid on top. Cheapest,
  and the character is never touched, but the light on it does not react to the scene.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

from tomeloot.errors import ConfigError
from tomeloot.models import FRAMINGS
from tomeloot.styles import resolve_style

GREY = (128, 128, 128)

# What the image prompt adds for each framing, so the ground and the subject line up.
FRAMING_HINTS = {
    "full": "Eye-level view with the floor or ground visible in the lower part of the picture.",
    "bust": "The lower part of the picture is calm and slightly darker.",
    "floating": "Open space around the centre of the picture.",
}


def parse_aspect(text: str) -> tuple[int, int]:
    """``"2:3"`` -> (2, 3)."""
    try:
        w, h = (int(x) for x in str(text).replace("x", ":").split(":"))
    except ValueError:
        raise ConfigError(f"portraits.backdrop.aspect must look like 2:3, got {text!r}") from None
    if w <= 0 or h <= 0:
        raise ConfigError(f"portraits.backdrop.aspect must be positive, got {text!r}")
    return w, h


def fit_aspect(aspect: tuple[int, int], long_side: int, multiple: int = 1) -> tuple[int, int]:
    """The largest size with this aspect ratio whose longer side is ``long_side`` (rounded to ``multiple``)."""
    aw, ah = aspect
    if aw >= ah:
        w, h = long_side, long_side * ah / aw
    else:
        w, h = long_side * aw / ah, long_side
    snap = (lambda v: max(multiple, round(v / multiple) * multiple)) if multiple > 1 else round
    return int(snap(w)), int(snap(h))


def opaque_fraction(img: Image.Image) -> float:
    """Share of pixels that are mostly opaque (1.0 for an image without transparency)."""
    if img.mode != "RGBA":
        return 1.0
    hist = img.getchannel("A").histogram()
    return sum(hist[128:]) / (img.width * img.height)


def guess_framing(cut: Image.Image) -> str:
    """Without a vision model: "bust" when the subject ends in a solid, wide edge (a figure cut off at
    the chest, like a vignette), else "full". Feet, legs, robes with gaps and tails are not solid there.

    Checked on the portraits of a Starfinder adventure: every bust had a row at 90 % of its height that
    was solid across at least 70 % of its width (and at 95 %, across 50 %); no other figure did.
    """
    if cut.mode != "RGBA":
        return "full"
    mask = cut.getchannel("A").point(lambda v: 255 if v > 128 else 0)
    box = mask.getbbox()
    if not box:
        return "full"
    sub = mask.crop(box)
    for frac, min_span in ((0.90, 0.70), (0.95, 0.50)):
        row = sub.crop((0, min(sub.height - 1, int(sub.height * frac)), sub.width,
                        min(sub.height, int(sub.height * frac) + 1)))
        xs = row.getbbox()
        if not xs:
            return "full"
        span = xs[2] - xs[0]
        solid = row.crop((xs[0], 0, xs[2], 1)).histogram()[255] / span
        if span / sub.width < min_span or solid < 0.95:
            return "full"
    return "bust"


@dataclass
class Placement:
    """Where the cut-out goes on the canvas: crop box in the cut-out, then size and position on the canvas."""

    crop: tuple[int, int, int, int]
    size: tuple[int, int]
    pos: tuple[int, int]


def place(cut: Image.Image, canvas: tuple[int, int], framing: str) -> Placement:
    """Scale and position the subject: busts sit on the bottom edge, figures stand a little above it,
    flying things float in the middle. The subject keeps a margin to the sides and the top."""
    alpha = cut.getchannel("A")
    box = alpha.point(lambda v: 255 if v > 8 else 0).getbbox() or (0, 0, cut.width, cut.height)
    sw, sh = box[2] - box[0], box[3] - box[1]
    W, H = canvas
    if framing == "bust":
        s = min(W * 0.92 / sw, H * 0.80 / sh)
    elif framing == "floating":
        s = min(W * 0.86 / sw, H * 0.78 / sh)
    else:
        s = min(W * 0.88 / sw, H * 0.84 / sh)
    w, h = max(1, round(sw * s)), max(1, round(sh * s))
    x = (W - w) // 2
    if framing == "bust":
        y = H - h
    elif framing == "floating":
        y = (H - h) // 2
    else:
        y = H - h - round(H * 0.05)
    return Placement(box, (w, h), (x, y))


def layer(cut: Image.Image, canvas: tuple[int, int], framing: str) -> Image.Image:
    """The cut-out scaled and positioned (see ``place``) on a transparent canvas of the given size."""
    p = place(cut, canvas, framing)
    out = Image.new("RGBA", canvas, (0, 0, 0, 0))
    out.paste(cut.crop(p.crop).resize(p.size, Image.Resampling.LANCZOS), p.pos)
    return out


def on_grey(layer_img: Image.Image) -> Image.Image:
    out = Image.new("RGB", layer_img.size, GREY)
    out.paste(layer_img, mask=layer_img.getchannel("A"))
    return out


def ground_shadow(layer_img: Image.Image, strength: float = 0.45) -> Image.Image:
    """A soft contact shadow under a standing figure, so it does not float above the painted floor."""
    W, H = layer_img.size
    box = layer_img.getchannel("A").point(lambda v: 255 if v > 128 else 0).getbbox()
    shadow = Image.new("L", (W, H), 0)
    if not box:
        return shadow
    x0, _, x1, y1 = box
    rw, rh = (x1 - x0) * 0.42, max(4.0, H * 0.012)
    cx = (x0 + x1) / 2
    ImageDraw.Draw(shadow).ellipse((cx - rw, y1 - rh, cx + rw, y1 + rh), fill=round(255 * strength))
    return shadow.filter(ImageFilter.GaussianBlur(max(2.0, H * 0.01)))


def compose(background: Image.Image, layer_img: Image.Image, shadow: bool = False) -> Image.Image:
    """Background resized to the canvas, an optional ground shadow, the cut-out on top."""
    out = background.convert("RGB").resize(layer_img.size, Image.Resampling.LANCZOS)
    if shadow:
        out.paste((0, 0, 0), mask=ground_shadow(layer_img))
    out.paste(layer_img, mask=layer_img.getchannel("A"))
    return out


def _detail(img: Image.Image) -> Image.Image:
    """Fine detail only (high-pass, 128 = flat): unchanged by relighting, changed by moving or redrawing."""
    g = img.convert("L")
    return ImageChops.subtract(g, g.filter(ImageFilter.GaussianBlur(4)), 1.0, 128)


def detail_drift(edited: Image.Image, layer_img: Image.Image) -> float:
    """How much the fine detail inside the subject differs between the edited picture and the canvas sent.

    Compared with the detail of the original itself: about 0.6-0.8 when the model left the character
    in place (just relit or softened it), 1.4 and more when it moved, rescaled or redrew it. The
    edge of the subject is left out, where the new background bleeds in.
    """
    edited = edited.convert("RGB").resize(layer_img.size, Image.Resampling.LANCZOS)
    inner = layer_img.getchannel("A").point(lambda v: 255 if v > 250 else 0).filter(ImageFilter.MinFilter(5))
    if not inner.getbbox():
        return float("inf")
    ref = _detail(on_grey(layer_img))
    diff = ImageStat.Stat(ImageChops.difference(_detail(edited), ref), mask=inner).mean[0]
    base = ImageStat.Stat(ImageChops.difference(ref, Image.new("L", ref.size, 128)), mask=inner).mean[0]
    return diff / base if base > 0.5 else float("inf")  # a flat subject has no detail to compare


def paste_back(edited: Image.Image, layer_img: Image.Image) -> Image.Image:
    """The edited picture at the canvas size, with the original subject laid over it.

    The subject's mask is pulled in by a few pixels and softened, so the outermost edge comes from
    the model (clean, lit by the new scene) and everything inside from the original.
    """
    out = edited.convert("RGB").resize(layer_img.size, Image.Resampling.LANCZOS)
    k = max(3, round(layer_img.height / 400) | 1)  # odd, about 5 px on a 2048 px canvas
    mask = layer_img.getchannel("A").filter(ImageFilter.MinFilter(k)).filter(ImageFilter.GaussianBlur(k / 2))
    out.paste(layer_img.convert("RGB"), mask=mask)
    return out


def backdrop_prompt(mode: str, scene: str, framing: str, art: str = "") -> str:
    """The image model's prompt; ``art`` is the art style preset's description (see ``tomeloot.styles``)."""
    hint = FRAMING_HINTS.get(framing, "")
    art = f" {art}" if art else ""
    if mode == "compose":
        return f"{scene} {hint}{art} Background scenery only: no people, no creatures, no text."
    if framing == "bust":  # book busts often end in a rounded vignette; the model can paint the rest of the body
        hint = ("The character is cut off at the bottom: continue the body and clothes naturally down to the "
                "bottom edge of the picture.")
    return (f"Replace the plain grey background with this setting: {scene} {hint}{art} "
            "Keep the character exactly as it is: same pose, position, size, face, outfit, colours and art style. "
            "Do not add any other people or creatures, and no text, frames or borders.")


def backdrop_key(step_cfg: dict, model: str, scene: str, framing: str, target: str = "") -> str:
    """Everything a saved backdrop depends on (``target`` is its file). When it changes, only the
    backdrop is made again."""
    parts = [step_cfg["mode"], model, str(step_cfg["aspect"]), str(step_cfg["max_side"]),
             str(bool(step_cfg.get("keep_character", True))), str(step_cfg.get("max_drift")),
             str(bool(step_cfg.get("shadow", True))), framing, scene, target]
    art = resolve_style(step_cfg).art
    if art:  # only then, so backdrops made before styles existed (or with style "none") keep their key
        parts.append(art)
    return hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()[:16]


def make_backdrop(cut: Image.Image, painter, scene: str, framing: str,
                  step_cfg: dict) -> tuple[Image.Image | None, float, str]:
    """The portrait in front of a painted background, in the configured aspect ratio.

    Returns (image or None when there is nothing to put in front of a background, cost, note).
    """
    if cut.mode in ("LA", "PA", "La") or (cut.mode in ("P", "L", "RGB") and "transparency" in cut.info):
        cut = cut.convert("RGBA")  # a PNG read back from disk can be stored as palette or grey + alpha
    frac = opaque_fraction(cut)
    if cut.mode != "RGBA" or frac >= 0.98:
        return None, 0.0, "no backdrop: the portrait has no transparent background"
    if frac < 0.005:
        return None, 0.0, "no backdrop: the cut-out is empty (wrong pick?)"
    if framing not in FRAMINGS:
        framing = guess_framing(cut)
    mode = step_cfg["mode"]
    aspect = parse_aspect(step_cfg["aspect"])
    final_size = fit_aspect(aspect, int(step_cfg["max_side"]))
    final_layer = layer(cut, final_size, framing)
    gen_size = painter.size(mode, aspect)
    # the model gets the same layout at its own size; its picture is scaled back to final_size later,
    # so a slightly different aspect ratio (848 x 1264 for 2:3) still lines up with final_layer
    gen_layer = final_layer.resize(gen_size, Image.Resampling.LANCZOS)
    prompt = backdrop_prompt(mode, scene, framing, resolve_style(step_cfg).art)
    model = painter.model(mode)
    if mode == "compose":
        background, cost = painter.paint(mode, prompt, gen_size)
        shadow = bool(step_cfg.get("shadow", True)) and framing == "full"
        return compose(background, final_layer, shadow), cost, f"backdrop {model} ({framing}, composed)"
    edited, cost = painter.paint(mode, prompt, gen_size, on_grey(gen_layer))
    if step_cfg.get("keep_character", True):
        drift = detail_drift(edited, gen_layer)
        if drift <= float(step_cfg.get("max_drift", 1.0)):
            return paste_back(edited, final_layer), cost, f"backdrop {model} ({framing}, original character kept)"
        note = f"backdrop {model} ({framing}, the model redrew the character: drift {drift:.2f})"
    else:
        note = f"backdrop {model} ({framing})"
    return edited.convert("RGB").resize(final_size, Image.Resampling.LANCZOS), cost, note
