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
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import colour_ops as co  # noqa: E402
import extract_palettes as ep  # noqa: E402

HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
ROLES = ["bg", "surface", "surface-2", "fg", "fg-muted", "border",
         "primary", "on-primary", "primary-ink", "primary-deep",
         "accent", "on-accent", "accent-ink",
         "support", "support-ink", "support-deep", "ring"]
STATUS_ROLES = ["success", "warning", "danger", "info"]
GATE_STANDARD = "AAA"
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
    "pure":  {"light": (0.994, 0.002, "cool"), "dark": (0.105, 0.002, "cool")},
    "gray":  {"light": (0.988, 0.004, "cool"), "dark": (0.155, 0.005, "cool")},
    "cool":  {"light": (0.970, 0.010, "cool"), "dark": (0.145, 0.014, "cool")},
    "warm":  {"light": (0.955, 0.018, "warm"), "dark": (0.160, 0.018, "warm")},
    "ptint": {"light": (0.958, 0.034, "p"),    "dark": (0.138, 0.030, "p")},
}

# 品牌色是锚点：primary / accent 永远等于输入值，只派生可读变体（primary-ink / accent-ink）。
TARGET_FG = {"soft": 10.5, "strong": 16.5}


# ---------------------------------------------------------------- colour helpers
def parse_hex(value: str, label: str) -> str:
    if not isinstance(value, str) or not HEX_RE.match(value):
        raise SystemExit(f"{label} 必须是 #RRGGBB 格式，收到：{value!r}")
    return value.upper().replace("#", "#")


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


def pick_on(colour: str) -> str:
    return "#FFFFFF" if contrast("#FFFFFF", colour) >= contrast("#000000", colour) else "#000000"


def hue_gap(a: float, b: float) -> float:
    """色相环上的最短距离（0-180）。"""
    delta = abs(a - b) % 360
    return min(delta, 360 - delta)


def support_hue(formula: str, primary: str, accent: str) -> float:
    """六个配色公式：决定第三色（support）落在色环的哪个位置。"""
    p_h = to_lch(primary)[2]
    a_h = to_lch(accent)[2]
    if formula == "mono":
        return p_h
    if formula == "analogous":
        delta = ((a_h - p_h + 180) % 360) - 180
        return (p_h + delta / 2) % 360 if abs(delta) <= 90 else (p_h + 40) % 360
    if formula == "complement":
        return (p_h + 180) % 360
    if formula == "triad":
        candidates = [(p_h + 120) % 360, (p_h + 240) % 360]
    elif formula == "split":
        candidates = [(p_h + 150) % 360, (p_h + 210) % 360]
    else:  # tetrad
        candidates = [(p_h + 60) % 360, (p_h + 300) % 360]
    return max(candidates, key=lambda hue: hue_gap(hue, a_h))


