#!/usr/bin/env python3
"""Export a single selection into the five agreed token formats, and gate it.

Zero external dependencies. Consumes the selection dict produced by
palette_picker.make_selection() - tokens already reflect tweaks/brand re-ramp.

Formats
    selection.json      full contract, written verbatim
    tokens.css          :root primitives + [data-palette][data-mode] semantics
    tokens.json         DTCG-style {$type,$value} groups
    theme.css           Tailwind v4 @theme blocks per mode
    tailwind.config.js  Tailwind v3 theme.extend.colors object

Only semantic + status + --gradient-brand are exposed as usable tokens;
primitives appear as provenance comments only (per agreed decision).
"""

from __future__ import annotations

import json
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import extract_palettes as ep  # noqa: E402

SEMANTIC_ROLES = list(ep.ROLE_ORDER)
FORGE_EXTRA_ROLES = [
    "brand-primary", "primary-ink", "primary-deep",
    "brand-accent", "accent-ink",
    "brand-logo", "logo", "logo-bg",
    "support", "support-ink", "support-deep",
]
STATUS_ROLES = ["success", "warning", "danger", "info"]
MODES = ("light", "dark")

OUTPUT_FILES = (
    "selection.json",
    "tokens.css",
    "tokens.json",
    "theme.css",
    "tailwind.config.js",
)


def open_browser(url: str) -> None:
    """Open URL in the user's browser detached from this process tree."""
    if sys.platform == "win32":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            subprocess.Popen(
                ["explorer.exe", url],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )
            return
        except OSError:
            pass
    webbrowser.open(url)


# ---------------------------------------------------------------- gate
# Two explicit contrast contracts. "AAA" is the project default and matches
# extract_palettes.THRESHOLDS; "AA" relaxes *only* body text on canvas
# (7:1 -> 4.5:1) because every other metric is already at its AA floor.
# The standard is a first-class parameter rather than an implicit downgrade:
# callers must ask for AA, and the choice is written to selection.json, the
# tokens.css header and the SQLite payload, so a weaker contract is traceable.
STANDARDS = ("AAA", "AA")
AA_BODY_CONTRAST = 4.5
# Only the metrics a standard actually relaxes are listed here; everything else
# keeps reading extract_palettes.THRESHOLDS, so there is one source of truth.
STANDARD_OVERRIDES: dict[str, dict[str, float]] = {
    "AAA": {},
    "AA": {"fgOnBg": AA_BODY_CONTRAST},
}


def normalize_standard(standard: Any) -> str:
    """Return a valid standard name, or raise. Never falls back silently."""
    if standard is None:
        return "AAA"
    if not isinstance(standard, str) or standard not in STANDARDS:
        raise ValueError(f"unknown contrast standard: {standard!r}")
    return standard


def thresholds_for(standard: Any) -> dict[str, float]:
    """Full threshold map for `standard`, resolved against the live AAA set."""
    return {**ep.THRESHOLDS, **STANDARD_OVERRIDES[normalize_standard(standard)]}


def evaluate_gate(selection: dict, standard: Any = "AAA") -> dict:
    """Measure every threshold on the selection's *actual* tokens.

    Returns {"ok": bool, "standard": str, "failures": [...], "measurements": {...}}.
    A failure is {"mode", "metric", "actual", "min", "detail"}.
    """
    std = normalize_standard(standard)
    thresholds = thresholds_for(std)
    failures: list[dict[str, Any]] = []
    measurements: dict[str, dict[str, float]] = {}
    tokens = selection.get("tokens") or {}
    for mode in MODES:
        roles = tokens.get(mode)
        if not roles:
            continue
        # measured_contrast expects a {"roles": {...}} payload.
        actual = ep.measured_contrast({"roles": roles})
        if roles.get("primary-ink"):
            ink_on_bg = round(ep.contrast(
                ep.hex_to_rgb01(roles["primary-ink"]), ep.hex_to_rgb01(roles["bg"])), 2)
            actual = {**actual, "primaryOnBg": max(actual.get("primaryOnBg", 0.0), ink_on_bg)}
        measurements[mode] = actual
        for metric, minimum in thresholds.items():
            value = actual.get(metric)
            if value is None or value < minimum:
                failures.append({
                    "mode": mode,
                    "metric": metric,
                    "actual": value,
                    "min": minimum,
                    "detail": f"{mode} {metric} {value}:1 < {minimum}:1",
                })
    return {"ok": not failures, "standard": std,
            "failures": failures, "measurements": measurements}


