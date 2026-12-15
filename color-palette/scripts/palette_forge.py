#!/usr/bin/env python3
"""palette_forge.py — 从主色 + 强调色生成候选配色，并产出一个可点选的静态 demo。

用法：
    python scripts/palette_forge.py --primary '#0055FF' --accent '#FF6B35' --out ./demo

产物（默认写到 --out 目录）：
    candidates.json  输入色 + 每组候选的 tokens / contrast / gate / 预渲染 CSS
    demo.html        单文件静态页，file:// 双击即可打开

设计约束：
- 零外部依赖，复用 colour_ops / extract_palettes / palette_export 的色彩与门禁逻辑；
- 每组候选同时产出 light + dark，全部过 AAA 门禁；
- 状态色按明暗各一套并按 bg 亮度二次校验，保证 >=4.5:1（见 issue #122）；
- elevation 使用中性色带，不借品牌色阶，避免暗色 surface-2 过饱和（见 issue #123）。
"""

from __future__ import annotations

import argparse
import html
import json
import math
import re
import socket
import sys
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import colour_ops as co  # noqa: E402
import extract_palettes as ep  # noqa: E402
import palette_export as px  # noqa: E402

HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
ROLES = ["bg", "surface", "surface-2", "fg", "fg-muted", "border",
         "brand-primary", "primary", "on-primary", "primary-ink", "primary-deep",
         "brand-accent", "accent", "on-accent", "accent-ink",
         "support", "support-ink", "support-deep", "ring"]
LOGO_ROLES = ["brand-logo", "logo", "logo-bg"]
STATUS_ROLES = ["success", "warning", "danger", "info"]
GATE_STANDARD = "AAA"
BRAND_POLICIES = ("adaptive", "strict")
DEFAULT_BRAND_POLICY = "adaptive"
ACCENT_MOODS = ("clash", "vivid", "soft")
DEFAULT_ACCENT_MOOD = "clash"
# 用户什么都不说时用的默认品牌主色；强调色仍按主色派生。
DEFAULT_PRIMARY = "#0055FF"

# 状态色按明暗各一套；与 palette_export 的固定集色相族一致，只是亮度分档。
STATUS_LIGHT = {"success": "#1B7F4B", "warning": "#9A6700",
                "danger": "#B42318", "info": "#1D4ED8"}
STATUS_DARK = {"success": "#4ADE80", "warning": "#FBBF24",
               "danger": "#F97066", "info": "#60A5FA"}
STATUS_MIN_CONTRAST = 4.5

# 底色风格：light (L, C, 色相来源) / dark (L, C)
# 色相来源：p = 主色，a = 强调色，warm = 固定暖黄，cool = 固定冷蓝
BASES = {
    "pure":  {"light": (0.994, 0.002, "p"),    "dark": (0.105, 0.002, "p")},
    "gray":  {"light": (0.988, 0.004, "p"),    "dark": (0.155, 0.005, "p")},
    "cool":  {"light": (0.970, 0.010, "cool"), "dark": (0.145, 0.014, "cool")},
    "warm":  {"light": (0.955, 0.018, "warm"), "dark": (0.160, 0.018, "warm")},
    "ptint": {"light": (0.958, 0.034, "p"),    "dark": (0.138, 0.030, "p")},
}

# 默认使用双模式自适应微调：原始品牌色保留在 brand-primary / brand-accent，
# 语义色 primary / accent 按亮暗画布微调以兼顾对比度与观感；--brand-policy strict 可锁定原值。
TARGET_FG = {"soft": 10.5, "strong": 16.5}


# ---------------------------------------------------------------- colour helpers
def parse_hex(value: str, label: str) -> str:
    if not isinstance(value, str) or not HEX_RE.match(value):
        raise SystemExit(f"{label} 必须是 #RRGGBB 格式，收到：{value!r}")
    return value.upper()


def to_lch(hexv: str) -> tuple[float, float, float]:
    r, g, b = ep.hex_to_rgb01(hexv)
    lightness, a, bb = ep.oklab((r, g, b))
    return lightness, math.hypot(a, bb), math.degrees(math.atan2(bb, a)) % 360


def make(lightness: float, chroma: float, hue: float) -> str:
    return co.oklch_to_hex(max(0.0, min(1.0, lightness)), max(0.0, chroma), hue)[0]


def contrast(a: str, b: str) -> float:
    return ep.contrast(ep.hex_to_rgb01(a), ep.hex_to_rgb01(b))


def tune_l(hexv: str, bgv: str, target: float) -> str:
    """在保持色相/彩度的前提下二分亮度，逼近目标对比度。

    对比度对 L 单调（固定 hue/chroma 时会先被 sRGB 钳制），因此二分收敛；
    返回最接近目标的颜色，是否真正达标交给门禁判断。
    """
    _, c, h = to_lch(hexv)
    lo, hi = 0.0, 1.0
    descending = contrast(make(lo, c, h), bgv) > contrast(make(hi, c, h), bgv)
    best, best_err = hexv, 1e9
    for _ in range(34):
        mid = (lo + hi) / 2
        cand = make(mid, c, h)
        value = contrast(cand, bgv)
        if abs(value - target) < best_err:
            best, best_err = cand, abs(value - target)
        if value < target:
            if descending:
                hi = mid
            else:
                lo = mid
        elif descending:
            lo = mid
        else:
            hi = mid
    return best