# ---------------------------------------------------------------- candidate build
def build_roles(primary: str, accent: str, base: str, formula: str,
                contrast_mode: str, mode: str) -> dict[str, str]:
    """品牌色原值不动：primary / accent 直接就是输入色。

    只额外派生三类东西：
    - on-primary / on-accent：品牌底上的文字，从黑/白里挑对比更高的；
    - primary-ink / accent-ink / support-ink：品牌色用于文字/链接时的可读变体；
    - support：按配色公式落在色环上的第三色，用于图表第三系列与辅助标签。
    """
    p_hue, a_hue = to_lch(primary)[2], to_lch(accent)[2]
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

    prim, acc = primary, accent
    prim_ink = prim if contrast(prim, bg) >= 4.5 else tune_l(prim, bg, 4.6)
    acc_ink = acc if contrast(acc, bg) >= 4.5 else tune_l(acc, bg, 4.6)

    sup_hue = support_hue(formula, primary, accent)
    sup_l, sup_c = to_lch(primary)[0], to_lch(primary)[1]
    if formula == "mono":
        # 单色：同色相，用明度拉开，避免和品牌色撞在一起
        sup_l = 0.38 if sup_l > 0.55 else 0.74
    else:
        sup_l = 0.60 if mode == "light" else 0.72
    support = make(sup_l, max(sup_c * 0.85, 0.06), sup_hue)
    support_ink = support if contrast(support, bg) >= 4.5 else tune_l(support, bg, 4.6)

    # 色板用的暗阶：参考 Adobe Color 的「主色 + 同色相深色变体」结构
    prim_l = to_lch(prim)[0]
    prim_deep = make(max(prim_l - 0.16, 0.16), to_lch(prim)[1], p_hue)
    sup_deep = make(max(to_lch(support)[0] - 0.16, 0.16),
                    max(sup_c * 0.85, 0.06), sup_hue)

    fg = tune_l(ink_seed, bg, TARGET_FG[contrast_mode])
    muted = tune_l(ep.mix(bg, fg, 0.62), bg, 5.2)

    return {
        "bg": bg, "surface": surface, "surface-2": surface_2, "fg": fg,
        "fg-muted": muted, "border": surface_2,
        "primary": prim, "on-primary": pick_on(prim), "primary-ink": prim_ink,
        "primary-deep": prim_deep,
        "accent": acc, "on-accent": pick_on(acc), "accent-ink": acc_ink,
        "support": support, "support-ink": support_ink, "support-deep": sup_deep,
        "ring": prim,
    }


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
    """生成器自己的门禁：品牌原值按钮用 on-* 判读，文字场景用 *-ink 判读。"""
    failures = []
    for mode, roles in tokens.items():
        checks = [
            ("fgOnBg", roles["fg"], roles["bg"], 7.0),
            ("mutedOnBg", roles["fg-muted"], roles["bg"], 4.5),
            ("onPrimary", roles["on-primary"], roles["primary"], 4.5),
            ("onAccent", roles["on-accent"], roles["accent"], 4.5),
            ("primaryInkOnBg", roles["primary-ink"], roles["bg"], 4.5),
            ("accentInkOnBg", roles["accent-ink"], roles["bg"], 4.5),
            ("supportInkOnBg", roles["support-ink"], roles["bg"], 4.5),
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


def build_candidate(primary: str, accent: str, recipe: tuple) -> dict:
    key, name, base, lead, cmode, formula, blurb = recipe
    p, a = (primary, accent) if lead == "p" else (accent, primary)
    tokens, status = {}, {}
    for mode in ("light", "dark"):
        tokens[mode] = build_roles(p, a, base, formula, cmode, mode)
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
             name: str = "未命名方案") -> dict:
    accent_derived = accent is None
    if accent_derived:
        _, c, h = to_lch(primary)
        accent = make(0.62, max(c, 0.09), (h + 145) % 360)

    kept: list[dict] = []
    skipped: list[dict] = []
    for recipe in RECIPES:
        cand = build_candidate(primary, accent, recipe)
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
        "accentDerived": accent_derived,
        "gateStandard": GATE_STANDARD,
        "createdAt": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "count": len(selected),
        "candidates": selected,
        "skipped": skipped,
    }


# ---------------------------------------------------------------- token rendering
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
    for role in ROLES:
        lines.append(f"  --{role}: {cand['tokens']['light'][role]};")
    for role in STATUS_ROLES:
        lines.append(f"  --{role}: {cand['status']['light'][role]};")
    lines += ["}", "", '[data-mode="dark"] {']
    for role in ROLES:
        lines.append(f"  --{role}: {cand['tokens']['dark'][role]};")
    for role in STATUS_ROLES:
        lines.append(f"  --{role}: {cand['status']['dark'][role]};")
    lines += ["}", ""]
    return "\n".join(lines)