# ---------------------------------------------------------------- css helpers
def _css_comment(selection: dict) -> str:
    p = selection.get("palette") or {}
    standard = normalize_standard(selection.get("gateStandard"))
    return (f"/* {p.get('name', '?')} ({p.get('id', '?')}) - "
            f"{selection.get('mode', '?')} | contrast {standard} | "
            f"generated by palette_export.py */")


def _status_colours() -> dict[str, str]:
    """Fixed universal status set (per agreed decision); not palette-derived."""
    return {
        "success": "#1B7F4B",
        "warning": "#9A6700",
        "danger": "#B42318",
        "info": "#1D4ED8",
    }


def _ordered_roles(roles: dict[str, Any]) -> list[str]:
    base = [r for r in SEMANTIC_ROLES if r in roles]
    extra = [r for r in FORGE_EXTRA_ROLES if r in roles and r not in SEMANTIC_ROLES]
    return base + extra


def _status_for_mode(selection: dict, mode: str) -> dict[str, str]:
    status = selection.get("status")
    if isinstance(status, dict) and isinstance(status.get(mode), dict):
        return dict(status[mode])
    return _status_colours()


def _status_on_for_mode(selection: dict, mode: str) -> dict[str, str]:
    status_on = selection.get("statusOn")
    if isinstance(status_on, dict) and isinstance(status_on.get(mode), dict):
        return dict(status_on[mode])
    return {}


def render_tokens_css(selection: dict) -> str:
    p = selection.get("palette") or {}
    slug = p.get("slug", "palette")
    lines = [
        _css_comment(selection),
        "/* Primitive ramp is provenance only - do not consume directly. */",
        ":root {",
    ]
    # Provenance: primitives from the source palette stops, commented out.
    for s in (selection.get("sourceStops") or []):
        lines.append(f"  /* --c-{slug}-{s['step']}: {s['hex']}; */")
    lines += ["}", ""]

    tokens = selection.get("tokens") or {}
    for mode in MODES:
        roles = tokens.get(mode)
        if not roles:
            continue
        actual = ep.measured_contrast({"roles": roles})
        lines += [
            f'[data-palette="{slug}"][data-mode="{mode}"] {{',
        ]
        for role in _ordered_roles(roles):
            lines.append(f"  --{role}: {roles[role]};")
        for role, colour in _status_for_mode(selection, mode).items():
            lines.append(f"  --{role}: {colour};")
        for role, colour in _status_on_for_mode(selection, mode).items():
            lines.append(f"  --on-{role}: {colour};")
        grad = selection.get("gradient") or {}
        if grad.get("from"):
            lines.append(
                f"  --gradient-brand: linear-gradient({grad.get('angle', 0)}deg, "
                f"{grad['from']}, {grad.get('via', grad['from'])}, {grad['to']});")
        lines += [
            f"  /* fg/bg {actual['fgOnBg']}:1 | on-primary {actual['onPrimary']}:1 */",
            "}",
            "",
        ]
    return "\n".join(lines).rstrip() + "\n"