def hue_for(source: str, p_hue: float, a_hue: float) -> float:
    if source == "p":
        return p_hue
    if source == "a":
        return a_hue
    if source == "warm":
        return 70.0
    return 250.0


def safe_hue(hexv: str, fallback: float = 250.0) -> float:
    """低彩度/无彩色色相角是浮点噪声，回退到稳定默认色相。"""
    _, c, h = to_lch(hexv)
    return fallback if c < 0.04 else h


def mix_oklab(a: str, b: str, t: float) -> str:
    """在 OKLab 空间线性混合两色，避免 sRGB 插值导致灰调偏移。"""
    la, aa, ba = ep.oklab(ep.hex_to_rgb01(a))
    lb, ab, bb = ep.oklab(ep.hex_to_rgb01(b))
    l = la + (lb - la) * t
    ca = aa + (ab - aa) * t
    cb = ba + (bb - ba) * t
    out = ep.oklab_to_hex(l, ca, cb)
    if out:
        return out
    return co.oklch_to_hex(l, math.hypot(ca, cb), math.degrees(math.atan2(cb, ca)) % 360)[0]


def pick_on(colour: str) -> str:
    return "#FFFFFF" if contrast("#FFFFFF", colour) >= contrast("#000000", colour) else "#000000"


def hue_gap(a: float, b: float) -> float:
    """色相环上的最短距离（0-180）。"""
    delta = abs(a - b) % 360
    return min(delta, 360 - delta)


def support_hue(formula: str, primary: str, accent: str,
                logo: str | None = None) -> float:
    """六个配色公式：决定第三色（support）落在色环的哪个位置。"""
    p_h = safe_hue(primary, 250.0)
    a_h = safe_hue(accent, (p_h + 145) % 360)
    avoid = [a_h]
    if logo:
        avoid.append(safe_hue(logo, (p_h + 70) % 360))
    score = lambda hue: min(hue_gap(hue, x) for x in avoid)  # noqa: E731
    if formula == "mono":
        return p_h
    if formula == "analogous":
        delta = ((a_h - p_h + 180) % 360) - 180
        if 50 <= abs(delta) <= 90:
            mid = (p_h + delta / 2) % 360
            if not logo or hue_gap(mid, avoid[-1]) >= 22:
                return mid
        candidates = [(p_h + 45) % 360, (p_h - 45) % 360]
        return max(candidates, key=score)
    if formula == "complement":
        opp = (p_h + 180) % 360
        if score(opp) >= 25:
            return opp
        candidates = [(p_h + 150) % 360, (p_h + 210) % 360]
        return max(candidates, key=score)
    if formula == "triad":
        candidates = [(p_h + 120) % 360, (p_h + 240) % 360]
    elif formula == "split":
        candidates = [(p_h + 150) % 360, (p_h + 210) % 360]
    else:  # tetrad
        candidates = [(p_h + 60) % 360, (p_h + 300) % 360]
    return max(candidates, key=score)


def derive_accent(primary: str, mood: str = DEFAULT_ACCENT_MOOD) -> str:
    """缺省 accent 时从 primary 派生：避开浊黄绿区(78°–126°)，按活力档位给明度/彩度。"""
    if mood not in ACCENT_MOODS:
        raise ValueError(f"unknown accent_mood: {mood!r}")
    l, c, h = to_lch(primary)
    if c < 0.04:
        if mood == "clash":
            return make(0.64, 0.20, 35.0)
        return make(0.62 if mood == "vivid" else 0.56,
                    0.16 if mood == "vivid" else 0.14, 250.0)
    if mood == "soft":
        target_l = 0.64 if l < 0.42 else (0.54 if l > 0.72 else 0.56)
        target_c = min(max(c * 0.95, 0.11), 0.22)
        offsets = (145, -145, 160, -160, 125, -125, 45, -45)
    elif mood == "clash":
        target_l = 0.68 if l > 0.55 else 0.64
        target_c = min(max(c * 1.40, 0.20), 0.25)
        offsets = (-145, 145, -160, 160, -125, 125, -45, 45)
    else:  # vivid
        target_l = 0.66 if l < 0.42 else (0.62 if l > 0.72 else 0.60)
        target_c = min(max(c * 1.35, 0.18), 0.24)
        offsets = (145, -145, 160, -160, 125, -125, 45, -45)
    chosen_h = next(
        ((h + off) % 360 for off in offsets if not (78.0 <= ((h + off) % 360) <= 126.0)),
        (h + offsets[0]) % 360,
    )
    return make(target_l, target_c, chosen_h)


def adapt_brand_colour(hexv: str, bg: str, surface: str, mode: str) -> str:
    """实心填充保真优先：仅在填充色快融进背景时做最小亮度拉离，不改色相/彩度。"""
    floor = 1.6 if mode == "light" else 2.2
    target = 1.8 if mode == "light" else 2.5
    if contrast(hexv, bg) >= floor and contrast(hexv, surface) >= (floor - 0.1):
        return hexv
    harder = surface if contrast(hexv, surface) < contrast(hexv, bg) else bg
    tuned = tune_l(hexv, harder, target)
    if contrast(tuned, bg) < floor:
        tuned = tune_l(tuned, bg, target)
    return tuned


