#!/usr/bin/env python3
"""Measure the reference cards and emit the palette data layer.

Colour values are always measured from references/*.jpg. Human judgement
(tags, preferred mode, notes) lives in references/palette-meta.json and is
merged in at build time - never the other way round.

Usage:
    python scripts/extract_palettes.py            # rebuild everything
    python scripts/extract_palettes.py --check    # contrast gate, exit 1 on fail
    python scripts/extract_palettes.py --report   # print the contrast table

Outputs (references/):
    palettes.json       measured stops + tags + paired light/dark token sets
    palettes.css        CSS custom properties, swappable via data attributes
    palette-board.html  visual board, both modes per palette
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
REF = ROOT / "references"

# Band sampling: inside the colour strip, left of the % / hex labels.
SAMPLE_X = (3, 40)
MIN_RUN = 300          # px; bands are ~745px tall
BAND_TOLERANCE = 14    # max per-channel delta before a new band starts

# Derivation thresholds - single source of truth for --check as well.
MIN_FG_CONTRAST = 7.0      # body text on canvas (AAA)
MIN_MUTED_CONTRAST = 4.5   # secondary text
MIN_ON_CONTRAST = 4.5      # text on primary / accent
LIGHT_CANVAS_LUM = 0.72
DARK_CANVAS_LUM = 0.05
CANVAS_MAX_CHROMA = 0.085  # beyond this a canvas candidate reads "coloured"
PRIMARY_MIN_CONTRAST = 3.0 # primary must stay visible on its own canvas (WCAG 1.4.11)
# Below this OKLCH chroma a colour reads as grey. When both primary and accent
# land there the pair is indistinguishable, so the accent is rebuilt with real
# chroma (same lightness, +50 deg hue) instead of a hue-rotated grey.
ACHROMATIC_ACCENT_CHROMA = 0.04
ACCENT_CHROMA_FLOOR = 0.08
# A grey has no hue worth rotating (its OKLCH hue is sampling noise), so the
# rebuilt accent takes one fixed cool hue instead of a random one.
ACHROMATIC_ACCENT_HUE = 250.0

# Names, tags and preferredMode live in references/palette-meta.json
# (schemaVersion 2). Each entry pins its card by `source` filename, so adding
# images never renumbers the palettes that already exist.
META_SCHEMA_VERSION = 2
#
# Reference cards do not share one layout, so sampling is dispatched per source.
# An unknown prefix is fatal: guessing would silently produce nonsense colours.
SAMPLE_LAYOUTS: dict[str, tuple[str, dict]] = {
    # 5 stacked colour bands with a rotated title
    "yahyavision": ("bands", {}),
    # one continuous vertical gradient, 0%..100% labelled at the left edge
    "aecyydesign": ("gradient", {"top": 0.02, "bottom": 0.945}),
    # photo hero on top, 10-row scale table (50..900) at the bottom
    "heyyashd": ("rows", {"top": 0.74, "bottom": 0.995, "blocks": 10}),
    # gradient background, 9 swatches in a row inside a near-black panel
    "seanaiux": ("strip", {"y": 0.930, "left": 0.05, "right": 0.96,
                           "panel": (11, 11, 11), "blocks": 9}),
}

ROLE_ORDER = [
    "bg", "surface", "surface-2", "fg", "fg-muted", "border",
    "primary", "on-primary", "accent", "on-accent", "ring",
]


# ---------------------------------------------------------------- colour math
def srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def rel_luminance(rgb01: tuple[float, float, float]) -> float:
    r, g, b = (srgb_to_linear(c) for c in rgb01)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    la, lb = rel_luminance(a), rel_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def hex_to_rgb01(h: str) -> tuple[float, float, float]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore


def rgb01_to_hex(rgb: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{round(max(0.0, min(1.0, c)) * 255):02X}" for c in rgb)


def oklab(rgb01: tuple[float, float, float]) -> tuple[float, float, float]:
    r, g, b = (srgb_to_linear(c) for c in rgb01)
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l_, m_, s_ = (abs(v) ** (1 / 3) * (1 if v >= 0 else -1) for v in (l, m, s))
    return (
        0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
        1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
        0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_,
    )


def oklch_chroma(rgb01: tuple[float, float, float]) -> float:
    _, a, b = oklab(rgb01)
    return (a * a + b * b) ** 0.5


def oklch_hue(rgb01: tuple[float, float, float]) -> float:
    _, a, b = oklab(rgb01)
    return (math.degrees(math.atan2(b, a)) + 360) % 360


def _linear_to_srgb(c: float) -> float:
    c = max(0.0, min(1.0, c))
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def oklab_to_hex(lightness: float, a: float, b: float) -> str | None:
    """OKLab -> sRGB. Returns None when the colour falls outside the gamut."""
    l_ = lightness + 0.3963377774 * a + 0.2158037573 * b
    m_ = lightness - 0.1055613458 * a - 0.0638541728 * b
    s_ = lightness - 0.0894841775 * a - 1.2914855480 * b
    l, m, s = l_ ** 3, m_ ** 3, s_ ** 3
    r = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s
    g = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s
    bb = -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s
    if not all(-0.001 <= v <= 1.001 for v in (r, g, bb)):
        return None
    return rgb01_to_hex(tuple(_linear_to_srgb(v) for v in (r, g, bb)))  # type: ignore


def shift_hue(colour: str, degrees: float) -> str:
    """Rotate a colour's OKLCH hue, shrinking chroma until it fits sRGB."""
    lightness, a, b = oklab(hex_to_rgb01(colour))
    chroma = (a * a + b * b) ** 0.5
    hue = math.radians(math.degrees(math.atan2(b, a)) + degrees)
    for scale in (1.0, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3):
        cand = oklab_to_hex(lightness, math.cos(hue) * chroma * scale,
                            math.sin(hue) * chroma * scale)
        if cand:
            return cand
    return colour


