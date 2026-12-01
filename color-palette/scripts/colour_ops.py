#!/usr/bin/env python3
"""OKLCH tweaks and brand-colour re-ramping.

All conversions go through the same OKLab matrices as extract_palettes.py.
Out-of-gamut colours are clamped by progressively reducing chroma - the step
that triggered a clamp is reported so callers can surface it in the UI.
"""

from __future__ import annotations

import math

import extract_palettes as ep

MAX_L_DELTA = 15.0   # percent points
MAX_H_DELTA = 60.0   # degrees


def oklch_to_hex(lightness: float, chroma: float, hue: float) -> tuple[str, bool]:
    """Return (hex, clamped). Chroma is reduced in 5% steps until in sRGB."""
    lightness = max(0.0, min(1.0, lightness))
    hue_rad = math.radians(hue % 360)
    for step in range(21):
        scale = 1.0 - 0.05 * step
        a = math.cos(hue_rad) * chroma * scale
        b = math.sin(hue_rad) * chroma * scale
        out = ep.oklab_to_hex(lightness, a, b)
        if out:
            return out, step > 0
    return "#808080", True


def delta_e_ok(a: str, b: str) -> float:
    """OKLab Euclidean distance (ΔEok), not ΔE2000 - documented as such."""
    la, aa, ba = ep.oklab(ep.hex_to_rgb01(a))
    lb, ab, bb = ep.oklab(ep.hex_to_rgb01(b))
    return math.sqrt((la - lb) ** 2 + (aa - ab) ** 2 + (ba - bb) ** 2)


def apply_tweaks(stops: list[str], lightness: float = 0.0,
                 hue: float = 0.0) -> tuple[list[str], bool]:
    """Shift L and H per stop, preserving chroma. Percent points for L."""
    if not -MAX_L_DELTA <= lightness <= MAX_L_DELTA:
        raise ValueError(f"lightness must be within +/-{MAX_L_DELTA}")
    if not -MAX_H_DELTA <= hue <= MAX_H_DELTA:
        raise ValueError(f"hue must be within +/-{MAX_H_DELTA}")
    if not lightness and not hue:
        return list(stops), False

    out, clamped = [], False
    for stop in stops:
        lab = ep.oklab(ep.hex_to_rgb01(stop))
        chroma = math.hypot(lab[1], lab[2])
        hue0 = math.degrees(math.atan2(lab[2], lab[1]))
        hexv, was_clamped = oklch_to_hex(
            lab[0] + lightness / 100, chroma, hue0 + hue)
        out.append(hexv)
        clamped = clamped or was_clamped
    return out, clamped


def rebrand(stops: list[str], brand: str) -> tuple[list[str], list[float], bool]:
    """Use the brand hue+chroma on the ramp's own lightness ladder.

    Chroma per step is scaled by the original step's chroma so the ramp keeps
    some of its light/dark variation instead of becoming five identical hues.
    """
    bl, ba, bb = ep.oklab(ep.hex_to_rgb01(brand))
    brand_c = math.hypot(ba, bb)
    brand_h = math.degrees(math.atan2(bb, ba))
    originals = [ep.oklab(ep.hex_to_rgb01(s)) for s in stops]
    chromas = [math.hypot(a, b) for _, a, b in originals]
    peak = max(chromas) or 1.0

    out, deltas, clamped = [], [], False
    for stop, lab, chroma in zip(stops, originals, chromas):
        scaled = brand_c * (0.55 + 0.45 * chroma / peak)
        hexv, was_clamped = oklch_to_hex(lab[0], scaled, brand_h)
        out.append(hexv)
        deltas.append(round(delta_e_ok(hexv, stop), 2))
        clamped = clamped or was_clamped
    return out, deltas, clamped