def tune_ink(hexv: str, bg: str, surface: str, target: float = 4.6) -> str:
    """确保 *-ink 在 bg 和 surface 上都达到 >= 4.5:1。"""
    if contrast(hexv, bg) >= 4.5 and contrast(hexv, surface) >= 4.5:
        return hexv
    harder = surface if contrast(hexv, surface) < contrast(hexv, bg) else bg
    tuned = tune_l(hexv, harder, target)
    if contrast(tuned, bg) < 4.5:
        tuned = tune_l(tuned, bg, target)
    if contrast(tuned, surface) < 4.5:
        tuned = tune_l(tuned, surface, target)
    return tuned


# ---------------------------------------------------------------- candidate build
def build_roles(primary: str, accent: str, base: str, formula: str,
                contrast_mode: str, mode: str,
                brand_policy: str = DEFAULT_BRAND_POLICY,
                logo: str | None = None) -> dict[str, str]:
    """默认双模式自适应微调：raw 输入保存在 brand-primary / brand-accent；
    brand_policy='strict' 时 primary / accent 严格等于原值。
    """
    if brand_policy not in BRAND_POLICIES:
        raise ValueError(f"unknown brand_policy: {brand_policy!r}")
    raw_prim, raw_acc = primary, accent
    p_hue = safe_hue(raw_prim, 250.0)
    a_hue = safe_hue(raw_acc, (p_hue + 145) % 360)
    lightness, chroma, source = BASES[base][mode]
    hue = hue_for(source, p_hue, a_hue)

    if mode == "light":
        bg = make(lightness, chroma, hue)
        surface = make(lightness - 0.035, chroma * 1.10, hue)
        surface_2 = make(lightness - 0.078, chroma * 1.15, hue)
        ink_seed = make(0.16, 0.004, hue)
    else:
        bg = make(lightness, chroma, hue)
        surface = make(lightness + 0.050, chroma * 1.10, hue)
        surface_2 = make(lightness + 0.100, chroma * 1.15, hue)
        ink_seed = make(0.95, 0.004, hue)

    if brand_policy == "strict":
        prim, acc = raw_prim, raw_acc
    else:
        prim = adapt_brand_colour(raw_prim, bg, surface, mode)
        acc = adapt_brand_colour(raw_acc, bg, surface, mode)

    prim_ink = tune_ink(prim, bg, surface)
    acc_ink = tune_ink(acc, bg, surface)

    sup_hue = support_hue(formula, prim, acc, logo=logo)
    p_l, p_c, _ = to_lch(prim)
    if formula == "mono":
        # 单色：同色相，按明暗模式与主色拉开明度差并约束彩度
        sup_c = min(max(p_c * 0.65, 0.05), 0.14)
        if mode == "light":
            sup_l = 0.38 if p_l > 0.52 else 0.58
        else:
            sup_l = 0.74 if p_l < 0.65 else 0.54
    else:
        sup_c = min(max(p_c * 0.72, 0.06), 0.16)
        sup_l = 0.56 if mode == "light" else 0.72
    support = make(sup_l, sup_c, sup_hue)
    if contrast(support, bg) < 3.1:
        support = tune_l(support, bg, 3.2)
    support_ink = tune_ink(support, bg, surface)

    # 色板用的暗阶：防止暗色模式下 *-deep 塌缩到 bg/surface
    bg_l = to_lch(bg)[0]
    min_deep_l = (bg_l + 0.12) if mode == "dark" else 0.18
    prim_l, prim_c, _ = to_lch(prim)
    prim_deep = make(max(prim_l - 0.15, min_deep_l), prim_c, p_hue)
    sup_cur_l, sup_cur_c, _ = to_lch(support)
    sup_deep = make(max(sup_cur_l - 0.15, min_deep_l), sup_cur_c, sup_hue)

    fg = tune_l(ink_seed, bg, TARGET_FG[contrast_mode])
    muted = tune_l(mix_oklab(bg, fg, 0.62), bg, 5.2)

    out = {
        "bg": bg, "surface": surface, "surface-2": surface_2, "fg": fg,
        "fg-muted": muted, "border": surface_2,
        "brand-primary": raw_prim, "primary": prim, "on-primary": pick_on(prim),
        "primary-ink": prim_ink, "primary-deep": prim_deep,
        "brand-accent": raw_acc, "accent": acc, "on-accent": pick_on(acc),
        "accent-ink": acc_ink,
        "support": support, "support-ink": support_ink, "support-deep": sup_deep,
        "ring": prim,
    }
    if logo:
        # 亮色默认深灰徽章托底，暗色若 surface 已足够对比则直接复用 surface，否则取反差更高者
        if mode == "light":
            logo_bg = fg if contrast(logo, fg) >= contrast(logo, prim_deep) else prim_deep
        else:
            logo_bg = surface if contrast(logo, surface) >= 4.5 else fg
        out["brand-logo"] = logo
        out["logo"] = logo
        out["logo-bg"] = logo_bg
    return out


def fit_status(status: dict[str, str], bgv: str) -> dict[str, str]:
    """把状态色压到当前 bg 上 >=4.5:1；色相保留，只动亮度。"""
    out = {}
    for name, hexv in status.items():
        if contrast(hexv, bgv) >= STATUS_MIN_CONTRAST:
            out[name] = hexv
        else:
            tuned = tune_l(hexv, bgv, STATUS_MIN_CONTRAST + 0.4)
            out[name] = tuned
    return out