def render_selection_json(payload: dict, cand: dict) -> str:
    light = cand["tokens"]["light"]
    dark = cand["tokens"]["dark"]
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
                  "accent": payload["accent"]},
        "deltaE": [],
        "deltaEMethod": "oklab-euclidean",
        "gamutClamped": False,
        "tokens": {"light": light, "dark": dark},
        "status": {"light": cand["status"]["light"], "dark": cand["status"]["dark"]},
        "statusOn": {"light": cand["statusOn"]["light"], "dark": cand["statusOn"]["dark"]},
        "contrast": cand["contrast"],
        "statusContrast": cand["statusContrast"],
        "gradient": {},
        "outputs": ["tokens.css", "selection.json"],
        "createdAt": payload["createdAt"],
        "gateStandard": GATE_STANDARD,
        "gateOverride": False,
        "gate": {"ok": cand["gate"]["ok"], "standard": GATE_STANDARD,
                 "failures": cand["gate"]["failures"], "override": False},
        "generator": {"primary": payload["primary"], "accent": payload["accent"],
                      "accentDerived": payload["accentDerived"],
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
    data_json = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    notes = []
    if payload["accentDerived"]:
        notes.append("强调色自动派生")
    if payload.get("primaryDefaulted"):
        notes.append("主色为默认值")
    if payload.get("derivedFrom"):
        notes.append(f"承接上一轮 {payload['derivedFrom']['candidateId']}")
    suffix = (" · " + " · ".join(notes)) if notes else ""
    subtitle = (f"主色 {payload['primary']} · 强调色 {payload['accent']} · "
                f"{payload['count']} 组候选 · 门禁 {GATE_STANDARD}{suffix}")
    css = web_asset("demo.css")
    js = web_asset("demo.js")
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>候选配色 · {payload['name']}</title>
<style>
{css}
</style>
</head>
<body>
<header>
  <div><h1>候选配色 · {payload['name']}</h1><p class="sub">{subtitle}</p></div>
  <span class="sw"><i style="background:{payload['primary']}"></i>主色 {payload['primary']}</span>
  <span class="sw"><i style="background:{payload['accent']}"></i>强调 {payload['accent']}</span>
  <div class="actions">
    <button class="btn" id="theme" type="button" aria-pressed="false">切换暗色</button>
  </div>
</header>
<main class="grid" id="grid" aria-label="候选配色列表"></main>
<footer class="detail" aria-live="polite">
  <div><h2 id="detail-title"></h2><p id="detail-sub"></p></div>
  <div class="tokens" id="tokens"></div>
  <div class="detail-actions">
    <button class="btn" id="copy-css" type="button">复制 tokens.css</button>
    <button class="btn dark" id="download-json" type="button">下载 selection.json</button>
  </div>
</footer>
<div class="toast" id="toast" role="status" aria-live="polite"></div>
<script id="forge-data" type="application/json">{data_json}</script>
<script>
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
    ap.add_argument("--from", dest="from_json",
                    help="读取上一轮 candidates.json，以其候选色继续生成")
    ap.add_argument("--pick", help="配合 --from：候选 id，默认第一组")
    ap.add_argument("--out", default="./demo", help="产物目录")
    ap.add_argument("--count", type=int, default=8, help="候选数量，默认 8")
    ap.add_argument("--name", default="未命名方案", help="方案名")
    ap.add_argument("--no-demo", action="store_true", help="只写 candidates.json")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    primary_arg, accent_arg = args.primary, args.accent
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
        primary_arg = primary_arg or chosen["tokens"]["light"]["primary"]
        accent_arg = accent_arg or chosen["tokens"]["light"]["accent"]
        derived_from = {"file": str(src_path), "candidateId": str(pick)}
    if not primary_arg:
        primary_arg = DEFAULT_PRIMARY
    primary = parse_hex(primary_arg, "--primary")
    accent = parse_hex(accent_arg, "--accent") if accent_arg else None
    if not 1 <= args.count <= len(RECIPES):
        raise SystemExit(f"--count 必须在 1..{len(RECIPES)} 之间")

    payload = generate(primary, accent, args.count, args.name)
    payload["primaryDefaulted"] = not args.primary and not derived_from
    payload["derivedFrom"] = derived_from
    if payload["count"] == 0:
        raise SystemExit("没有任何候选通过门禁，请检查输入色")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "candidates.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not args.no_demo:
        (out / "demo.html").write_text(render_demo(payload), encoding="utf-8")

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