def oklch_hex(lightness: float, chroma: float, hue_deg: float) -> str | None:
    """Build a colour from OKLCH, shrinking chroma until it fits sRGB."""
    rad = math.radians(hue_deg)
    for scale in (1.0, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3):
        cand = oklab_to_hex(lightness, math.cos(rad) * chroma * scale,
                            math.sin(rad) * chroma * scale)
        if cand:
            return cand
    return None


def mix(a: str, b: str, t: float) -> str:
    ra, rb = hex_to_rgb01(a), hex_to_rgb01(b)
    return rgb01_to_hex(tuple(ra[i] + (rb[i] - ra[i]) * t for i in range(3)))  # type: ignore


def hue_distance(h1: float, h2: float) -> float:
    d = abs(h1 - h2) % 360
    return min(d, 360 - d)


# ---------------------------------------------------------------- extraction
def band_colors(img: Any) -> list[str]:
    """Walk the left colour strip, return one median colour per band."""
    px = img.load()
    w, h = img.size
    xa, xb = SAMPLE_X
    bands: list[list[int]] = []
    start, ref = None, None
    step = 2
    for y in range(0, h, step):
        c = px[xa + 2, y]
        if ref is None:
            ref, start = c, y
            continue
        if max(abs(c[i] - ref[i]) for i in range(3)) <= BAND_TOLERANCE:
            continue
        if y - start >= MIN_RUN:
            bands.append([start, y])
        ref, start = c, y
    if start is not None and h - start >= MIN_RUN:
        bands.append([start, h])

    out: list[str] = []
    for a, b in bands:
        ys = (a + b) // 2
        block = [px[x, y] for x in range(xa, xb) for y in range(ys - 60, ys + 60, 8)]
        med = tuple(sorted(p[i] for p in block)[len(block) // 2] / 255 for i in range(3))
        out.append(rgb01_to_hex(med))  # type: ignore
    return out


def _median_hex(pixels: list[Any]) -> str:
    med = tuple(sorted(p[i] for p in pixels)[len(pixels) // 2] / 255 for i in range(3))
    return rgb01_to_hex(med)  # type: ignore


def _runs(img: Any, axis: str, lo: float, hi: float, cross: float,
          tol: int = 10, min_run: int = 6) -> list[tuple[int, int]]:
    """Runs of near-uniform colour along `axis`, inside a fractional window.

    `cross` is the fixed coordinate on the other axis, as a fraction, so a
    layout can be described as "the band at 50% width" or "the row at 93%
    height" without hardcoding pixel sizes.
    """
    px = img.load()
    w, h = img.size
    if axis == "x":
        a0, a1, fixed = int(w * lo), int(w * hi), int(h * cross)
        read = lambda t: px[t, fixed]                     # noqa: E731
    else:
        a0, a1, fixed = int(h * lo), int(h * hi), int(w * cross)
        read = lambda t: px[fixed, t]                     # noqa: E731
    bands: list[tuple[int, int]] = []
    start, ref = None, None
    for t in range(a0, a1):
        c = read(t)
        if ref is None:
            ref, start = c, t
            continue
        if max(abs(c[i] - ref[i]) for i in range(3)) <= tol:
            continue
        if t - start >= min_run:
            bands.append((start, t))
        ref, start = c, t
    if start is not None and a1 - start >= min_run:
        bands.append((start, a1))
    return bands


def _panel_runs(img: Any, axis: str, lo: float, hi: float, cross: float,
                panel: tuple[int, int, int], tol: int = 14,
                min_run: int = 6) -> list[tuple[int, int]]:
    """Runs of *non-panel* colour along `axis`.

    A swatch strip inside a coloured panel is separated by gaps that are exactly
    the panel colour, so masking the panel finds the swatches directly. Tracking
    colour changes instead (as `_runs` does) splits a solid swatch in two
    wherever JPEG noise crosses the tolerance, which shifts every later pick.
    """
    px = img.load()
    w, h = img.size
    if axis == "x":
        a0, a1, fixed = int(w * lo), int(w * hi), int(h * cross)
        read = lambda t: px[t, fixed]                     # noqa: E731
    else:
        a0, a1, fixed = int(h * lo), int(h * hi), int(w * cross)
        read = lambda t: px[fixed, t]                     # noqa: E731
    is_panel = lambda c: max(abs(c[i] - panel[i]) for i in range(3)) <= tol  # noqa: E731
    bands: list[tuple[int, int]] = []
    start = None
    for t in range(a0, a1):
        if not is_panel(read(t)):
            if start is None:
                start = t
            continue
        if start is not None and t - start >= min_run:
            bands.append((start, t))
        start = None
    if start is not None and a1 - start >= min_run:
        bands.append((start, a1))
    return bands


def _run_medians(img: Any, axis: str, runs: list[tuple[int, int]],
                 cross: float) -> list[tuple[int, int, int]]:
    """Median RGB per run, computed from a slab across the run's thickness."""
    px = img.load()
    w, h = img.size
    out: list[tuple[int, int, int]] = []
    for a, b in runs:
        if axis == "x":
            y = int(h * cross)
            block = [px[x, yy] for x in range(a + 2, b - 2, 2)
                     for yy in range(y - 3, y + 4, 3)]
        else:
            x = int(w * cross)
            block = [px[xx, y] for y in range(a + 2, b - 2, 2)
                     for xx in range(x - 6, x + 7, 3)]
        if not block:  # unreachable while min_run >= 5; say so if it changes
            raise SystemExit(f"run {a}-{b} is too thin to sample a median from")
        out.append(tuple(sorted(p[i] for p in block)[len(block) // 2]
                         for i in range(3)))  # type: ignore
    return out


def _compact(img: Any, axis: str, runs: list[tuple[int, int]], cross: float,
             min_frac: float = 0.4) -> list[tuple[int, int]]:
    """Merge JPEG-split fragments back into the block they belong to.

    A solid swatch whose interior noise crosses the change tolerance arrives as
    e.g. 41px + 6px. The 6px stub is not a block, but it still counts as a
    candidate and drags `_evenly` off the real grid. Anything much narrower than
    the typical block is folded into the neighbour it most resembles.
    """
    merged = [list(r) for r in runs]
    while len(merged) > 1:
        widths = [b - a for a, b in merged]
        median = sorted(widths)[len(widths) // 2]
        i = min(range(len(merged)), key=lambda k: widths[k])
        if widths[i] >= min_frac * median:
            break
        medians = _run_medians(img, axis, [tuple(r) for r in merged], cross)
        neighbours = [j for j in (i - 1, i + 1) if 0 <= j < len(merged)]
        j = min(neighbours, key=lambda k: max(
            abs(medians[k][c] - medians[i][c]) for c in range(3)))
        lo, hi = (i, j) if i < j else (j, i)
        merged[lo] = [merged[lo][0], merged[hi][1]]
        del merged[hi]
    return [(a, b) for a, b in merged]


def _blocks_or_die(name: str, kind: str, found: int, expected: int) -> None:
    if found != expected:
        raise SystemExit(f"{name}: sampler {kind!r} found {found} blocks, "
                         f"the card layout has {expected}")


def _run_colors(img: Any, axis: str, runs: list[tuple[int, int]],
                cross: float) -> list[str]:
    """Median colour per run.

    Runs that are the panel background are already excluded by `_panel_runs`,
    so there is no second colour-match pass here - one tolerance is enough, and
    a dark swatch close to the panel colour can't be swallowed twice.
    """
    px = img.load()
    w, h = img.size
    out: list[str] = []
    for a, b in runs:
        if axis == "x":
            y = int(h * cross)
            block = [px[x, yy] for x in range(a + 2, b - 2, 2)
                     for yy in range(y - 3, y + 4, 3)]
        else:
            x = int(w * cross)
            block = [px[xx, y] for y in range(a + 2, b - 2, 2)
                     for xx in range(x - 6, x + 7, 3)]
        if not block:
            continue
        out.append(_median_hex(block))
    return out


def _evenly(items: list[str], n: int = 5) -> list[str]:
    """Pick n evenly spaced items; short input is returned untouched so the
    caller's validation reports a real problem instead of padding."""
    if len(items) <= n:
        return items
    idx = [round(i * (len(items) - 1) / (n - 1)) for i in range(n)]
    return [items[i] for i in idx]


def gradient_stops(img: Any, top: float, bottom: float, x: float = 0.5) -> list[str]:
    """Five medians down a continuous ramp (no hard band edges to detect)."""
    px = img.load()
    w, h = img.size
    xa = int(w * x)
    out: list[str] = []
    for i in range(5):
        y = int(h * (top + (bottom - top) * i / 4))
        out.append(_median_hex([px[xx, yy] for xx in range(xa - 25, xa + 26, 5)
                                for yy in range(y - 4, y + 5, 4)]))
    return out


def rows_stops(img: Any, top: float, bottom: float, blocks: int = 10,
               name: str = "") -> list[str]:
    """Scale table: solid rows stacked vertically, e.g. 50..900."""
    runs = _compact(img, "y", _runs(img, "y", top, bottom, 0.5, tol=10, min_run=6), 0.5)
    _blocks_or_die(name, "rows", len(runs), blocks)
    return _evenly(_run_colors(img, "y", runs, 0.5))


def strip_stops(img: Any, y: float, left: float, right: float,
                panel: tuple[int, int, int], blocks: int = 9,
                name: str = "") -> list[str]:
    """Row of swatches inside a coloured panel; panel-coloured runs are gaps."""
    runs = _panel_runs(img, "x", left, right, y, panel)
    _blocks_or_die(name, "strip", len(runs), blocks)
    return _evenly(_run_colors(img, "x", runs, y))


def stops_for(card: Any) -> list[str]:
    """Dispatch to the sampler that matches this card's layout."""
    from PIL import Image  # local: runtime consumers of palettes.json stay stdlib-only

    name = card.name
    for prefix, (kind, kw) in SAMPLE_LAYOUTS.items():
        if not name.startswith(prefix):
            continue
        img = Image.open(card).convert("RGB")
        if kind == "bands":
            stops = band_colors(img)
        elif kind == "gradient":
            stops = gradient_stops(img, **kw)
        elif kind == "rows":
            stops = rows_stops(img, name=name, **kw)
        elif kind == "strip":
            stops = strip_stops(img, name=name, **kw)
        else:  # pragma: no cover - guarded by the table above
            raise SystemExit(f"{name}: unknown sampler {kind!r}")
        if len(stops) != 5 or len(set(stops)) != 5:
            raise SystemExit(f"{name}: sampler {kind!r} produced {stops}, "
                             "expected 5 distinct colours")
        return stops
    raise SystemExit(f"{name}: no sampling layout for this source - "
                     "add its prefix to SAMPLE_LAYOUTS")


def gradient_of(stops: list[str]) -> dict:
    """Reconstruct the card's gradient from the ramp: the footer's FROM / VIA /
    TO text is too small to read reliably. Flagged reconstructed so nobody
    quotes it as the designer's original value."""
    dark_first = rel_luminance(hex_to_rgb01(stops[0])) < rel_luminance(
        hex_to_rgb01(stops[-1]))
    return {
        "from": stops[0],
        "via": stops[len(stops) // 2],
        "to": stops[-1],
        "angle": 180 if dark_first else 0,
        "reconstructed": True,
    }


# ---------------------------------------------------------------- derivation
def calm(colour: str, mode: str) -> str:
    """Desaturate an over-saturated canvas candidate toward white/black."""
    out = colour
    for step in range(0, 18):
        if oklch_chroma(hex_to_rgb01(out)) <= CANVAS_MAX_CHROMA:
            return out
        out = mix(colour, "#FFFFFF" if mode == "light" else "#000000", step / 20)
    return out


def pick_ink(bg: str, stops: list[str], lums: list[float], mode: str,
             skip: int | None) -> tuple[str, str]:
    """Body ink: a measured stop if it clears the gate, else the ramp's own
    extreme deepened toward black/white so the hue survives."""
    pool = [i for i in range(len(stops)) if i != skip]
    best = max(pool, key=lambda i: contrast(hex_to_rgb01(stops[i]), hex_to_rgb01(bg)))
    if contrast(hex_to_rgb01(stops[best]), hex_to_rgb01(bg)) >= MIN_FG_CONTRAST:
        return stops[best], "stop"

    darkest = min(range(len(stops)), key=lambda i: lums[i])
    lightest = max(range(len(stops)), key=lambda i: lums[i])
    hint = stops[darkest] if mode == "light" else stops[lightest]
    pole = "#000000" if mode == "light" else "#FFFFFF"
    for target in (12.0, MIN_FG_CONTRAST):
        for t in (0.35, 0.5, 0.65, 0.8, 0.9):
            cand = mix(hint, pole, t)
            if contrast(hex_to_rgb01(cand), hex_to_rgb01(bg)) >= target:
                return cand, "generated"
    return pole, "generated"


def derive(stops: list[str], mode: str) -> dict:
    """Assign UI roles to the 5 stops for one mode."""
    rgbs = [hex_to_rgb01(s) for s in stops]
    lums = [rel_luminance(c) for c in rgbs]
    light_i = max(range(len(stops)), key=lambda i: lums[i])
    dark_i = min(range(len(stops)), key=lambda i: lums[i])

    # ---- canvas
    if mode == "light":
        bg, bg_i = stops[light_i], light_i
        if lums[light_i] < LIGHT_CANVAS_LUM:
            bg, bg_i = mix(stops[light_i], "#FFFFFF", 0.82), None
    else:
        bg, bg_i = stops[dark_i], dark_i
        if lums[dark_i] > DARK_CANVAS_LUM:
            bg, bg_i = mix(stops[dark_i], "#000000", 0.72), None
    calmed = calm(bg, mode)
    if calmed != bg:
        bg, bg_i = calmed, None

    # ---- ink
    fg, fg_src = pick_ink(bg, stops, lums, mode, bg_i)
    fg_contrast = contrast(hex_to_rgb01(fg), hex_to_rgb01(bg))

    # ---- elevation: every step must move away from the canvas (toward the ink).
    # A measured stop is preferred, but card order is not luminance order, so a
    # stop sitting on the wrong side of the canvas is rejected.
    sign = 1 if mode == "dark" else -1
    bg_lum = rel_luminance(hex_to_rgb01(bg))
    surface = mix(bg, fg, 0.07)
    surface_2 = mix(bg, fg, 0.13)
    surf_src = ["generated", "generated"]
    if bg_i is not None:
        step = -1 if mode == "light" else 1
        for slot, (index, blend) in enumerate(((bg_i + step, 0.07),
                                               (bg_i + 2 * step, 0.13))):
            if not 0 <= index < len(stops):
                continue
            cand = stops[index]
            cand_lum = rel_luminance(hex_to_rgb01(cand))
            if (cand_lum - bg_lum) * sign <= 0.004:
                continue        # wrong side, or indistinguishable from canvas
            if slot == 1 and (cand_lum - rel_luminance(hex_to_rgb01(surface))) * sign <= 0.004:
                continue        # not actually a second step
            if slot == 0:
                surface, surf_src[0] = cand, "stop"
            else:
                surface_2, surf_src[1] = cand, "stop"
        # if only the first stop qualified, derive the second from it
        if surf_src[0] == "stop" and surf_src[1] == "generated":
            surface_2 = mix(surface, fg, 0.09)

    # ---- muted ink: must stay below the body ink, above the floor
    muted, muted_src = "", "generated"
    ceiling = min(12.0, max(MIN_MUTED_CONTRAST, fg_contrast - 1.0))
    for i in sorted((i for i in range(len(stops)) if i != bg_i),
                    key=lambda i: -contrast(rgbs[i], hex_to_rgb01(bg))):
        c = contrast(rgbs[i], hex_to_rgb01(bg))
        if MIN_MUTED_CONTRAST <= c <= ceiling:
            muted, muted_src = stops[i], "stop"
            break
    if not muted:
        # walk from the canvas toward the ink: monotonic, always < fg
        for t in (0.55, 0.65, 0.75, 0.85, 0.95):
            cand = mix(bg, fg, t)
            c = contrast(hex_to_rgb01(cand), hex_to_rgb01(bg))
            if MIN_MUTED_CONTRAST <= c <= fg_contrast:
                muted = cand
                break
    muted = muted or mix(bg, fg, 0.9)

    # ---- primary / accent: chromatic, mid-lightness, visible on the canvas
    chroma = {i: oklch_chroma(c) for i, c in enumerate(rgbs)}
    pool_i = [i for i in range(len(stops)) if i != bg_i]
    mid = [i for i in pool_i if 0.02 <= lums[i] <= 0.45]
    ranked = sorted(mid or pool_i, key=lambda i: -chroma[i])

    def visible(colour: str) -> tuple[str, bool]:
        """Push a brand colour until it reads on the canvas; never silently."""
        if contrast(hex_to_rgb01(colour), hex_to_rgb01(bg)) >= PRIMARY_MIN_CONTRAST:
            return colour, False
        pole = "#000000" if mode == "light" else "#FFFFFF"
        for t in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
            cand = mix(colour, pole, t)
            if contrast(hex_to_rgb01(cand), hex_to_rgb01(bg)) >= PRIMARY_MIN_CONTRAST:
                return cand, True
        return pole, True

    primary, primary_adj = visible(stops[ranked[0]])
    hue_p = oklch_hue(hex_to_rgb01(primary))

    # accent must be a different hue, otherwise it reads as a second primary.
    # No stop qualifies -> rotate the primary's hue instead of duplicating it.
    acc_i = next((i for i in ranked[1:]
                  if hue_distance(oklch_hue(rgbs[i]), hue_p) >= 25), None)
    if acc_i is None:
        accent, accent_adj = visible(shift_hue(primary, 45))
        accent_adj = True
    else:
        accent, accent_adj = visible(stops[acc_i])

    # A neutral card (Graphite, Silver ...) has no chroma to borrow: rotating a
    # near-grey hue leaves it near-grey, so primary and accent end up looking
    # identical. Give the accent real chroma at the primary's lightness instead,
    # then re-check it reads on the canvas.
    if max(oklch_chroma(hex_to_rgb01(accent)),
           oklch_chroma(hex_to_rgb01(primary))) < ACHROMATIC_ACCENT_CHROMA:
        lightness = oklab(hex_to_rgb01(primary))[0]
        cand = oklch_hex(lightness, ACCENT_CHROMA_FLOOR, ACHROMATIC_ACCENT_HUE)
        if cand is None:
            # falling through would leave an accent the same grey as the
            # primary, which is the exact thing this branch exists to prevent
            raise SystemExit(
                f"{mode}: cannot synthesise a chromatic accent at L={lightness:.3f}")
        accent, accent_adj = visible(cand)
        accent_adj = True

    def on_colour(colour: str) -> tuple[str, str]:
        target = hex_to_rgb01(colour)
        best = max(range(len(stops)), key=lambda j: contrast(rgbs[j], target))
        if contrast(rgbs[best], target) >= MIN_ON_CONTRAST:
            return stops[best], "stop"
        return max(("#FFFFFF", "#000000"),
                   key=lambda h: contrast(hex_to_rgb01(h), target)), "generated"

    on_primary, on_primary_src = on_colour(primary)
    on_accent, on_accent_src = on_colour(accent)

    roles = {
        "bg": bg,
        "surface": surface,
        "surface-2": surface_2,
        "fg": fg,
        "fg-muted": muted,
        "border": mix(bg, fg, 0.14),
        "primary": primary,
        "on-primary": on_primary,
        "accent": accent,
        "on-accent": on_accent,
        "ring": primary,
    }
    sources = {
        "bg": "stop" if bg_i is not None else "generated",
        "surface": surf_src[0],
        "surface-2": surf_src[1],
        "fg": fg_src,
        "fg-muted": muted_src,
        "border": "generated",
        "primary": "generated" if primary_adj else "stop",
        "on-primary": on_primary_src,
        "accent": "generated" if accent_adj else "stop",
        "on-accent": on_accent_src,
        "ring": "generated" if primary_adj else "stop",
    }
    return {
        "roles": roles,
        "sources": sources,
        "synthetic": [k for k in ROLE_ORDER if sources[k] == "generated"],
    }


# ---------------------------------------------------------------- assembly
def slug(name: str) -> str:
    s = name.lower().replace("é", "e").replace("ó", "o")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def _rel(path: Any) -> str:
    """Readable path for messages; REF is not always under ROOT (tests point it
    at a temp dir), and an unprintable path makes an error message useless."""
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def load_meta() -> dict:
    path = REF / "palette-meta.json"
    if not path.exists():
        raise SystemExit(f"missing {_rel(path)} - tags live there")
    doc = json.loads(path.read_text(encoding="utf-8"))
    version = doc.get("schemaVersion")
    if version != META_SCHEMA_VERSION:
        raise SystemExit(f"{_rel(path)} is schemaVersion {version!r}, "
                         f"this script speaks {META_SCHEMA_VERSION} - `source` "
                         "binding landed in 2, older files align cards by order")
    return doc["palettes"]


def build() -> list[dict]:
    cards = REF.glob("*.jpg")
    meta = load_meta()

    # Both directions must hold: every card is claimed by exactly one entry,
    # and every entry points at a card that exists. A typo in `source` would
    # otherwise silently shift the whole library.
    by_source: dict[str, Any] = {}
    for pid, entry in meta.items():
        source = entry.get("source")
        if not source:
            raise SystemExit(f"palette-meta.json {pid}: missing `source`")
        if source in by_source:
            raise SystemExit(f"palette-meta.json: {source} claimed by "
                             f"{by_source[source]} and {pid}")
        by_source[source] = pid
    on_disk = {c.name: c for c in cards}
    unclaimed = sorted(set(on_disk) - set(by_source))
    dangling = sorted(set(by_source) - set(on_disk))
    # Dangling first: a mistyped `source` also shows up as an unclaimed card,
    # and the typo is the actionable half of the message.
    if dangling:
        raise SystemExit("palette-meta points at missing cards: " + ", ".join(dangling))
    if unclaimed:
        raise SystemExit("no palette-meta entry for: " + ", ".join(unclaimed))

    palettes = []
    for pid in sorted(meta, key=lambda k: int(k)):
        entry = meta[pid]
        for field in ("name", "tags"):
            if not entry.get(field):
                raise SystemExit(f"palette-meta.json {pid}: missing `{field}`")
        card = on_disk[entry["source"]]
        name = entry["name"]
        stops = stops_for(card)
        rgbs = {s: hex_to_rgb01(s) for s in stops}

        palettes.append({
            "id": pid,
            "slug": slug(name),
            "name": name,
            "source": card.name,
            "preferredMode": entry.get("preferredMode", "light"),
            "tags": entry["tags"],
            "notes": entry.get("notes", ""),
            "stops": [
                # step is the position along the sampled ramp, not the card's
                # own scale label (those differ per source: 0-100%, 50-900).
                {"step": round(100 * i / (len(stops) - 1)), "hex": s,
                 "luminance": round(rel_luminance(rgbs[s]), 4),
                 "contrastOnWhite": round(contrast(rgbs[s], (1, 1, 1)), 2),
                 "contrastOnBlack": round(contrast(rgbs[s], (0, 0, 0)), 2)}
                for i, s in enumerate(stops)
            ],
            "gradient": gradient_of(stops),
            "tokens": {"light": derive(stops, "light"), "dark": derive(stops, "dark")},
        })
    return palettes


# ---------------------------------------------------------------- gates
def measured_contrast(palette_mode: dict) -> dict:
    r = palette_mode["roles"]
    g = hex_to_rgb01
    return {
        "fgOnBg": round(contrast(g(r["fg"]), g(r["bg"])), 2),
        "mutedOnBg": round(contrast(g(r["fg-muted"]), g(r["bg"])), 2),
        "onPrimary": round(contrast(g(r["on-primary"]), g(r["primary"])), 2),
        "onAccent": round(contrast(g(r["on-accent"]), g(r["accent"])), 2),
        "primaryOnBg": round(contrast(g(r["primary"]), g(r["bg"])), 2),
    }


THRESHOLDS = {
    "fgOnBg": MIN_FG_CONTRAST,
    "mutedOnBg": MIN_MUTED_CONTRAST,
    "onPrimary": MIN_ON_CONTRAST,
    "onAccent": MIN_ON_CONTRAST,
    "primaryOnBg": PRIMARY_MIN_CONTRAST,
}


def check(palettes: list[dict], drift: list[str] | None = None) -> int:
    failures = []
    for p in palettes:
        for mode, payload in p["tokens"].items():
            for metric, value in measured_contrast(payload).items():
                if value < THRESHOLDS[metric]:
                    failures.append(
                        f"{p['id']} {p['name']} [{mode}] {metric}={value} < {THRESHOLDS[metric]}")
    for item in drift or []:
        failures.append(f"generated file out of date: {item} (re-run without --check)")
    if failures:
        print(f"gate FAILED ({len(failures)}):")
        for f in failures:
            print("  " + f)
        return 1
    print(f"contrast gate OK: {len(palettes)} palettes x 2 modes; artifacts up to date")
    return 0


def drift(palettes: list[dict]) -> list[str]:
    """Artifacts committed next to the script must match a fresh render."""
    stale = []
    for name, render in ARTIFACTS.items():
        path = REF / name
        expected = render(palettes)
        actual = path.read_text(encoding="utf-8") if path.exists() else None
        if actual != expected:
            stale.append(name)
    return stale


# ---------------------------------------------------------------- emitters
def render_json(palettes: list[dict]) -> str:
    doc = {
        "schemaVersion": 2,
        "description": "Colour values measured from references/*.jpg; tags and "
                       "preferredMode come from references/palette-meta.json. Every "
                       "role carries a source: 'stop' = measured, 'generated' = "
                       "synthesised to satisfy contrast.",
        "count": len(palettes),
        "palettes": palettes,
    }
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def render_css(palettes: list[dict]) -> str:
    lines = [
        "/* Generated by scripts/extract_palettes.py - do not edit by hand. */",
        "/* Primitives: --c-<slug>-1..5, in the order printed on the card. */",
        '/* Semantics:  [data-palette="<slug>"][data-mode="light|dark"] */',
        "",
        ":root {",
    ]
    for p in palettes:
        for i, s in enumerate(p["stops"], start=1):
            lines.append(f"  --c-{p['slug']}-{i}: {s['hex']};")
    lines += ["}", ""]

    for p in palettes:
        for mode in ("light", "dark"):
            r = p["tokens"][mode]["roles"]
            m = measured_contrast(p["tokens"][mode])
            lines += [
                f"/* {p['id']} {p['name']} - {mode} */",
                f'[data-palette="{p["slug"]}"][data-mode="{mode}"] {{',
            ]
            for role in ROLE_ORDER:
                lines.append(f"  --{role}: {r[role]};")
            lines += [
                f"  /* fg/bg {m['fgOnBg']}:1 | on-primary {m['onPrimary']}:1 */",
                "}",
                "",
            ]
    return "\n".join(lines)


def render_board(palettes: list[dict]) -> str:
    count = len(palettes)
    cards = []
    for p in palettes:
        stops = "".join(
            f'<div class="stop"><span style="background:{s["hex"]}"></span>'
            f'<code>{s["hex"]}</code><em>{s["step"]}%</em></div>'
            for s in p["stops"])
        panels = []
        for mode in ("light", "dark"):
            r = p["tokens"][mode]["roles"]
            m = measured_contrast(p["tokens"][mode])
            syn = len(p["tokens"][mode]["synthetic"])
            panels.append(f"""
      <div class="panel" style="--bg:{r['bg']};--surface:{r['surface']};--surface-2:{r['surface-2']};
          --fg:{r['fg']};--fg-muted:{r['fg-muted']};--primary:{r['primary']};
          --on-primary:{r['on-primary']};--accent:{r['accent']};--on-accent:{r['on-accent']};
          --border:{r['border']}">
        <div class="panel-head"><span>{mode}</span><em>{syn} 项合成</em></div>
        <div class="row">
          <button class="btn-primary">Primary</button>
          <button class="btn-accent">Accent</button>
          <span class="chip">chip</span>
        </div>
        <p class="body">正文 Body text<span class="muted"> · 次要 muted</span></p>
        <div class="surface2">surface-2</div>
        <p class="metrics">fg/bg {m['fgOnBg']}:1 · on-P {m['onPrimary']}:1 · muted {m['mutedOnBg']}:1</p>
      </div>""")
        tags = p["tags"]
        cards.append(f"""
  <section class="card">
    <header>
      <h2>{p['name']}</h2>
      <p><span class="id">{p['id']}</span>{tags['hueFamily']} · {tags['tone']} · 默认 {p['preferredMode']}</p>
      <p class="mood">{' / '.join(tags['moodZh'])} · {tags['scenes'][0]}</p>
    </header>
    <div class="stops">{stops}</div>
    <div class="panels">{''.join(panels)}</div>
  </section>""")

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Palette board · {count} palettes x 2 modes</title>
<style>
  :root {{ --page:#FAFAF8; --ink:#14140F; --dim:#6B6B63; --line:#E4E4DC; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:48px 40px 80px; background:var(--page); color:var(--ink);
    font:15px/1.6 ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif; }}
  h1 {{ font-size:26px; letter-spacing:-.02em; margin:0 0 6px; }}
  .lede {{ color:var(--dim); max-width:74ch; margin:0 0 40px; font-size:14px; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(360px,1fr)); gap:22px; }}
  .card {{ border:1px solid var(--line); border-radius:14px; overflow:hidden; background:#fff; }}
  .card header {{ padding:16px 16px 12px; }}
  .card h2 {{ font-size:16px; margin:0 0 4px; letter-spacing:-.01em; }}
  .card header p {{ margin:0; font-size:12px; color:var(--dim); }}
  .mood {{ margin-top:3px !important; color:#9A9A92 !important; }}
  .id {{ display:inline-block; margin-right:8px; padding:1px 6px; border-radius:5px;
    background:#EFEFE8; color:#55554D; font-variant-numeric:tabular-nums; }}
  .stops {{ display:flex; height:78px; }}
  .stop {{ flex:1; display:flex; flex-direction:column; justify-content:flex-end; }}
  .stop span {{ flex:1; }}
  .stop code {{ font-size:9px; padding:2px 0 0; text-align:center; }}
  .stop em {{ font-style:normal; font-size:8px; color:#9A9A92; text-align:center; padding-bottom:3px; }}
  .panels {{ display:grid; grid-template-columns:1fr 1fr; }}
  .panel {{ background:var(--bg); padding:10px 12px 12px; }}
  .panel-head {{ display:flex; justify-content:space-between; font-size:9.5px;
    text-transform:uppercase; letter-spacing:.09em; color:var(--fg-muted); margin-bottom:8px; }}
  .panel-head em {{ font-style:normal; }}
  button {{ font:inherit; font-size:11.5px; padding:6px 10px; border-radius:7px;
    border:1px solid transparent; cursor:pointer; }}
  .btn-primary {{ background:var(--primary); color:var(--on-primary); }}
  .btn-accent {{ background:var(--accent); color:var(--on-accent); }}
  .chip {{ font-size:11px; padding:4px 8px; border-radius:999px; background:var(--surface);
    color:var(--fg-muted); border:1px solid var(--border); }}
  .row {{ display:flex; gap:6px; align-items:center; flex-wrap:wrap; margin-bottom:8px; }}
  .body {{ font-size:12px; margin:0 0 8px; color:var(--fg); }}
  .muted {{ color:var(--fg-muted); }}
  .surface2 {{ background:var(--surface-2); color:var(--fg); font-size:11px;
    padding:6px 8px; border-radius:6px; margin-bottom:8px; }}
  .metrics {{ font-size:9.5px; color:var(--fg-muted); margin:0; }}
  footer {{ margin-top:40px; font-size:12px; color:var(--dim); }}
</style></head>
<body>
  <h1>Palette board — {count} 组 · 亮暗成对</h1>
  <p class="lede">色值由脚本从卡片测量（±1/通道）。每张卡下方是同一配色的亮/暗两套 token；
  「n 项合成」表示该模式下为了满足对比度补出来的角色数量，不是原设计师的色值。</p>
  <div class="grid">{''.join(cards)}</div>
  <footer>generated by scripts/extract_palettes.py</footer>
</body></html>"""
    return html


def report(palettes: list[dict]) -> None:
    print(f"{'#':<3}{'name':<16}{'mode':<7}{'fg/bg':>7}{'muted':>7}{'onP':>7}{'onA':>7}{'syn':>5}")
    for p in palettes:
        for mode in ("light", "dark"):
            m = measured_contrast(p["tokens"][mode])
            syn = len(p["tokens"][mode]["synthetic"])
            print(f"{p['id']:<3}{p['name'][:15]:<16}{mode:<7}{m['fgOnBg']:>7.1f}"
                  f"{m['mutedOnBg']:>7.1f}{m['onPrimary']:>7.1f}{m['onAccent']:>7.1f}{syn:>5}")


ARTIFACTS = {
    "palettes.json": render_json,
    "palettes.css": render_css,
    "palette-board.html": render_board,
}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true",
                    help="gate only: contrast + artifacts up to date, never writes")
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args()

    data = build()
    stale: list[str] = []
    if args.check:
        stale = drift(data)
    else:
        for name, render in ARTIFACTS.items():
            (REF / name).write_text(render(data), encoding="utf-8")
        print(f"wrote {len(data)} palettes -> {', '.join(ARTIFACTS)}")
    if args.report:
        report(data)
    sys.exit(check(data, stale))