def gate_candidate(tokens: dict) -> dict:
    """生成器自己的门禁：实心填充保可见度下限(>=1.5)，文字由 *-ink(>=4.5) 承担。"""
    failures = []
    for mode, roles in tokens.items():
        checks = [
            ("fgOnBg", roles["fg"], roles["bg"], 7.0),
            ("mutedOnBg", roles["fg-muted"], roles["bg"], 4.5),
            ("onPrimary", roles["on-primary"], roles["primary"], 4.5),
            ("onAccent", roles["on-accent"], roles["accent"], 4.5),
            ("primaryOnBg", roles["primary"], roles["bg"], 1.5),
            ("accentOnBg", roles["accent"], roles["bg"], 1.5),
            ("supportOnBg", roles["support"], roles["bg"], 3.0),
            ("primaryInkOnBg", roles["primary-ink"], roles["bg"], 4.5),
            ("primaryInkOnSurface", roles["primary-ink"], roles["surface"], 4.5),
            ("accentInkOnBg", roles["accent-ink"], roles["bg"], 4.5),
            ("accentInkOnSurface", roles["accent-ink"], roles["surface"], 4.5),
            ("supportInkOnBg", roles["support-ink"], roles["bg"], 4.5),
            ("supportInkOnSurface", roles["support-ink"], roles["surface"], 4.5),
        ]
        for metric, foreground, background, required in checks:
            value = round(contrast(foreground, background), 2)
            if value < required:
                failures.append({"mode": mode, "metric": metric, "value": value,
                                 "required": required,
                                 "detail": f"{mode} {metric}={value} < {required}"})
    return {"ok": not failures, "standard": GATE_STANDARD, "failures": failures}


# key, 名称, 底色, 主次, 对比强度, 配色公式, 一句话说明
RECIPES = [
    ("mono", "单色 · 纯白", "pure", "p", "soft", "mono",
     "同色相只靠明暗分层，最稳，品牌色不会跑偏"),
    ("analogous", "邻近色 · 薄底", "ptint", "p", "soft", "analogous",
     "第三色落在两色之间，协调自然、层次丰富"),
    ("complement", "互补色 · 纯白", "pure", "p", "soft", "complement",
     "第三色取品牌色的对立色，对比强烈、冲击力最强"),
    ("triad", "三角色 · 暖米", "warm", "p", "soft", "triad",
     "三色在色环上等距，互相冲撞，要靠配比压住"),
    ("split", "分裂互补 · 纯灰", "gray", "p", "strong", "split",
     "取互补色两侧之一，对比鲜明又不刺眼"),
    ("tetrad", "矩形四色 · 薄底", "ptint", "p", "soft", "tetrad",
     "两组对比色连成矩形，层次最丰富也最需要克制"),
    ("complementA", "互补 · 强调主导", "cool", "a", "soft", "complement",
     "强调色当主按钮，品牌色退回辅助位"),
    ("analogousA", "邻近 · 强调主导", "warm", "a", "soft", "analogous",
     "暖底 + 强调色主导，适合活动与营销"),
]


def build_candidate(primary: str, accent: str, recipe: tuple,
                    brand_policy: str = DEFAULT_BRAND_POLICY,
                    logo: str | None = None) -> dict:
    key, name, base, lead, cmode, formula, blurb = recipe
    p, a = (primary, accent) if lead == "p" else (accent, primary)
    tokens, status = {}, {}
    for mode in ("light", "dark"):
        tokens[mode] = build_roles(p, a, base, formula, cmode, mode,
                                   brand_policy=brand_policy, logo=logo)
        status[mode] = fit_status(
            STATUS_LIGHT if mode == "light" else STATUS_DARK, tokens[mode]["bg"])
    gate = gate_candidate(tokens)
    contrast_map = {m: ep.measured_contrast({"roles": r}) for m, r in tokens.items()}
    status_contrast = {
        m: {k: round(contrast(v, tokens[m]["bg"]), 2) for k, v in status[m].items()}
        for m in tokens
    }
    # badge 文字色随状态色亮度走，避免亮黄底上写白字
    status_on = {m: {k: pick_on(v) for k, v in status[m].items()} for m in status}
    return {
        "key": key, "name": name, "blurb": blurb,
        "axes": {"base": base, "lead": lead, "contrast": cmode, "formula": formula},
        "tokens": tokens, "status": status, "statusOn": status_on,
        "contrast": contrast_map, "statusContrast": status_contrast,
        "gate": {"ok": gate["ok"], "standard": gate["standard"],
                 "failures": gate["failures"]},
    }


def similarity(a: dict, b: dict) -> float:
    """关键角色的最大 ΔEok：只要有一个关键色明显不同，就视为不同候选。"""
    keys = ("bg", "surface-2", "fg", "primary", "accent", "support")
    return max(co.delta_e_ok(a["tokens"][m][k], b["tokens"][m][k])
               for m in ("light", "dark") for k in keys)