def render_tokens_json(selection: dict) -> str:
    """DTCG draft-style tokens: each leaf has $type and $value."""
    tokens = selection.get("tokens") or {}
    groups: dict[str, Any] = {}
    for mode in MODES:
        roles = tokens.get(mode)
        if not roles:
            continue
        group: dict[str, Any] = {}
        for role in _ordered_roles(roles):
            group[role] = {"$type": "color", "$value": roles[role]}
        groups[mode] = group
    raw_status = selection.get("status")
    if isinstance(raw_status, dict) and any(isinstance(raw_status.get(m), dict) for m in MODES):
        status: dict[str, Any] = {
            m: {r: {"$type": "color", "$value": c} for r, c in raw_status[m].items()}
            for m in MODES if isinstance(raw_status.get(m), dict)
        }
    else:
        status = {r: {"$type": "color", "$value": c}
                  for r, c in _status_colours().items()}
    grad = selection.get("gradient") or {}
    doc: dict[str, Any] = {
        "$description": f"semantic + status tokens for {selection.get('name', '?')}",
        **groups,
        "status": status,
        "gradient": {
            "brand": {"$type": "linear-gradient", "$value": {
                "from": grad.get("from"), "via": grad.get("via"),
                "to": grad.get("to"), "angle": grad.get("angle", 0),
            }},
        } if grad.get("from") else {},
    }
    raw_status_on = selection.get("statusOn")
    if isinstance(raw_status_on, dict) and any(isinstance(raw_status_on.get(m), dict) for m in MODES):
        doc["statusOn"] = {
            m: {r: {"$type": "color", "$value": c} for r, c in raw_status_on[m].items()}
            for m in MODES if isinstance(raw_status_on.get(m), dict)
        }
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def render_theme_css(selection: dict) -> str:
    """Tailwind v4: @theme defines light defaults; [data-mode] overrides dark."""
    tokens = selection.get("tokens") or {}
    light = tokens.get("light") or {}
    dark = tokens.get("dark") or {}
    status = _status_for_mode(selection, "light")
    status_on = _status_on_for_mode(selection, "light")
    lines = [_css_comment(selection), "@theme {"]
    for role in _ordered_roles(light):
        if light.get(role):
            lines.append(f"  --color-{role}: {light[role]};")
    for role, colour in status.items():
        lines.append(f"  --color-{role}: {colour};")
    for role, colour in status_on.items():
        lines.append(f"  --color-on-{role}: {colour};")
    lines += ["}", ""]
    if dark:
        lines += ['[data-mode="dark"] {']
        for role in _ordered_roles(dark):
            if dark.get(role):
                lines.append(f"  --color-{role}: {dark[role]};")
        raw_status = selection.get("status")
        if isinstance(raw_status, dict) and isinstance(raw_status.get("dark"), dict):
            for role, colour in raw_status["dark"].items():
                lines.append(f"  --color-{role}: {colour};")
        for role, colour in _status_on_for_mode(selection, "dark").items():
            lines.append(f"  --color-on-{role}: {colour};")
        lines += ["}", ""]
    return "\n".join(lines).rstrip() + "\n"


def render_tailwind_config(selection: dict) -> str:
    """Tailwind v3 theme.extend.colors fragment (plain JS object)."""
    tokens = selection.get("tokens") or {}
    light = tokens.get("light") or {}
    status = _status_for_mode(selection, "light")
    colours = {r: light[r] for r in _ordered_roles(light) if light.get(r)}
    colours.update(status)
    # json and JS object literals coincide for string:string maps.
    body = json.dumps(colours, ensure_ascii=False, indent=2)
    body = "\n".join("      " + line for line in body.splitlines())
    return ("// generated by palette_export.py - Tailwind v3 fragment\n"
            "module.exports = {\n  theme: {\n    extend: {\n"
            f"      colors: {body.lstrip()}\n"
            "    }\n  }\n};\n")


# ---------------------------------------------------------------- build/write
def build_exports(selection: dict, gate: dict | None = None) -> dict[str, str]:
    """Return {filename: content} for all five formats."""
    if gate is None:
        gate = evaluate_gate(selection, selection.get("gateStandard", "AAA"))
    payload = dict(selection)
    payload["gate"] = {
        "ok": gate["ok"],
        "standard": gate.get("standard", normalize_standard(selection.get("gateStandard"))),
        "failures": gate["failures"],
        "override": bool(selection.get("gateOverride", False)),
    }
    payload["outputs"] = list(OUTPUT_FILES)
    return {
        "selection.json": json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        "tokens.css": render_tokens_css(selection),
        "tokens.json": render_tokens_json(selection),
        "theme.css": render_theme_css(selection),
        "tailwind.config.js": render_tailwind_config(selection),
    }


def write_exports(out_dir: Path, selection: dict, gate: dict | None = None) -> list[str]:
    """Write all five exports; return their relative paths in fixed order."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    exports = build_exports(selection, gate)
    for name, content in exports.items():
        (out_dir / name).write_text(content, encoding="utf-8")
    return list(OUTPUT_FILES)


if __name__ == "__main__":
    # Debug helper: python palette_export.py <selection.json> [AAA|AA]
    src = Path(sys.argv[1])
    sel = json.loads(src.read_text(encoding="utf-8"))
    report = evaluate_gate(sel, sys.argv[2] if len(sys.argv) > 2 else "AAA")
    print(json.dumps(report, ensure_ascii=False, indent=2))