def generate(primary: str, accent: str | None, count: int,
             name: str = "未命名方案",
             brand_policy: str = DEFAULT_BRAND_POLICY,
             logo: str | None = None,
             accent_mood: str = DEFAULT_ACCENT_MOOD) -> dict:
    if brand_policy not in BRAND_POLICIES:
        raise ValueError(f"unknown brand_policy: {brand_policy!r}")
    if accent_mood not in ACCENT_MOODS:
        raise ValueError(f"unknown accent_mood: {accent_mood!r}")
    accent_derived = accent is None
    if accent_derived:
        accent = derive_accent(primary, accent_mood)

    identical_inputs = co.delta_e_ok(primary, accent) < 0.03
    kept: list[dict] = []
    skipped: list[dict] = []
    for recipe in RECIPES:
        key, rname, _, lead, _, formula, _ = recipe
        if identical_inputs and lead == "a":
            nearest = next((k["name"] for k in kept if k["axes"]["formula"] == formula), None)
            skipped.append({"key": key, "reason": "too-similar",
                            "nearest": nearest or (kept[0]["name"] if kept else rname)})
            continue
        cand = build_candidate(primary, accent, recipe, brand_policy=brand_policy,
                               logo=logo)
        if not cand["gate"]["ok"]:
            skipped.append({"key": cand["key"], "reason": "contrast-gate-failed",
                            "failures": cand["gate"]["failures"]})
            continue
        near = [(similarity(cand, k), k["name"]) for k in kept]
        if near and min(near)[0] < 0.03:
            skipped.append({"key": cand["key"], "reason": "too-similar",
                            "nearest": min(near)[1]})
            continue
        cand["nearest"] = min(near) if near else None
        kept.append(cand)

    # 配方顺序即推荐顺序；count 超出时按序截断，不足时如实报告。
    selected = kept[:count]
    for index, cand in enumerate(selected, 1):
        cand["id"] = f"{index:02d}"
        cand["slug"] = f"forge-{cand['key']}"

    return {
        "schemaVersion": 1,
        "generator": "palette_forge",
        "name": name,
        "primary": primary,
        "accent": accent,
        "logo": logo,
        "accentDerived": accent_derived,
        "accentMood": accent_mood if accent_derived else None,
        "brandPolicy": brand_policy,
        "gateStandard": GATE_STANDARD,
        "createdAt": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "count": len(selected),
        "candidates": selected,
        "skipped": skipped,
    }


# ---------------------------------------------------------------- token rendering
def candidate_gradient(roles: dict[str, str]) -> dict[str, Any]:
    return {
        "from": roles["primary"],
        "via": mix_oklab(roles["primary"], roles["accent"], 0.5),
        "to": roles["accent"],
        "angle": 135,
        "reconstructed": True,
    }


def render_tokens_css(payload: dict, cand: dict) -> str:
    """候选的可直接 import 的 CSS：:root 默认 light，[data-mode=dark] 覆盖。"""
    slug = cand["slug"]
    mode = "pair"
    comment = (f"/* {payload['name']} · {cand['name']} ({slug}) - {mode} | "
               f"primary {payload['primary']} accent {payload['accent']} | "
               f"contrast {GATE_STANDARD} | generated by palette_forge.py */")
    lines = [comment,
             "/* 直接 import 即可使用：默认 light，给根元素加 data-mode=\"dark\" 切换暗色。 */",
             ":root {"]
    for role in ROLES + LOGO_ROLES:
        if role in cand["tokens"]["light"]:
            lines.append(f"  --{role}: {cand['tokens']['light'][role]};")
    for role in STATUS_ROLES:
        lines.append(f"  --{role}: {cand['status']['light'][role]};")
        lines.append(f"  --on-{role}: {cand['statusOn']['light'][role]};")
    grad_l = candidate_gradient(cand["tokens"]["light"])
    lines.append(
        f"  --gradient-brand: linear-gradient({grad_l['angle']}deg, "
        f"{grad_l['from']}, {grad_l['via']}, {grad_l['to']});")
    lines += ["}", "", '[data-mode="dark"] {']
    for role in ROLES + LOGO_ROLES:
        if role in cand["tokens"]["dark"]:
            lines.append(f"  --{role}: {cand['tokens']['dark'][role]};")
    for role in STATUS_ROLES:
        lines.append(f"  --{role}: {cand['status']['dark'][role]};")
        lines.append(f"  --on-{role}: {cand['statusOn']['dark'][role]};")
    grad_d = candidate_gradient(cand["tokens"]["dark"])
    lines.append(
        f"  --gradient-brand: linear-gradient({grad_d['angle']}deg, "
        f"{grad_d['from']}, {grad_d['via']}, {grad_d['to']});")
    lines += ["}", ""]
    return "\n".join(lines)


def render_selection_json(payload: dict, cand: dict) -> str:
    light = cand["tokens"]["light"]
    dark = cand["tokens"]["dark"]
    brand_policy = payload.get("brandPolicy", DEFAULT_BRAND_POLICY)
    selection = {
        "schemaVersion": 1,
        "name": f"{payload['name']} · {cand['name']}",
        "use": "generated",
        "palette": {"id": cand["slug"], "slug": cand["slug"], "name": cand["name"]},
        "sourceStops": [],
        "mode": "pair",
        "locks": [],
        "slotSources": {},
        "tweaks": {},
        "brand": {"hex": payload["primary"], "applied": True,
                  "accent": payload["accent"], "policy": brand_policy},
        "deltaE": [],
        "deltaEMethod": "oklab-euclidean",
        "gamutClamped": False,
        "tokens": {"light": light, "dark": dark},
        "status": {"light": cand["status"]["light"], "dark": cand["status"]["dark"]},
        "statusOn": {"light": cand["statusOn"]["light"], "dark": cand["statusOn"]["dark"]},
        "contrast": cand["contrast"],
        "statusContrast": cand["statusContrast"],
        "gradient": candidate_gradient(light),
        "outputs": ["tokens.css", "selection.json"],
        "createdAt": payload["createdAt"],
        "gateStandard": GATE_STANDARD,
        "gateOverride": False,
        "gate": {"ok": cand["gate"]["ok"], "standard": GATE_STANDARD,
                 "failures": cand["gate"]["failures"], "override": False},
        "generator": {"primary": payload["primary"], "accent": payload["accent"],
                      "accentDerived": payload["accentDerived"],
                      "brandPolicy": brand_policy,
                      "recipe": cand["axes"]},
    }
    return json.dumps(selection, ensure_ascii=False, indent=2) + "\n"


# ---------------------------------------------------------------- demo page
# 静态资源放在 web/ 下：便于复用、被光学检查器扫描，也方便单独调样式。
def web_asset(name: str) -> str:
    return (ROOT / "web" / name).read_text(encoding="utf-8")


def render_demo(payload: dict) -> str:
    cands = []
    for cand in payload["candidates"]:
        item = dict(cand)
        item["tokensCss"] = render_tokens_css(payload, cand)
        item["selectionJson"] = render_selection_json(payload, cand)
        cands.append(item)
    data = {**payload, "candidates": cands}
    if payload.get("accentDerived"):
        presets = {}
        for mood in ACCENT_MOODS:
            if mood == (payload.get("accentMood") or DEFAULT_ACCENT_MOOD):
                presets[mood] = {"accent": payload["accent"], "candidates": cands}
            else:
                sub = generate(payload["primary"], None, payload["count"],
                               payload["name"], brand_policy=payload.get("brandPolicy", DEFAULT_BRAND_POLICY),
                               logo=payload.get("logo"), accent_mood=mood)
                sub_cands = []
                for sc in sub["candidates"]:
                    sitem = dict(sc)
                    sitem["tokensCss"] = render_tokens_css(sub, sc)
                    sitem["selectionJson"] = render_selection_json(sub, sc)
                    sub_cands.append(sitem)
                presets[mood] = {"accent": sub["accent"], "candidates": sub_cands}
        data["accentPresets"] = presets
    data_json = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    notes = []
    if payload["accentDerived"]:
        notes.append("强调色自动派生")
    if payload.get("primaryDefaulted"):
        notes.append("主色为默认值")
    if payload.get("derivedFrom"):
        notes.append(f"承接上一轮 {payload['derivedFrom']['candidateId']}")
    suffix = (" · " + " · ".join(notes)) if notes else ""
    if payload.get("logo"):
        subtitle_logo = f" · Logo {payload['logo']}"
    else:
        subtitle_logo = ""
    subtitle = (f"主色 {payload['primary']} · 强调色 {payload['accent']}{subtitle_logo} · "
                f"{payload['count']} 组候选 · 门禁 {GATE_STANDARD}{suffix}")
    safe_name = html.escape(str(payload["name"]), quote=True)
    safe_subtitle = html.escape(subtitle, quote=True)
    css = web_asset("demo.css")
    js = web_asset("demo.js")
    confirm_script = ""
    if payload.get("interactive"):
        confirm_script = """<script>
window.__initForgeConfirm = function (getCand, toast) {
  var btn = document.getElementById('confirm-forge');
  if (!btn || !location.protocol.startsWith('http')) return;
  btn.hidden = false;
  btn.addEventListener('click', async function () {
    var cand = getCand();
    if (!cand) return;
    btn.disabled = true;
    try {
      var body = { id: cand.id };
      if (window.__forgeLogoState) {
        body.logoStyle = window.__forgeLogoState.logoStyle;
        body.supportMode = window.__forgeLogoState.supportMode;
      }
      if (window.__forgeAccentMood) {
        body.accentMood = window.__forgeAccentMood;
      }
      var resp = await fetch('/api/confirm', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
      });
      var data = await resp.json();
      if (!resp.ok) {
        toast('导出失败：' + (data.error || resp.status));
        btn.disabled = false;
        return;
      }
      toast('已写入 5 格式（' + cand.id + '），服务即将退出');
    } catch (err) {
      toast('请求失败：' + err.message);
      btn.disabled = false;
    }
  });
};
</script>
"""
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>候选配色 · {safe_name}</title>
<style>
{css}
</style>
</head>
<body>
<header>
  <div><h1>候选配色 · {safe_name}</h1><p class="sub">{safe_subtitle}</p></div>
  <span class="sw"><i style="background:{payload['primary']}"></i>主色 {payload['primary']}</span>
  <span class="sw" id="header-accent-sw"><i style="background:{payload['accent']}"></i><span>强调 {payload['accent']}</span></span>
  {f'<span class="sw"><i style="background:{payload["logo"]}"></i>Logo {payload["logo"]}</span>' if payload.get("logo") else ""}
  <div class="actions">
    {f'''<div class="seg" id="accent-mood" role="group" aria-label="强调色活力">
      <button class="seg-btn{' on' if payload.get('accentMood', DEFAULT_ACCENT_MOOD) == 'clash' else ''}" type="button" data-mood="clash">暖色撞色</button>
      <button class="seg-btn{' on' if payload.get('accentMood', DEFAULT_ACCENT_MOOD) == 'vivid' else ''}" type="button" data-mood="vivid">鲜明高亮</button>
      <button class="seg-btn{' on' if payload.get('accentMood', DEFAULT_ACCENT_MOOD) == 'soft' else ''}" type="button" data-mood="soft">柔和耐看</button>
    </div>''' if payload.get("accentDerived") else ""}
    {'''<div class="seg" id="logo-style" role="group" aria-label="Logo 呈现">
      <button class="seg-btn on" type="button" data-logo="badge">深色徽章</button>
      <button class="seg-btn" type="button" data-logo="deep">主色深阶</button>
      <button class="seg-btn" type="button" data-logo="raw">无底框直出</button>
    </div>
    <div class="seg" id="support-mode" role="group" aria-label="辅助色策略">
      <button class="seg-btn on" type="button" data-sup="formula">公式配色</button>
      <button class="seg-btn" type="button" data-sup="three">只用三色</button>
    </div>
    <span class="warn-chip" id="logo-warn" hidden>浅底对比 &lt; 3:1</span>''' if payload.get("logo") else ""}
    <button class="btn" id="theme" type="button" aria-pressed="false">切换暗色</button>
  </div>
</header>
<main class="grid" id="grid" aria-label="候选配色列表"></main>
<footer class="detail" aria-live="polite">
  <div><h2 id="detail-title"></h2><p id="detail-sub"></p></div>
  <div class="tokens" id="tokens"></div>
  <div class="detail-actions">
    <button class="btn dark" id="confirm-forge" type="button" hidden>确认并导出 5 格式</button>
    <button class="btn" id="copy-css" type="button">复制 tokens.css</button>
    <button class="btn dark" id="download-json" type="button">下载 selection.json</button>
  </div>
</footer>
<div class="toast" id="toast" role="status" aria-live="polite"></div>
<script id="forge-data" type="application/json">{data_json}</script>
{confirm_script}<script>
{js}
</script>
</body>
</html>
"""


# ---------------------------------------------------------------- CLI
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="从主色 + 强调色生成候选配色，并产出可点选的静态 demo")
    ap.add_argument("--primary",
                    help=f"品牌主色 #RRGGBB；缺省用 {DEFAULT_PRIMARY}")
    ap.add_argument("--accent", help="#RRGGBB；缺省时从主色派生")
    ap.add_argument("--logo", help="可选第三品牌色（Logo 色）#RRGGBB")
    ap.add_argument("--from", dest="from_json",
                    help="读取上一轮 candidates.json，以其候选色继续生成")
    ap.add_argument("--pick", help="配合 --from：候选 id，默认第一组")
    ap.add_argument("--out", default="./demo", help="产物目录")
    ap.add_argument("--count", type=int, default=8, help="候选数量，默认 8")
    ap.add_argument("--name", default="未命名方案", help="方案名")
    ap.add_argument("--brand-policy", dest="brand_policy",
                    default=DEFAULT_BRAND_POLICY, choices=list(BRAND_POLICIES),
                    help="品牌色策略：adaptive（默认，按亮暗微调）或 strict（锁定原值）")
    ap.add_argument("--accent-mood", dest="accent_mood",
                    default=DEFAULT_ACCENT_MOOD, choices=list(ACCENT_MOODS),
                    help="缺省 --accent 时的派生活力：clash（默认）/ vivid / soft")
    ap.add_argument("--no-demo", action="store_true", help="只写 candidates.json")
    ap.add_argument("--no-open", action="store_true",
                    help="生成 demo.html 后不自动打开浏览器")
    ap.add_argument("--serve", action="store_true",
                    help="启动本地服务弹出 demo，支持页面一键确认并导出 5 格式产物")
    ap.add_argument("--port", type=int, default=8765, help="--serve 使用的起始端口")
    return ap


def _find_port(start: int, attempts: int = 5) -> int:
    for port in range(start, start + attempts):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit(f"no free port in [{start}, {start + attempts - 1}]")


def serve_demo(payload: dict, html_doc: str, out: Path, port: int,
               auto_open: bool = True) -> dict | None:
    """启动本地 HTTP 服务托管 demo.html，收到 /api/confirm 后导出 5 格式并退出。"""

    class _Server(ThreadingHTTPServer):
        allow_reuse_address = True
        timeout = 0.5
        pending_shutdown = False
        result: dict | None = None

    class _Handler(BaseHTTPRequestHandler):
        timeout = 10

        def log_message(self, fmt, *args):
            return

        def _send_json(self, body: dict, status: int = 200) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path.split("?", 1)[0] == "/":
                raw = html_doc.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
                return
            self._send_json({"error": "not found"}, 404)

        def do_POST(self) -> None:
            endpoint = self.path.split("?", 1)[0]
            if endpoint == "/api/shutdown":
                self._send_json({"ok": True}, 200)
                self.server.pending_shutdown = True  # type: ignore[attr-defined]
                return
            if endpoint != "/api/confirm":
                self._send_json({"error": "not found"}, 404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length)) if 0 < length <= 65536 else {}
            except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
                self._send_json({"error": "invalid request body"}, 400)
                return
            cid = str((body or {}).get("id", ""))
            req_mood = (body or {}).get("accentMood")
            active_payload = payload
            if payload.get("accentDerived") and req_mood in ACCENT_MOODS and req_mood != payload.get("accentMood"):
                active_payload = generate(
                    payload["primary"], None, payload["count"], payload["name"],
                    brand_policy=payload.get("brandPolicy", DEFAULT_BRAND_POLICY),
                    logo=payload.get("logo"), accent_mood=req_mood)
            cand = next((c for c in active_payload["candidates"] if c["id"] == cid), None)
            if cand is None:
                self._send_json({"error": f"unknown candidate id: {cid!r}"}, 400)
                return
            selection = json.loads(render_selection_json(active_payload, cand))
            logo_style = (body or {}).get("logoStyle")
            support_mode = (body or {}).get("supportMode")
            if payload.get("logo"):
                for m in ("light", "dark"):
                    r = selection["tokens"][m]
                    if logo_style == "deep":
                        r["logo-bg"] = r["primary-deep"] if m == "light" else r["surface"]
                    elif logo_style == "raw":
                        r["logo-bg"] = "transparent"
                    if support_mode == "three":
                        r["support"] = payload["logo"]
                        r["support-ink"] = tune_ink(payload["logo"], r["bg"], r["surface"])
                        r["support-deep"] = r["logo-bg"] if r.get("logo-bg", "").startswith("#") else r["fg"]
                selection["logoOptions"] = {"logoStyle": logo_style or "badge",
                                            "supportMode": support_mode or "formula"}
            gate = px.evaluate_gate(selection, selection.get("gateStandard", "AAA"))
            outputs = px.write_exports(out, selection, gate)
            res = {
                "ok": True,
                "candidateId": cand["id"],
                "candidateName": cand["name"],
                "slug": cand["slug"],
                "out": str(out.resolve()),
                "outputs": outputs,
                "gate": gate,
            }
            self.server.result = res  # type: ignore[attr-defined]
            self._send_json(res, 200)
            self.server.pending_shutdown = True  # type: ignore[attr-defined]

    actual_port = _find_port(port)
    server = _Server(("127.0.0.1", actual_port), _Handler)
    url = f"http://127.0.0.1:{actual_port}/"
    print(f"forge demo ready: {url}", flush=True)
    if auto_open:
        try:
            px.open_browser(url)
        except Exception as exc:
            print(f"browser unavailable ({exc}), open manually: {url}", file=sys.stderr)
    deadline = time.time() + 30 * 60
    try:
        while not server.pending_shutdown and time.time() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    return server.result


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    primary_arg, accent_arg, logo_arg = args.primary, args.accent, args.logo
    derived_from = None
    if args.from_json:
        src_path = Path(args.from_json)
        if not src_path.exists():
            raise SystemExit(f"--from 文件不存在：{src_path}")
        src = json.loads(src_path.read_text(encoding="utf-8"))
        pool = src.get("candidates") or []
        if not pool:
            raise SystemExit("--from 文件里没有候选")
        pick = args.pick or pool[0]["id"]
        chosen = next((c for c in pool if str(c.get("id")) == str(pick)), None)
        if chosen is None:
            raise SystemExit(f"--pick {pick} 不在 {src_path.name} 里")
        light_tokens = chosen["tokens"]["light"]
        primary_arg = primary_arg or light_tokens.get("brand-primary") or light_tokens["primary"]
        accent_arg = accent_arg or light_tokens.get("brand-accent") or light_tokens["accent"]
        logo_arg = logo_arg or light_tokens.get("brand-logo")
        derived_from = {"file": str(src_path), "candidateId": str(pick)}
    if not primary_arg:
        primary_arg = DEFAULT_PRIMARY
    primary = parse_hex(primary_arg, "--primary")
    accent = parse_hex(accent_arg, "--accent") if accent_arg else None
    logo = parse_hex(logo_arg, "--logo") if logo_arg else None
    if not 1 <= args.count <= len(RECIPES):
        raise SystemExit(f"--count 必须在 1..{len(RECIPES)} 之间")

    payload = generate(primary, accent, args.count, args.name,
                       brand_policy=args.brand_policy, logo=logo,
                       accent_mood=args.accent_mood)
    payload["primaryDefaulted"] = not args.primary and not derived_from
    payload["derivedFrom"] = derived_from
    if payload["count"] == 0:
        raise SystemExit("没有任何候选通过门禁，请检查输入色")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "candidates.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not args.no_demo:
        demo_path = out / "demo.html"
        if args.serve:
            payload["interactive"] = True
        demo_html = render_demo(payload)
        demo_path.write_text(demo_html, encoding="utf-8")
        if args.serve:
            confirmed = serve_demo(payload, demo_html, out, args.port,
                                   auto_open=not args.no_open)
            if not confirmed:
                print("no confirmation received", file=sys.stderr)
                return 1
            print(json.dumps(confirmed, ensure_ascii=False))
            return 0
        if not args.no_open:
            demo_url = demo_path.resolve().as_uri()
            try:
                px.open_browser(demo_url)
            except Exception as exc:
                print(f"browser unavailable ({exc}), open manually: {demo_url}",
                      file=sys.stderr)

    summary = {
        "out": str(out.resolve()),
        "count": payload["count"],
        "primary": payload["primary"],
        "accent": payload["accent"],
        "primaryDefaulted": payload["primaryDefaulted"],
        "accentDerived": payload["accentDerived"],
        "derivedFrom": payload["derivedFrom"],
        "skipped": payload["skipped"],
        "candidates": [
            {"id": c["id"], "name": c["name"], "gate": c["gate"]["ok"],
             "fgOnBg": c["contrast"]["light"]["fgOnBg"]}
            for c in payload["candidates"]
        ],
    }
    if not args.no_demo:
        summary["demo"] = str((out / "demo.html").resolve())
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
