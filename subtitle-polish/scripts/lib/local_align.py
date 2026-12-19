# -*- coding: utf-8 -*-
"""local_align.py — 局部精修（json3 导引）的纯函数底座。

流程定位：对轴模式下的「局部精修」子流（J0→J6），解决的是**逐条局部错位**
（LLM 断句跨 json3 event、CPS 回拉起点、结束时间滞留），不是整集系统性
漂移——后者仍归 `align_audit` / `align_patch` 的 A0→A5。

三条不可违背的纪律：
  1. json3 **只用 event 级** `tStartMs/tDurationMs` 筛疑；词级 `tOffsetMs`
     是线性插值，不能当时间依据。
  2. 筛疑只产出候选；是否改时间必须经过局部 ASR 复核 + 规则/人工判定。
  3. 本模块默认**只改时间、不动文本**。缺句（语音有、字幕无）只产出
     `gaps` 清单，经确认后由独立的 `insert_local_cue` 批次写盘。

本模块不 import 任何音频/模型库，主环境只依赖 pysubs2；真正跑 ASR 的
`qwen_asr_slice.py` 在独立 Qwen 环境里执行，二者通过 JSON 交接。
"""
from __future__ import annotations

import bisect
import difflib
import hashlib
import json
import os
import re
import shutil
import tempfile
from datetime import datetime

from . import align_core as ac
from .ass_srt_pair import TRACK_EN, TRACK_ZH, parse_srt, style_to_track
from .time_fmt import seconds_to_ass, seconds_to_srt

# ---------------------------------------------------------------- 默认阈值

DEFAULT_FLAGS = {
    "squeeze_dur": 0.401,     # 秒：dur <= 此值且字符数达标 -> squeezed
    "squeeze_chars": 12,
    "cps": 35.0,              # 字符/秒
    "early": -0.45,           # ds = start - json3_event.start <= 此值 -> early
    "late": 0.30,             # ds >= 此值 -> late
    "long_dur": 7.0,          # 秒
    "wps": 6.5,               # 词/秒（>=5 个词时）——抓坏 event / 过挤行
    "wps_words": 5,
}
DEFAULT_REGION = {
    "merge_rows": 3,          # 两个疑点行之间最多隔几条未报警行
    "merge_sec": 6.0,         # 或时间间隔不超过此值
    "pad_rows": 1,            # 区域前后各多带几条字幕
    "pad_sec": 1.5,           # 再多留的音频余量
    "max_chunk": 55.0,        # 单切片上限（秒）
}
DEFAULT_GAP = {
    "gap_min": 2.0,           # 区域边缘空档 >= 此值才补探间隙窗口
    "max_span": 15.0,         # 单个间隙窗口上限（秒）
    "pad": 0.5,
    "min_words": 2,           # 判定缺句所需最少词数
    "min_dur": 0.8,           # 或最短时长（秒）
    "pause": 0.65,            # ASR 词间停顿超过此值断开成独立话语
}
DEFAULT_MATCH = {
    "min_coverage": 0.5,      # 行内词被 ASR 命中比例下限
    "high_coverage": 0.95,    # auto 可写的最低命中率
    "margin": 4.0,            # 局部 DP 在旧时间前后各搜索多少秒（同原型 local_match.py）
    "extrap_word": 0.22,      # 行首/行尾漏词没有邻近 ASR 词可借时的每词外推秒数
    "high_exact": 0.95,       # high 要求精确词命中占已匹配词的比例
    "high_max_delta": 0.50,   # high 允许单边最大位移（秒）：超过留给人工
    "high_dur_ratio": [0.70, 1.40],  # high 新旧时长比允许范围
    "min_change": 0.10,       # 新时间与旧时间最大差小于此值不提案
    "min_gap": 0.04,          # 相邻字幕最小间隙（秒）
    "min_dur": 0.10,          # 单条最短时长（秒）
    "max_adjust": 0.25,       # 为避免重叠允许的边界微调上限
}


# ---------------------------------------------------------------- 小工具

def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def text_key(text: str) -> str:
    """文本指纹：与词序/大小写/标点无关，用于写盘前乐观锁校验。"""
    return " ".join(ac.words_of(text))


def _round3(x) -> float:
    return round(float(x), 3)


def _write_text_atomic(path: str, text: str, had_bom: bool) -> None:
    """原子写回；按原文件 BOM 状态决定是否写 UTF-8 BOM。"""
    parent = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp = tempfile.mkstemp(prefix=".tmp_local_", dir=parent)
    try:
        os.close(fd)
        enc = "utf-8-sig" if had_bom else "utf-8"
        with open(tmp, "w", encoding=enc, newline="") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _read_raw(path: str):
    raw = open(path, "rb").read()
    had_bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    nl = "\r\n" if "\r\n" in text[:4000] else "\n"
    return raw, text, had_bom, nl


def _sha1_file(path: str) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


_TOKEN_RE = re.compile(r"[a-z0-9']+")


def _json3_tokens(text: str):
    t = (text or "").replace("’", "'").replace("‘", "'").lower()
    return [w for w in _TOKEN_RE.findall(t) if w]


def load_json3(path: str) -> list:
    """解析 YouTube 自动字幕 json3（兼容 `dDurationMs` / `tDurationMs`）。

    每个 event 返回 `t0/t1/text/words`：
      - `t0/t1` 是 event 级起止（权威边界）；
      - `words[].t` = `tStartMs + tOffsetMs`，这是 YouTube 自动字幕的**线性
        插值词时间**，只用于 J1 **粗筛**（定位「字幕行边界明显偏离对应词」），
        **绝不能**拿来当修正后的时间——最终时间一律来自局部切片 ASR。
    """
    with open(path, "r", encoding="utf-8-sig") as f:
        raw = json.load(f)
    events = []
    for ev in raw.get("events") or []:
        segs = ev.get("segs") or []
        text = " ".join(("".join(s.get("utf8", "") for s in segs)).split())
        if not text:
            continue
        try:
            t0 = float(ev.get("tStartMs", 0)) / 1000.0
        except (TypeError, ValueError):
            continue
        dur = ev.get("dDurationMs")
        if dur is None:
            dur = ev.get("tDurationMs")
        if dur is None:
            offs = [float(s.get("tOffsetMs", 0)) for s in segs
                    if s.get("tOffsetMs") is not None]
            dur_ms = max(offs) if offs else 1000.0
        else:
            dur_ms = float(dur)
        t1 = t0 + max(0.0, dur_ms / 1000.0)
        words = []
        for s in segs:
            u = s.get("utf8", "")
            if not u.strip():
                continue
            wt = t0 + float(s.get("tOffsetMs", 0)) / 1000.0
            for tk in _json3_tokens(u):
                words.append({"w": tk, "t": _round3(wt)})
        events.append({"t0": _round3(t0), "t1": _round3(t1),
                       "text": text, "words": words})
    events.sort(key=lambda e: (e["t0"], e["t1"]))
    for i, e in enumerate(events):
        if e["t1"] <= e["t0"] + 0.01:
            nxt = events[i + 1]["t0"] if i + 1 < len(events) else e["t0"] + 1.0
            e["t1"] = _round3(max(e["t0"] + 0.05, min(nxt, e["t0"] + 2.0)))
    return events


def json3_word_stream(events):
    """把 json3 events 的 words 摊平成 (flat_tokens, flat_words, word_dur)。

    word_dur 取下一词起点（封顶 1.5s、下限 0.03s），与原型 audit_align 口径
    一致；仅用于粗筛 ds/de，不用于写盘。
    """
    flat_tokens, flat_words = [], []
    for e in events:
        for w in e.get("words") or []:
            flat_tokens.append(w["w"])
            flat_words.append(w)
    wd = []
    for i in range(len(flat_words)):
        if i + 1 < len(flat_words):
            dd = flat_words[i + 1]["t"] - flat_words[i]["t"]
        else:
            dd = 0.3
        wd.append(max(0.03, min(dd, 1.5)))
    return flat_tokens, flat_words, wd


# ---------------------------------------------------------------- 字幕读取

def cues_from_ass(path: str, track: str = TRACK_EN) -> list:
    """读 ASS 英文轨为规范 cue 列表（idx 从 1 开始，按盘中顺序）。

    同时统计是否存在中文轨；配对与写盘由 apply 阶段严格校验。
    """
    _lines, events = ac.read_ass_raw(path)
    en = [e for e in events if style_to_track(e.get("style", "")) == track]
    cues = []
    for i, e in enumerate(en, 1):
        raw_text = e["parts"][9] if len(e.get("parts", [])) > 9 else ""
        text = ac.clean_text(raw_text)
        cues.append({
            "idx": i,
            "start": _round3(e["start"]),
            "end": _round3(e["end"]),
            "text": text,
            "text_key": text_key(text),
            "style": e.get("style", ""),
            "line_no": e.get("line_no"),
        })
    return cues


def _srt_raw_blocks(path: str):
    """行级读取 SRT：返回 (lines_keepends, blocks, bom, nl)。

    blocks: [{'seq','time_line_no','start','end','text'}]，seq 从 1 开始按文件顺序。
    """
    _raw, text, bom, nl = _read_raw(path)
    lines = text.splitlines(keepends=True)
    plain = [ln.rstrip("\r\n") for ln in lines]
    blocks = []
    for i, line in enumerate(plain):
        if "-->" not in line:
            continue
        try:
            a, b = [x.strip() for x in line.split("-->", 1)]
            st, en = ac.ts_to_sec(a), ac.ts_to_sec(b)
        except ValueError:
            continue
        j = i + 1
        text_lines = []
        while j < len(plain) and plain[j].strip() != "":
            text_lines.append(plain[j])
            j += 1
        blocks.append({
            "seq": len(blocks) + 1,
            "time_line_no": i,
            "start": _round3(st),
            "end": _round3(en),
            "text": "\n".join(text_lines).strip(),
        })
    return lines, blocks, bom, nl


def cues_from_srt(path: str) -> list:
    _lines, blocks, _bom, _nl = _srt_raw_blocks(path)
    cues = []
    for b in blocks:
        text = " ".join(b["text"].split())
        cues.append({
            "idx": b["seq"],
            "start": b["start"],
            "end": b["end"],
            "text": text,
            "text_key": text_key(text),
        })
    return cues


def load_cues(path: str, track: str = TRACK_EN) -> list:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".ass", ".ssa"):
        return cues_from_ass(path, track)
    if ext == ".srt":
        return cues_from_srt(path)
    raise ValueError("不支持的字幕类型：%s" % path)


# ---------------------------------------------------------------- J1 筛疑

def analyze_rows(cues, events, flags_cfg=None) -> list:
    """J1：逐条计算 json3 粗筛指标与疑点原因。只筛不改。

    ds/de 口径（与原型 audit_align/candidates2 一致，实测能复现 100 行筛疑）：
      把 json3 词流和字幕词流按文本对齐（SequenceMatcher），取一条字幕
      命中的首个/末个 json3 词的**插值词时间**，算
        ds = 字幕.start - 首词.t
        de = 字幕.end - (末词.t + 词时长)
    再次强调：ds/de 只用来筛「这一行可能错位」，不作为修正后的时间。
    """
    cfg = dict(DEFAULT_FLAGS)
    cfg.update(flags_cfg or {})
    flat_j, jwords, jwd = json3_word_stream(events)
    # 字幕词流 & 归属行
    flat_s, s_owner = [], []
    for pos, c in enumerate(cues):
        for w in ac.words_of(c.get("text", "")):
            flat_s.append(w)
            s_owner.append(pos)
    hits = {}
    if flat_j and flat_s:
        sm = difflib.SequenceMatcher(None, flat_j, flat_s, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag != "equal":
                continue
            for k in range(j2 - j1):
                pos = s_owner[j1 + k]
                hits.setdefault(pos, []).append(i1 + k)

    rows = []
    for pos, c in enumerate(cues):
        start, end = float(c["start"]), float(c["end"])
        dur = end - start
        nchar = len(c.get("text", ""))
        # 与原型口径一致：按空白切词（含标点 token）算 wps，专抓被塞进过短时段的长句
        nw = len(str(c.get("text", "")).split())
        cps = (nchar / dur) if dur > 0 else 999.0
        wps = (nw / dur) if dur > 0 else 999.0
        h = hits.get(pos, [])
        js = je = ds = de = None
        if h:
            first_w, last_w = jwords[min(h)], jwords[max(h)]
            js = first_w["t"]
            je = last_w["t"] + jwd[max(h)]
            ds = start - js
            de = end - je
        mid_start = any(e["t0"] + 0.05 < start < e["t1"] - 0.05 for e in events)
        mid_end = any(e["t0"] + 0.05 < end < e["t1"] - 0.05 for e in events)
        reasons = []
        if dur <= cfg["squeeze_dur"] and nchar >= cfg["squeeze_chars"]:
            reasons.append("squeezed")
        if cps >= cfg["cps"]:
            reasons.append("high_cps")
        if ds is not None and ds <= cfg["early"]:
            reasons.append("early")
        if ds is not None and ds >= cfg["late"]:
            reasons.append("late")
        if dur >= cfg["long_dur"]:
            reasons.append("long")
        if nw >= cfg.get("wps_words", 5) and wps >= cfg.get("wps", 6.5):
            reasons.append("wps")
        rows.append({
            "idx": c["idx"],
            "start": _round3(start),
            "end": _round3(end),
            "dur": _round3(dur),
            "text": c.get("text", ""),
            "text_key": c.get("text_key", text_key(c.get("text", ""))),
            "nchar": nchar,
            "words": nw,
            "cps": round(cps, 1),
            "wps": round(wps, 1),
            "js": _round3(js) if js is not None else None,
            "je": _round3(je) if je is not None else None,
            "ds": _round3(ds) if ds is not None else None,
            "de": _round3(de) if de is not None else None,
            "matched_words": len(h),
            "mid_start": bool(mid_start),
            "mid_end": bool(mid_end),
            "reasons": reasons,
            "flagged": bool(reasons),
        })
    return rows


def build_regions(rows, cues=None, region_cfg=None) -> list:
    """J2：把疑点行按行距/时间距聚成 region，前后 pad 1 行 + 1.5s。

    `rows` 与 `cues` 均按 idx 升序、idx 从 1 连续。`cues` 省略时用 rows 自身。
    """
    cfg = dict(DEFAULT_REGION)
    cfg.update(region_cfg or {})
    src = cues if cues is not None else rows
    n = len(src)
    flagged = [r for r in rows if r.get("reasons")]
    raw_regions = []
    for r in flagged:
        if raw_regions:
            last = raw_regions[-1]
            row_gap = r["idx"] - last["last_idx"] - 1
            time_gap = float(r["start"]) - float(last["end"])
            if row_gap <= cfg["merge_rows"] or time_gap <= cfg["merge_sec"]:
                last["last_idx"] = r["idx"]
                last["end"] = max(last["end"], r["end"])
                last["flag_idxs"].append(r["idx"])
                for why in r["reasons"]:
                    if why not in last["reasons"]:
                        last["reasons"].append(why)
                continue
        raw_regions.append({
            "first_idx": r["idx"], "last_idx": r["idx"],
            "start": r["start"], "end": r["end"],
            "flag_idxs": [r["idx"]], "reasons": list(r["reasons"]),
        })

    regions = []
    for g in raw_regions:
        a = max(1, g["first_idx"] - int(cfg["pad_rows"]))
        b = min(n, g["last_idx"] + int(cfg["pad_rows"]))
        ws = max(0.0, float(src[a - 1]["start"]) - float(cfg["pad_sec"]))
        we = float(src[b - 1]["end"]) + float(cfg["pad_sec"])
        g2 = dict(g)
        g2.update({
            "pad_first": a, "pad_last": b,
            "w_start": _round3(ws), "w_end": _round3(we),
            "w_dur": _round3(we - ws),
        })
        # padding 后若与上一段重叠/贴住，直接并段，避免重复 ASR 与边界截断
        if regions and g2["w_start"] <= regions[-1]["w_end"] + 0.05:
            prev = regions[-1]
            prev["last_idx"] = max(prev["last_idx"], g2["last_idx"])
            prev["end"] = max(prev["end"], g2["end"])
            prev["pad_last"] = max(prev["pad_last"], g2["pad_last"])
            prev["w_end"] = max(prev["w_end"], g2["w_end"])
            prev["w_dur"] = _round3(prev["w_end"] - prev["w_start"])
            for i in g2["flag_idxs"]:
                if i not in prev["flag_idxs"]:
                    prev["flag_idxs"].append(i)
            for why in g2["reasons"]:
                if why not in prev["reasons"]:
                    prev["reasons"].append(why)
        else:
            regions.append(g2)
    for i, g in enumerate(regions):
        g["id"] = "R%02d" % i
        g["flag_idxs"] = sorted(g["flag_idxs"])
    return regions


def plan_jobs(regions, max_chunk=None) -> list:
    """把 region 窗口切成 <= max_chunk 秒的切片任务。"""
    mc = float(max_chunk if max_chunk is not None else DEFAULT_REGION["max_chunk"])
    jobs = []
    for g in regions:
        ws, we = float(g["w_start"]), float(g["w_end"])
        pieces = []
        p = ws
        while p < we - 0.05:
            q = min(we, p + mc)
            pieces.append((_round3(p), _round3(q)))
            p = q
        for k, (a, b) in enumerate(pieces):
            jid = g["id"] if len(pieces) == 1 else "%s_%d" % (g["id"], k + 1)
            jobs.append({
                "id": jid, "kind": "region", "region_id": g["id"],
                "start": a, "end": b, "dur": _round3(b - a),
            })
    return jobs


def plan_gap_jobs(cues, regions, gap_cfg=None, duration=None) -> list:
    """为 region 边缘的大空档生成补探窗口（抓切片边界漏句/错位行）。

    规则：region 窗口与紧邻的下一条/上一条字幕之间空档 >= gap_min 时，切一段
    `[w_end - pad, min(next.end + pad, w_start_of_window + max_span)]`；
    这正是 3-Car Garage 里 R29 窗口停在 1354.5 漏掉 #633/缺句后，G13 补跑
    1354.2–1362.5 才把问题抓出来的那一步。
    """
    cfg = dict(DEFAULT_GAP)
    cfg.update(gap_cfg or {})
    pad = float(cfg["pad"])
    out = []
    for g in regions:
        pf, pl = g["pad_first"], g["pad_last"]
        ws, we = float(g["w_start"]), float(g["w_end"])
        # 下一侧
        if pl < len(cues):
            nxt = cues[pl]  # pad_last 的下一条（0-based）
            if float(nxt["start"]) - we >= float(cfg["gap_min"]):
                a = max(0.0, we - pad)
                b = min(float(nxt["end"]) + pad, a + float(cfg["max_span"]))
                if duration is not None:
                    b = min(b, float(duration))
                if b - a >= 0.5:
                    out.append({"id": "G%02d" % (len(out) + 1), "kind": "gap",
                                "region_id": g["id"], "start": _round3(a),
                                "end": _round3(b), "dur": _round3(b - a)})
        # 上一侧
        if pf > 1:
            prv = cues[pf - 2]
            if ws - float(prv["end"]) >= float(cfg["gap_min"]):
                b = ws + pad
                a = max(0.0, float(prv["start"]) - pad, b - float(cfg["max_span"]))
                if duration is not None:
                    b = min(b, float(duration))
                if b - a >= 0.5:
                    out.append({"id": "G%02d" % (len(out) + 1), "kind": "gap",
                                "region_id": g["id"], "start": _round3(a),
                                "end": _round3(b), "dur": _round3(b - a)})
    # 去重：高度重叠的间隙窗口保留更长的那个（保留先出现的编号）
    merged = []
    for j in out:
        dup = None
        for m in merged:
            ov = min(j["end"], m["end"]) - max(j["start"], m["start"])
            if ov >= 0.7 * min(j["dur"], m["dur"]):
                dup = m
                break
        if dup is None:
            merged.append(j)
        elif j["dur"] > dup["dur"]:
            dup.update({"start": j["start"], "end": j["end"], "dur": j["dur"]})
    for i, j in enumerate(merged):
        j["id"] = "G%02d" % (i + 1)
    return merged


def plan_gap_jobs_post(old_cues, new_cues, fixes, gap_cfg=None) -> list:
    """J5a 改完时间后的「暴露空档」补探窗口。

    改时间常会把原本贴在一起的字幕分开，露出 1.5s+ 空档（例如 #632 收紧到
    1354.26、#633 移到 1355.16–1356.80 后，1356.8–1359.8 空档里藏着
    “He's gonna do it soon.”）。对「相邻字幕空档 >=1.5s 且至少一侧刚被改过
    / 空档比原来扩大 >=0.8s」生成窗口 [prev.end - pad, next.start + pad]。
    这些窗口需要再切一次 ASR，然后重跑 propose 才能发现缺句。
    """
    cfg = dict(DEFAULT_GAP)
    cfg.update(gap_cfg or {})
    gap_min = float(cfg.get("post_gap_min", 1.5))
    pad = float(cfg["pad"])
    max_span = float(cfg["max_span"])
    touched = {int(f["idx"]) for f in fixes}
    old_map = {c["idx"]: c for c in old_cues}
    out = []
    for i in range(len(new_cues) - 1):
        a, b = new_cues[i], new_cues[i + 1]
        gap = float(b["start"]) - float(a["end"])
        if gap < gap_min:
            continue
        oa, ob = old_map.get(a["idx"]), old_map.get(b["idx"])
        old_gap = (float(ob["start"]) - float(oa["end"])) if (oa and ob) else gap
        if a["idx"] not in touched and b["idx"] not in touched and gap - old_gap < 0.8:
            continue
        ws = max(0.0, float(a["end"]) - pad)
        we = min(float(b["start"]) + pad, ws + max_span)
        if we - ws < 0.5:
            continue
        out.append({"id": "P%02d" % (len(out) + 1), "kind": "post_gap",
                    "after_idx": a["idx"], "before_idx": b["idx"],
                    "start": _round3(ws), "end": _round3(we),
                    "dur": _round3(we - ws), "gap": _round3(gap)})
    # 去重（相邻窗口可能重叠）
    merged = []
    for j in out:
        if merged and j["start"] <= merged[-1]["end"] - 0.2:
            merged[-1]["end"] = max(merged[-1]["end"], j["end"])
            merged[-1]["dur"] = _round3(merged[-1]["end"] - merged[-1]["start"])
        else:
            merged.append(j)
    for i, j in enumerate(merged):
        j["id"] = "P%02d" % (i + 1)
    return merged


# ---------------------------------------------------------------- J3 结果处理

def normalize_asr_tokens(items) -> list:
    """把多来源 ASR 词级条目规整、去重、按时间排序。

    items: [{'start','end','text'} 或 {'t0','t1','text'}]
    重叠切片会在边界产生重复词：同一词时间几乎相同（<80ms）时只留一条；
    一个词完全被另一条同时段条目包含且文本相同也去掉。
    """
    toks = []
    for it in items or []:
        txt = " ".join(str(it.get("text", "")).split())
        if not txt:
            continue
        s = it.get("start", it.get("t0"))
        e = it.get("end", it.get("t1"))
        if s is None or e is None:
            continue
        s, e = float(s), float(e)
        if e < s:
            s, e = e, s
        toks.append({"start": _round3(s), "end": _round3(e), "text": txt})
    toks.sort(key=lambda x: (x["start"], x["end"], x["text"]))
    out = []
    for t in toks:
        key = text_key(t["text"])
        dup = False
        for p in out[-6:]:
            if text_key(p["text"]) != key:
                continue
            if abs(p["start"] - t["start"]) < 0.08 and abs(p["end"] - t["end"]) < 0.12:
                dup = True
                break
            if p["start"] <= t["start"] + 0.01 and p["end"] >= t["end"] - 0.01:
                dup = True
                break
        if not dup:
            out.append(t)
    return out


def _tidy_asr_text(words) -> str:
    txt = " ".join(w.strip() for w in words if w.strip())
    txt = re.sub(r"\s+([,.!?;:])", r"\1", txt)
    txt = re.sub(r"\s+(['’]s|['’]t|['’]re|['’]ve|['’]ll|['’]d|['’]m)\b", r"\1", txt,
                 flags=re.I)
    return txt.strip()


def _sim_word(a, b):
    """词相似度：口径同原型 local_match.py（去撇号相等=1，前缀≥0.85，否则比例）。"""
    if a == b:
        return 1.0
    if a.replace("'", "") == b.replace("'", ""):
        return 1.0
    if len(a) >= 3 and len(b) >= 3 and (a.startswith(b) or b.startswith(a)) \
            and abs(len(a) - len(b)) <= 3:
        return 0.85
    return difflib.SequenceMatcher(None, a, b).ratio()


def _dp_align_words(sa, sb):
    """局部 DP 词对齐（同原型 local_match.dp_align）。返回 ([(i,j)], score)。"""
    n, m = len(sa), len(sb)
    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    bt = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0] = -1.0 * i
        bt[i][0] = 2
    for j in range(1, m + 1):
        dp[0][j] = -1.0 * j
        bt[0][j] = 3
    for i in range(1, n + 1):
        ai = sa[i - 1]
        for j in range(1, m + 1):
            sim = _sim_word(ai, sb[j - 1])
            sc = 3.0 if sim >= 0.999 else (1.6 if sim >= 0.72 else (0.7 if sim >= 0.55 else -2.5))
            best = dp[i - 1][j - 1] + sc
            b = 1
            v = dp[i - 1][j] - 1.0
            if v > best:
                best, b = v, 2
            v = dp[i][j - 1] - 1.0
            if v > best:
                best, b = v, 3
            dp[i][j] = best
            bt[i][j] = b
    i, j = n, m
    pairs = []
    while i > 0 or j > 0:
        if i == 0:
            b = 3
        elif j == 0:
            b = 2
        else:
            b = bt[i][j]
        if b == 1:
            if _sim_word(sa[i - 1], sb[j - 1]) >= 0.55:
                pairs.append((i - 1, j - 1))
            i -= 1
            j -= 1
        elif b == 2:
            i -= 1
        else:
            j -= 1
    return pairs[::-1], dp[n][m]


def _expand_word_tokens(tokens):
    """把 ASR 词级/短语级 token 展开成逐词 token（多词 token 按时间均分）。"""
    out = []
    for t in tokens or []:
        ws = ac.words_of(t.get("text", ""))
        if not ws:
            continue
        s, e = float(t["start"]), float(t["end"])
        n = len(ws)
        if n == 1:
            out.append({"w": ws[0], "start": s, "end": max(e, s + 0.01), "text": t["text"]})
        else:
            step = max(e - s, 0.01) / n
            for k, w in enumerate(ws):
                out.append({"w": w, "start": _round3(s + k * step),
                            "end": _round3(s + (k + 1) * step), "text": w})
    out.sort(key=lambda x: (x["start"], x["end"]))
    return out


def match_cues_to_asr(cues, tokens, min_coverage=None, match_cfg=None) -> list:
    """对每条字幕行做局部 DP 词匹配（移植自原型 local_match.py）。

    只在该行**旧时间 ±margin 秒**的 ASR 窗口里找词，避免把别行的重复词
    误锚过来；行首/行尾漏词优先借窗口内相邻 ASR 词，否则按 0.22s/词外推。
    返回逐行结果：matched / coverage / new_start / new_end / confidence。
    只做匹配与建议，不改任何文件；覆盖率不足的行 matched=False，留给人工。
    """
    mc = float(min_coverage if min_coverage is not None
               else DEFAULT_MATCH["min_coverage"])
    cfg = dict(DEFAULT_MATCH)
    cfg.update(match_cfg or {})
    margin = float(cfg["margin"])
    extrap = float(cfg["extrap_word"])
    high_cov = float(cfg["high_coverage"])
    words = _expand_word_tokens(tokens)
    if not words:
        return [{"idx": c["idx"], "matched": False, "coverage": 0.0,
                 "confidence": "none"} for c in cues]
    starts = [w["start"] for w in words]
    ends = [w["end"] for w in words]

    out = []
    for c in cues:
        ts = ac.words_of(c.get("text_key") or c.get("text", ""))
        n = len(ts)
        base = {"idx": c["idx"], "coverage": 0.0, "n_words": n, "matched_words": 0}
        if not n:
            base.update({"matched": False, "confidence": "none"})
            out.append(base)
            continue
        lo = float(c["start"]) - margin
        hi = float(c["end"]) + margin
        j0 = bisect.bisect_left(ends, lo)
        j1 = bisect.bisect_right(starts, hi)
        if j1 <= j0:
            base.update({"matched": False, "confidence": "none"})
            out.append(base)
            continue
        win = words[j0:j1]
        sb = [w["w"] for w in win]
        pairs, score = _dp_align_words(ts, sb)
        cov = len(pairs) / float(n)
        base["coverage"] = round(cov, 3)
        if not pairs or cov < mc:
            base.update({"matched": False, "confidence": "none",
                         "matched_words": len(pairs)})
            out.append(base)
            continue
        first_i, first_j = pairs[0]
        last_i, last_j = pairs[-1]
        gi0, gi1 = j0 + first_j, j0 + last_j
        a = words[gi0]["start"]
        b = max(words[j0 + j]["end"] for _, j in pairs)
        # 零宽末词 / 首尾漏词外推（与 local_match.match_line 同口径）
        if b <= a + 0.02 and gi1 + 1 < len(words) and words[gi1 + 1]["start"] <= hi:
            b = min(words[gi1 + 1]["start"], a + 0.6)
        lead = first_i
        if lead > 0:
            k = lead
            q = gi0 - 1
            ext = None
            while k > 0 and q >= j0 and words[q]["start"] >= lo:
                ext = words[q]["start"]
                k -= 1
                q -= 1
            if k == 0 and ext is not None:
                a = min(a, ext)
            else:
                a = a - extrap * lead
        tail = n - 1 - last_i
        if tail > 0:
            k = tail
            q = gi1 + 1
            ext = None
            while k > 0 and q < j1 and words[q]["start"] <= hi:
                ext = words[q]["end"]
                k -= 1
                q += 1
            if k == 0 and ext is not None:
                b = max(b, ext)
            else:
                b = b + extrap * tail
        a = max(0.0, a)
        b = max(b, a + 0.05)
        boundary_ok = (first_i <= 1) and (last_i >= n - 2)
        boundary_exact = (first_i == 0) and (last_i == n - 1)
        exact_ratio = sum(1 for i, j in pairs
                          if _sim_word(ts[i], sb[j]) >= 0.999) / float(len(pairs))
        old_dur = float(c["end"]) - float(c["start"])
        new_dur = b - a
        dur_ratio = (new_dur / old_dur) if old_dur > 0.02 else 0.0
        max_delta = max(abs(a - float(c["start"])), abs(b - float(c["end"])))
        r_lo, r_hi = cfg["high_dur_ratio"]
        dur_ok = 0.15 <= new_dur <= max(12.0, 1.5 * n + 4.0)
        # high 档只用于**无人值守自动写盘**，故意收得很紧：
        # 必须逐词精确、首尾都锚到、位移 <= high_max_delta、时长比合理且
        # 不压到相邻旧字幕；任何大位移/缺词/近似匹配都降到 low 交人工复核。
        by_idx = {x["idx"]: x for x in cues}
        prev_c = by_idx.get(int(c["idx"]) - 1)
        next_c = by_idx.get(int(c["idx"]) + 1)
        overlap_neighbor = ((prev_c is not None and a < float(prev_c["end"]) - 0.05)
                            or (next_c is not None and b > float(next_c["start"]) + 0.05))
        if (cov >= high_cov and boundary_exact and n >= 2
                and exact_ratio >= float(cfg["high_exact"])
                and max_delta <= float(cfg["high_max_delta"])
                and float(r_lo) <= dur_ratio <= float(r_hi)
                and dur_ok and not overlap_neighbor):
            conf = "high"
        else:
            conf = "low"
        base.update({
            "matched": True,
            "matched_words": len(pairs),
            "new_start": _round3(a),
            "new_end": _round3(b),
            "confidence": conf,
            "score": round(float(score), 2),
            "exact_ratio": round(exact_ratio, 3),
            "old_dur": _round3(old_dur),
            "new_dur": _round3(new_dur),
            "max_delta": _round3(max_delta),
            "first_word": ts[0],
            "last_word": ts[-1],
            "asr_first": win[first_j]["text"],
            "asr_last": win[last_j]["text"],
            "boundary_ok": bool(boundary_ok),
        })
        out.append(base)
    return out


def detect_gaps(cues, tokens, gap_cfg=None) -> list:
    """从 ASR 词级结果里找出「落在字幕空档里、没有对应字幕行」的语音段。

    只是候选（gaps），需要人工确认/补译文后才能插入；绝不自动当缺句写盘。
    """
    cfg = dict(DEFAULT_GAP)
    cfg.update(gap_cfg or {})
    min_words = int(cfg["min_words"])
    min_dur = float(cfg["min_dur"])
    pause = float(cfg["pause"])
    cues_sorted = sorted(cues, key=lambda c: float(c["start"]))

    def _overlaps_any(t):
        for c in cues_sorted:
            if float(c["end"]) + 0.02 > t["start"] and float(c["start"]) - 0.02 < t["end"]:
                return c
        return None

    # 按 ASR 词序组成 run：停顿 > pause 或中间夹着字幕行就断开
    runs, cur = [], []
    for t in tokens:
        if _overlaps_any(t) is not None:
            if cur:
                runs.append(cur)
                cur = []
            continue
        if cur:
            last = cur[-1]
            between_cue = any(float(last["end"]) - 0.01 < float(c["start"]) < t["start"] + 0.01
                              for c in cues_sorted)
            if t["start"] - float(last["end"]) > pause or between_cue:
                runs.append(cur)
                cur = []
        cur.append(t)
    if cur:
        runs.append(cur)

    out = []
    for run in runs:
        ws, we = float(run[0]["start"]), float(run[-1]["end"])
        words = []
        for t in run:
            words.extend(ac.words_of(t["text"]))
        if len(words) < min_words or (we - ws) < min_dur:
            continue
        # run 内不能压着任何字幕
        if any(float(c["end"]) > ws + 0.01 and float(c["start"]) < we - 0.01
               for c in cues_sorted):
            continue
        before_idx, after_idx = 0, len(cues_sorted) + 1
        for c in cues_sorted:
            if float(c["end"]) <= ws + 0.05:
                before_idx = c["idx"]
            if float(c["start"]) >= we - 0.05:
                after_idx = c["idx"]
                break
        if before_idx > 0 and after_idx <= len(cues_sorted):
            if after_idx != before_idx + 1:
                continue
        # 如果这段话与紧邻字幕文本高度重合，多半是已有行被错位/重复识别，不报缺句
        adj_words = set()
        for c in cues_sorted:
            if c["idx"] in (before_idx, after_idx):
                adj_words.update(ac.words_of(c.get("text_key") or c.get("text", "")))
        if words and adj_words:
            overlap = sum(1 for w in words if w in adj_words) / float(len(set(words)))
            if overlap >= 0.8:
                continue
        out.append({
            "id": "gap_%02d" % (len(out) + 1),
            "start": _round3(ws),
            "end": _round3(we),
            "asr_en": _tidy_asr_text([t["text"] for t in run]),
            "words": len(words),
            "before_idx": before_idx,
            "after_idx": after_idx,
            "proposed_zh": "",
            "status": "pending",
        })
    # 合并重叠切片造成的重复 gap：时间重叠 >50% 且文本相似保留较长者
    merged = []
    for g in out:
        hit = None
        for m in merged:
            ov = min(g["end"], m["end"]) - max(g["start"], m["start"])
            if ov > 0.5 * min(g["end"] - g["start"], m["end"] - m["start"]):
                hit = m
                break
        if hit is None:
            merged.append(g)
        else:
            if g["end"] - g["start"] > hit["end"] - hit["start"]:
                g["id"] = hit["id"]
                merged[merged.index(hit)] = g
    for i, g in enumerate(merged):
        g["id"] = "gap_%02d" % (i + 1)
    return merged


# ---------------------------------------------------------------- J4 提案

def finalize_proposals(cues, proposals, match_cfg=None):
    """把 ASR 提案整理成可写 fixes，并做重叠/时长保护。

    proposals: [{'idx','new_start','new_end','coverage','confidence',...}]
    返回 (fixes, rejected)。fixes 里每条带 old_start/old_end/text_key/text；
    与旧时间差小于 min_change 的不提案；会造成重叠或过短的不硬写，进 rejected。
    """
    cfg = dict(DEFAULT_MATCH)
    cfg.update(match_cfg or {})
    min_gap = float(cfg["min_gap"])
    min_dur = float(cfg["min_dur"])
    max_adjust = float(cfg["max_adjust"])
    min_change = float(cfg["min_change"])
    by_idx = {c["idx"]: (i, c) for i, c in enumerate(cues)}
    cand = {}
    for p in proposals:
        idx = p.get("idx")
        if idx in by_idx and p.get("matched", True):
            cand[idx] = p
    old_times = {c["idx"]: (float(c["start"]), float(c["end"])) for c in cues}
    # times 始终跟踪「已采纳的 high」；low 候选只与 high 后的盘面比，不互相污染
    times = dict(old_times)

    fixes, rejected = [], []

    def _eval(c, p):
        i, _ = by_idx[c["idx"]]
        idx = c["idx"]
        ns, ne = float(p["new_start"]), float(p["new_end"])
        orig_ns, orig_ne = ns, ne
        if i > 0:
            nidx = cues[i - 1]["idx"]
            prev_time = times[nidx] if nidx in cand and cand[nidx].get("confidence") == "high" \
                and times[nidx] != old_times[nidx] else old_times[nidx]
            prev_end = prev_time[1]
            if ns < prev_end + min_gap:
                ns = prev_end + min_gap
        if i + 1 < len(cues):
            nidx = cues[i + 1]["idx"]
            next_time = times[nidx] if nidx in cand and cand[nidx].get("confidence") == "high" \
                and times[nidx] != old_times[nidx] else old_times[nidx]
            next_start = next_time[0]
            if ne > next_start - min_gap:
                ne = next_start - min_gap
        reason = None
        if abs(ns - orig_ns) > max_adjust or abs(ne - orig_ne) > max_adjust:
            reason = "overlap_conflict"
        elif ne - ns < min_dur:
            reason = "too_short_after_conflict"
        return ns, ne, orig_ns, orig_ne, reason

    def _emit(c, p, ns, ne, orig_ns, orig_ne):
        idx = c["idx"]
        ns, ne = _round3(ns), _round3(ne)
        if max(abs(ns - float(c["start"])), abs(ne - float(c["end"]))) < min_change:
            return
        fixes.append({
            "idx": idx,
            "old_start": _round3(c["start"]),
            "old_end": _round3(c["end"]),
            "new_start": ns,
            "new_end": ne,
            "text": c.get("text", ""),
            "text_key": c.get("text_key", text_key(c.get("text", ""))),
            "confidence": p.get("confidence", "low"),
            "coverage": p.get("coverage"),
            "exact_ratio": p.get("exact_ratio"),
            "max_delta": p.get("max_delta"),
            "delta_s": _round3(ns - float(c["start"])),
            "region": p.get("region"),
            "status": "candidate",
            "adjusted": bool(abs(ns - orig_ns) > 1e-6 or abs(ne - orig_ne) > 1e-6),
        })

    # 第一轮：high 先结算，更新 times，后结算的 high 会看到前面 high 的新边界
    high_idxs = sorted([idx for idx, p in cand.items()
                        if p.get("confidence") == "high"],
                       key=lambda x: int(x))
    for idx in high_idxs:
        c = by_idx[idx][1]
        p = cand[idx]
        ns, ne, ons, one, reason = _eval(c, p)
        if reason:
            rejected.append({"idx": idx, "text": c.get("text", ""),
                             "old_start": _round3(c["start"]), "old_end": _round3(c["end"]),
                             "new_start": _round3(ons), "new_end": _round3(one),
                             "confidence": "high", "reason": reason})
            continue
        times[idx] = (float(_round3(ns)), float(_round3(ne)))
        _emit(c, p, ns, ne, ons, one)

    # 第二轮：low 仅与「high 结算后的盘面」比较，互不牵连
    low_idxs = sorted([idx for idx, p in cand.items()
                       if p.get("confidence") != "high"],
                      key=lambda x: int(x))
    for idx in low_idxs:
        c = by_idx[idx][1]
        p = cand[idx]
        ns, ne, ons, one, reason = _eval(c, p)
        if reason:
            # low 冲突不丢弃：保留 ASR 原始锚定时间并标记冲突，复核时可连同
            # 相邻行一起改；单独选中会被 apply 的 _check_local_selection 拦下。
            rec = {
                "idx": idx,
                "old_start": _round3(c["start"]),
                "old_end": _round3(c["end"]),
                "new_start": _round3(ons),
                "new_end": _round3(one),
                "text": c.get("text", ""),
                "text_key": c.get("text_key", text_key(c.get("text", ""))),
                "confidence": p.get("confidence", "low"),
                "coverage": p.get("coverage"),
                "exact_ratio": p.get("exact_ratio"),
                "max_delta": p.get("max_delta"),
                "delta_s": _round3(ons - float(c["start"])),
                "region": p.get("region"),
                "status": "candidate",
                "conflict": reason,
                "adjusted": False,
            }
            if max(abs(rec["new_start"] - float(c["start"])),
                   abs(rec["new_end"] - float(c["end"]))) >= min_change:
                fixes.append(rec)
            rejected.append({"idx": idx, "text": c.get("text", ""),
                             "old_start": _round3(c["start"]), "old_end": _round3(c["end"]),
                             "new_start": _round3(ons), "new_end": _round3(one),
                             "confidence": p.get("confidence", "low"),
                             "reason": reason, "kept_as_conflict": True})
            continue
        _emit(c, p, ns, ne, ons, one)

    fixes.sort(key=lambda x: x["idx"])
    return fixes, rejected


def merge_random_proposals(existing: dict, new_items) -> None:
    """按 idx 合并多次匹配结果：优先 high / 覆盖率高 / 词数多。"""
    for p in new_items:
        if not p.get("matched"):
            continue
        idx = p["idx"]
        old = existing.get(idx)
        if old is None:
            existing[idx] = p
            continue
        rank = lambda x: (x.get("confidence") == "high",
                          float(x.get("coverage") or 0),
                          len(ac.words_of(x.get("text", ""))))
        # 新提案没有 text 时也能比；以 coverage 为主
        if (p.get("confidence") == "high" and old.get("confidence") != "high") or \
           (p.get("confidence") == old.get("confidence")
                and float(p.get("coverage") or 0) > float(old.get("coverage") or 0)):
            existing[idx] = p


# ---------------------------------------------------------------- 写盘：逐条改时间

def _ass_en_zh_events(lines, events, track=TRACK_EN):
    en = [e for e in events if style_to_track(e.get("style", "")) == track]
    zh = [e for e in events if style_to_track(e.get("style", "")) == TRACK_ZH]
    return en, zh


def _find_zh_pair(e, zh_events, used):
    es, ee = round(e["start"] * 100), round(e["end"] * 100)
    cands = []
    for z in zh_events:
        if z["line_no"] in used:
            continue
        if round(z["start"] * 100) == es and round(z["end"] * 100) == ee:
            cands.append(z)
    if not cands:
        return None
    cands.sort(key=lambda z: abs(z["line_no"] - e["line_no"]))
    used.add(cands[0]["line_no"])
    return cands[0]


def _check_local_selection(cues, selected_fixes, min_gap, min_dur):
    """在内存里套用 fixes，检查被改行不产生重叠/过短。返回 (ok, problems)。"""
    times = [(float(c["start"]), float(c["end"])) for c in cues]
    touched = set()
    idx_to_pos = {c["idx"]: i for i, c in enumerate(cues)}
    for f in selected_fixes:
        i = idx_to_pos[f["idx"]]
        times[i] = (float(f["new_start"]), float(f["new_end"]))
        touched.add(i)
    problems = []
    for i in sorted(touched):
        s, e = times[i]
        if e - s < min_dur - 1e-6:
            problems.append("第 %d 条时长 %.3f s < %.2f s" % (cues[i]["idx"], e - s, min_dur))
        if i > 0:
            gap = s - times[i - 1][1]
            if gap < -1e-6:
                problems.append("第 %d 条与上一条重叠 %.3f s" % (cues[i]["idx"], -gap))
            elif gap < min_gap - 1e-6:
                problems.append("第 %d 条与上一条间隙 %.3f s < %.2f s"
                                % (cues[i]["idx"], gap, min_gap))
        if i + 1 < len(times):
            gap = times[i + 1][0] - e
            if gap < -1e-6:
                problems.append("第 %d 条与下一条重叠 %.3f s" % (cues[i]["idx"], -gap))
            elif gap < min_gap - 1e-6:
                problems.append("第 %d 条与下一条间隙 %.3f s < %.2f s"
                                % (cues[i]["idx"], gap, min_gap))
    return (not problems), problems


def apply_local_fixes(ass_path=None, srt_path=None, fixes=None, write=False,
                      tag="local", track=TRACK_EN, min_gap=None, min_dur=None,
                      work_dir=None, batch_id=None, log=True):
    """按 fixes 逐条改时间（只动时间字段，文本/样式原样）。

    默认 dry-run；`write=True` 才落盘，自动备份、记 log/backups、使凭据失效。
    返回统计 dict；校验不过直接抛 SystemExit（不写半截）。
    """
    cfg = dict(DEFAULT_MATCH)
    min_gap = float(cfg["min_gap"] if min_gap is None else min_gap)
    min_dur = float(cfg["min_dur"] if min_dur is None else min_dur)
    fixes = sorted(fixes or [], key=lambda f: f["idx"])
    if not fixes:
        return {"written": False, "n_fixes": 0, "files": [], "changes": []}
    if not ass_path and not srt_path:
        raise SystemExit("apply_local_fixes 需要 --sub（ASS 或 SRT）")

    # 规范 cue 序列：ASS 英文轨优先，否则 SRT
    canon_path = ass_path if (ass_path and os.path.splitext(ass_path)[1].lower()
                              in (".ass", ".ssa")) else srt_path
    cues = load_cues(canon_path, track)
    if not cues:
        raise SystemExit("没读到字幕行：%s" % canon_path)

    # 乐观锁：当前盘面必须与 fixes 里的 old_* / text_key 一致
    idx_to_cue = {c["idx"]: c for c in cues}
    for f in fixes:
        c = idx_to_cue.get(f.get("idx"))
        if c is None:
            raise SystemExit("fix #%s 不存在（当前字幕共 %d 条）" % (f.get("idx"), len(cues)))
        if abs(c["start"] - float(f.get("old_start", c["start"]))) > 0.021 or \
           abs(c["end"] - float(f.get("old_end", c["end"]))) > 0.021:
            raise SystemExit("fix #%s 旧时间与当前盘面不符（盘面 %.3f-%.3f，fix %.3f-%.3f）："
                             "字幕已被改过，请重跑 audit/propose 或核对 fixes.json"
                             % (f["idx"], c["start"], c["end"],
                                float(f.get("old_start", 0)), float(f.get("old_end", 0))))
        if f.get("text_key") and c.get("text_key") != f["text_key"]:
            raise SystemExit("fix #%s 文本指纹与当前盘面不符，拒绝按旧索引改时间" % f["idx"])
        if float(f["new_end"]) <= float(f["new_start"]) + 1e-9:
            raise SystemExit("fix #%s 新时间无效：%.3f-%.3f"
                             % (f["idx"], f["new_start"], f["new_end"]))

    ok, problems = _check_local_selection(cues, fixes, min_gap, min_dur)
    if not ok:
        raise SystemExit("时间轴校验失败，拒绝写盘：\n  " + "\n  ".join(problems))

    # 若有 ASS + SRT，先确认两边 cue 数/文本顺序一致，避免只改一边造成错位
    ass_en = ass_zh = None
    srt_blocks = None
    if ass_path:
        _al, ass_events = ac.read_ass_raw(ass_path)
        ass_en, ass_zh = _ass_en_zh_events(None, ass_events, track)
        if len(ass_en) != len(cues):
            raise SystemExit("ASS 英文轨条数 %d 与规范条数 %d 不一致" % (len(ass_en), len(cues)))
    if srt_path:
        _sl, srt_blocks, _sbom, _snl = _srt_raw_blocks(srt_path)
        if len(srt_blocks) != len(cues):
            raise SystemExit("SRT 条数 %d 与 ASS 英文轨 %d 不一致，拒绝写盘"
                             % (len(srt_blocks), len(cues)))
        for b, c in zip(srt_blocks, cues):
            bkey = text_key(b["text"])
            if bkey and c.get("text_key") and bkey != c["text_key"]:
                raise SystemExit("SRT 第 %d 条文本与 ASS 英文轨不一致，拒绝改时间（防错位）"
                                 % c["idx"])

    max_shift = max(max(abs(float(f["new_start"]) - float(f["old_start"])),
                        abs(float(f["new_end"]) - float(f["old_end"])))
                    for f in fixes)
    changes = [{
        "idx": f["idx"], "old_start": f["old_start"], "old_end": f["old_end"],
        "new_start": f["new_start"], "new_end": f["new_end"],
        "shift_start": _round3(float(f["new_start"]) - float(f["old_start"])),
        "shift_end": _round3(float(f["new_end"]) - float(f["old_end"])),
        "confidence": f.get("confidence"),
    } for f in fixes]

    for f in fixes:
        print("  #%-5d %8.2f-%8.2f -> %8.2f-%8.2f (%+.2f/%+.2f) %s"
              % (f["idx"], f["old_start"], f["old_end"],
                 f["new_start"], f["new_end"],
                 f["new_start"] - f["old_start"],
                 f["new_end"] - f["old_end"],
                 f.get("confidence") or ""))
    if not write:
        print("  [dry-run] 共 %d 条，max_shift %.3f s；加 --write 生效"
              % (len(fixes), max_shift))
        return {"written": False, "n_fixes": len(fixes), "max_shift": _round3(max_shift),
                "files": [], "changes": changes, "problems": []}

    work_dir = os.path.abspath(work_dir or ".subtitle-polish")
    batch_id = batch_id or datetime.now().strftime("%Y%m%d_%H%M%S")
    written, backups = [], {}
    fix_by_idx = {f["idx"]: f for f in fixes}

    try:
        if ass_path:
            lines_k, text, bom, nl = _read_raw(ass_path)
            lines = text.splitlines(keepends=True)
            if len(lines) != len(ac.read_ass_raw(ass_path)[0]):
                raise SystemExit("ASS 行级读取不一致：%s" % ass_path)
            used_zh = set()
            for pos, e in enumerate(ass_en):
                idx = pos + 1
                if idx not in fix_by_idx:
                    continue
                f = fix_by_idx[idx]
                parts = e["parts"][:]
                parts[1] = seconds_to_ass(float(f["new_start"]))
                parts[2] = seconds_to_ass(float(f["new_end"]))
                ln = e["line_no"]
                ending = lines[ln][len(lines[ln].rstrip("\r\n")):] or nl
                lines[ln] = "Dialogue:" + ",".join(parts) + ending
                if ass_zh:
                    z = _find_zh_pair(e, ass_zh, used_zh)
                    if z is None:
                        raise SystemExit("ASS 第 %d 条英文行找不到同时间的中文配对行" % idx)
                    zp = z["parts"][:]
                    zp[1] = parts[1]
                    zp[2] = parts[2]
                    zln = z["line_no"]
                    zending = lines[zln][len(lines[zln].rstrip("\r\n")):] or nl
                    lines[zln] = "Dialogue:" + ",".join(zp) + zending
            new_text = "".join(lines)
            written.append(("ass", ass_path, new_text, bom))
        if srt_path:
            lines_k, text, bom, nl = _read_raw(srt_path)
            lines = text.splitlines(keepends=True)
            if len(srt_blocks) != len(cues):
                raise SystemExit("SRT 块数不一致：%s" % srt_path)
            for f in fixes:
                b = srt_blocks[f["idx"] - 1]
                ln = b["time_line_no"]
                ending = lines[ln][len(lines[ln].rstrip("\r\n")):] or nl
                lines[ln] = "%s --> %s%s" % (seconds_to_srt(float(f["new_start"])),
                                             seconds_to_srt(float(f["new_end"])), ending)
            write_text = "".join(lines)
            written.append(("srt", srt_path, write_text, bom))
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        raise SystemExit("准备写盘内容失败：%s: %s" % (type(e).__name__, e))

    _commit_writes(written, backups, tag, batch_id)

    # 记账：log/backups/凭据失效；失败则全部还原
    try:
        for kind, path, _t, _b in written:
            plog_entry = {
                "batch_id": batch_id, "action": "retime_local", "file": path,
                "srt_id": 0, "track": "*", "old_text": "", "new_text": "",
                "fixes": changes, "n_fixes": len(fixes),
                "max_shift": _round3(max_shift), "n_events": len(cues),
                "backup": backups[path],
                "category": "时间轴", "reason": "local_align",
            }
            from . import log as plog
            plog.append_raw(work_dir, plog_entry)
            plog.record_backup(work_dir, path, backups[path], batch_id, "retime_local")
            from . import credential as cred
            cred.touch_patch(path, max_shift, len(cues))
    except Exception as e:  # noqa: BLE001
        for kind, path, _t, _b in written:
            if os.path.exists(backups[path]):
                shutil.copy2(backups[path], path)
        raise SystemExit("记账失败（%s），已从备份还原" % e)

    print("  [write] %d 条 → %s（batch=%s）"
          % (len(fixes), ", ".join(os.path.basename(p) for _k, p, _t, _b in written), batch_id))
    return {"written": True, "n_fixes": len(fixes), "max_shift": _round3(max_shift),
            "files": [p for _k, p, _t, _b in written],
            "backups": backups, "batch_id": batch_id, "changes": changes,
            "changes_count": len(changes)}


def _commit_writes(written, backups, tag, batch_id):
    """先全部写备份，再逐个原子替换；失败时回滚已写的文件。"""
    swapped = []
    try:
        for kind, path, text, bom in written:
            bak = "%s.%s.%s.bak" % (path, tag, batch_id)
            if not os.path.exists(bak):
                shutil.copy2(path, bak)
            backups[path] = bak
        for kind, path, text, bom in written:
            _write_text_atomic(path, text, bom)
            swapped.append(path)
    except Exception as e:  # noqa: BLE001
        for path in swapped:
            if path in backups and os.path.exists(backups[path]):
                try:
                    shutil.copy2(backups[path], path)
                except OSError:
                    pass
        raise SystemExit("写盘失败（%s），已还原：%s" % (e, written))


# ---------------------------------------------------------------- 写盘：补缺句（独立批次）

def _leading_tags(text: str) -> str:
    m = re.match(r"^((?:\{[^}]*\})+)\s*", text or "")
    return m.group(1) if m else ""


def _ass_template_line(parts, start_s, end_s, text, nl):
    p = list(parts)
    while len(p) < 10:
        p.append("")
    p[1] = start_s
    p[2] = end_s
    p[9] = text
    return "Dialogue:" + ",".join(p[:10]) + nl


def apply_gap_fills(gaps=None, ass_path=None, srt_path=None, write=False,
                    tag="gapfill", track=TRACK_EN, min_gap=None, min_dur=None,
                    work_dir=None, batch_id=None, allow_missing_zh=False):
    """把已确认的缺句作为独立批次插入 ASS 双语对 + SRT，并重编号 SRT。

    - 每条必须带非空 `asr_en` 与 `proposed_zh`（草稿译文已由 agent/用户确认）；
    - 必须能放进当前时间轴空档：不压邻行、与前后行保持 min_gap；
    - ASS 需已有英文/中文轨道样式；SRT 重编号；
    - 默认 dry-run；写盘记账 action=insert_local_cue，独立备份可回滚。
    """
    cfg = dict(DEFAULT_MATCH)
    min_gap = float(cfg["min_gap"] if min_gap is None else min_gap)
    min_dur = float(cfg["min_dur"] if min_dur is None else min_dur)
    gaps = sorted(gaps or [], key=lambda g: (float(g["start"]), float(g["end"])))
    if not gaps:
        return {"written": False, "n_inserted": 0, "files": [], "gaps": []}
    if not ass_path and not srt_path:
        raise SystemExit("apply_gap_fills 需要 --sub（ASS 或 SRT）")

    canon_path = ass_path if (ass_path and os.path.splitext(ass_path)[1].lower()
                              in (".ass", ".ssa")) else srt_path
    cues = load_cues(canon_path, track)
    cue_by_idx = {c["idx"]: c for c in cues}

    # 逐条校验
    clean = []
    for g in gaps:
        en = " ".join(str(g.get("asr_en") or "").split())
        zh = " ".join(str(g.get("proposed_zh") or "").split())
        gid = g.get("id") or "?"
        if not en:
            raise SystemExit("gap %s 缺少 asr_en，拒绝插入" % gid)
        if not zh and not allow_missing_zh:
            raise SystemExit("gap %s 缺少 proposed_zh（草稿译文），拒绝插入；"
                             "请先补上译文并确认" % gid)
        s, e = float(g["start"]), float(g["end"])
        if e - s < min_dur:
            raise SystemExit("gap %s 时长 %.3f s < %.2f s" % (gid, e - s, min_dur))
        before_idx = int(g.get("before_idx") or 0)
        after_idx = int(g.get("after_idx") or (before_idx + 1))
        if before_idx == 0:
            if cues and s + min_gap > float(cues[0]["start"]):
                raise SystemExit("gap %s 插在首条之前但与首条重叠/过近" % gid)
        else:
            prev = cue_by_idx.get(before_idx)
            if prev is None:
                raise SystemExit("gap %s before_idx=%s 不存在" % (gid, before_idx))
            if s < float(prev["end"]) + min_gap - 1e-6:
                raise SystemExit("gap %s 起点 %.3f 距上一句 #%d 终点 %.3f 不足 %.2f s"
                                 % (gid, s, before_idx, float(prev["end"]), min_gap))
        if after_idx <= len(cues):
            nxt = cue_by_idx.get(after_idx)
            if nxt is None or after_idx != before_idx + 1:
                raise SystemExit("gap %s 锚点不连续：before=%s after=%s"
                                 % (gid, before_idx, after_idx))
            if e > float(nxt["start"]) - min_gap + 1e-6:
                raise SystemExit("gap %s 终点 %.3f 距下一句 #%d 起点 %.3f 不足 %.2f s"
                                 % (gid, e, after_idx, float(nxt["start"]), min_gap))
        clean.append({
            "id": gid, "start": _round3(s), "end": _round3(e),
            "asr_en": en, "proposed_zh": zh,
            "before_idx": before_idx, "after_idx": after_idx,
        })
    # 同批 gap 互相不能重叠/过近；同锚点按时间升序
    for a, b in zip(clean, clean[1:]):
        if b["start"] < a["end"] + min_gap - 1e-6:
            raise SystemExit("gap %s 与 %s 时间重叠或过近，拒绝本批插入" % (a["id"], b["id"]))

    # 预估新序号（仅用于预览）
    for g in clean:
        shift = sum(1 for x in clean
                    if x is not g and (x["start"], x["id"]) < (g["start"], g["id"]))
        g["new_idx_preview"] = g["before_idx"] + 1 + shift

    print("  将插入 %d 条缺句：" % len(clean))
    for g in clean:
        print("    [%s] #%d 之后 %.3f-%.3f  EN: %s  ZH: %s"
              % (g["id"], g["before_idx"], g["start"], g["end"],
                 g["asr_en"][:60], g["proposed_zh"][:40]))
    if not write:
        print("  [dry-run] 加 --write 生效（独立 insert_local_cue 批次，可单独回滚）")
        return {"written": False, "n_inserted": len(clean), "gaps": clean, "files": []}

    work_dir = os.path.abspath(work_dir or ".subtitle-polish")
    batch_id = batch_id or datetime.now().strftime("%Y%m%d_%H%M%S")
    written, backups = [], {}
    try:
        if ass_path:
            _raw, text, bom, nl = _read_raw(ass_path)
            lines, events = ac.read_ass_raw(ass_path)
            raw_lines = text.splitlines(keepends=True)
            en_ev, zh_ev = _ass_en_zh_events(lines, events, track)
            if not en_ev:
                raise SystemExit("ASS 里没有 %s 轨道，不能插双语对" % track)
            if not zh_ev:
                raise SystemExit("ASS 里没有 %s 轨道，不能插双语对（缺中文样式）" % TRACK_ZH)
            # 每个 cue 的配对 ZH 行
            used = set()
            cue_zh = {}
            for i, e in enumerate(en_ev, 1):
                cue_zh[i] = _find_zh_pair(e, zh_ev, used)
            # 同锚点按时间升序；不同锚点按行号从后往前插
            by_anchor = {}
            for g in clean:
                by_anchor.setdefault(g["before_idx"], []).append(g)
            inserts = {}  # line_no -> [new Dialogue lines]
            for anchor, gs in by_anchor.items():
                gs = sorted(gs, key=lambda x: x["start"])
                if anchor == 0:
                    first_line = min([e["line_no"] for e in en_ev]
                                     + [e["line_no"] for e in zh_ev])
                    pos_line = first_line - 1
                    ten = en_ev[0]["parts"]
                    tzh = (cue_zh.get(1) or zh_ev[0])["parts"]
                else:
                    en_e = en_ev[anchor - 1]
                    zh_e = cue_zh.get(anchor)
                    if zh_e is None:
                        raise SystemExit("ASS 第 %d 条缺中文配对行，无法以其为模板插行" % anchor)
                    pos_line = max(en_e["line_no"], zh_e["line_no"])
                    ten = en_e["parts"]
                    tzh = zh_e["parts"]
                en_tags = _leading_tags(ten[9] if len(ten) > 9 else "")
                zh_tags = _leading_tags(tzh[9] if len(tzh) > 9 else "")
                new_lines = []
                for g in gs:
                    ss = seconds_to_ass(g["start"])
                    ee = seconds_to_ass(g["end"])
                    new_lines.append(_ass_template_line(ten, ss, ee, en_tags + g["asr_en"], nl))
                    new_lines.append(_ass_template_line(tzh, ss, ee, zh_tags + g["proposed_zh"], nl))
                inserts.setdefault(pos_line, []).extend(new_lines)
            # 顺序构建：插入到 line_no 之后（anchor=0 用 -1 表示插在首条 Dialogue 前）
            out_lines = []
            if -1 in inserts:
                out_lines.extend(inserts[-1])
            for i, ln in enumerate(raw_lines):
                out_lines.append(ln)
                if i in inserts:
                    out_lines.extend(inserts[i])
            new_ass = "".join(out_lines)
            written.append(("ass", ass_path, new_ass, bom))
        if srt_path:
            _raw, text, bom, nl = _read_raw(srt_path)
            raw_lines = text.splitlines(keepends=True)
            _sl, blocks, _sbom, _snl = _srt_raw_blocks(srt_path)
            if len(blocks) != len(cues) and ass_path:
                raise SystemExit("SRT 条数 %d 与 ASS 英文轨 %d 不一致，拒绝插行"
                                 % (len(blocks), len(cues)))
            by_anchor = {}
            for g in clean:
                by_anchor.setdefault(g["before_idx"], []).append(g)
            # 构建新的块序列：先在内存里逐块输出
            pieces = []  # 每块 (start,end,text)
            for b in blocks:
                pieces.append({"start": b["start"], "end": b["end"], "text": b["text"]})
            # 从后往前插入，避免序号变化影响位置
            for anchor in sorted(by_anchor, reverse=True):
                gs = sorted(by_anchor[anchor], key=lambda x: x["start"])
                ins = [{"start": g["start"], "end": g["end"], "text": g["asr_en"],
                        "gap_id": g["id"]} for g in gs]
                pieces[anchor:anchor] = ins
            out = []
            for i, p in enumerate(pieces, 1):
                txt = p["text"].replace("\r\n", "\n").replace("\r", "\n")
                txt = txt.replace("\n", nl).rstrip("\r\n")
                out.append("%d%s%s --> %s%s%s%s" % (
                    i, nl, seconds_to_srt(p["start"]), seconds_to_srt(p["end"]), nl, txt, nl + nl))
            new_srt = "".join(out).rstrip("\r\n") + nl
            written.append(("srt", srt_path, new_srt, bom))
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        raise SystemExit("准备补行内容失败：%s: %s" % (type(e).__name__, e))

    _commit_writes(written, backups, tag, batch_id)
    try:
        from . import log as plog
        from . import credential as cred
        for kind, path, _t, _b in written:
            total_cues = len(cues) + len(clean)
            plog.append_raw(work_dir, {
                "batch_id": batch_id, "action": "insert_local_cue", "file": path,
                "srt_id": 0, "track": "*", "old_text": "", "new_text": "",
                "gaps": clean, "n_inserted": len(clean), "n_events": total_cues,
                "max_shift": 0.0, "backup": backups[path],
                "category": "时间轴", "reason": "local_align fill-gaps",
            })
            plog.record_backup(work_dir, path, backups[path], batch_id, "insert_local_cue")
            cred.touch_patch(path, 0.0, total_cues)
    except Exception as e:  # noqa: BLE001
        for kind, path, _t, _b in written:
            if os.path.exists(backups[path]):
                shutil.copy2(backups[path], path)
        raise SystemExit("记账失败（%s），已从备份还原" % e)

    print("  [write] 已插入 %d 条 → %s（batch=%s）"
          % (len(clean), ", ".join(os.path.basename(p) for _k, p, _t, _b in written), batch_id))
    return {"written": True, "n_inserted": len(clean), "gaps": clean,
            "files": [p for _k, p, _t, _b in written], "backups": backups,
            "batch_id": batch_id}


# ---------------------------------------------------------------- 校验

def verify_files(ass_path=None, srt_path=None, snapshot=None, track=TRACK_EN,
                 min_gap=None, min_dur=None, media=None) -> dict:
    """J6 结构校验：条数/文本不变、双语成对、ASS↔SRT 一致、无重叠、凭据状态。"""
    cfg = dict(DEFAULT_MATCH)
    min_gap = float(cfg["min_gap"] if min_gap is None else min_gap)
    min_dur = float(cfg["min_dur"] if min_dur is None else min_dur)
    checks, failures = [], []

    def _add(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok and detail:
            failures.append("%s：%s" % (name, detail))

    canon = ass_path if (ass_path and os.path.splitext(ass_path)[1].lower()
                         in (".ass", ".ssa")) else srt_path
    cues = load_cues(canon, track) if canon else []
    _add("可读到字幕", bool(cues), "0 条" if not cues else "%d 条" % len(cues))

    if cues:
        bad_dur = [c["idx"] for c in cues if c["end"] - c["start"] < min_dur - 1e-6]
        _add("单条时长", not bad_dur, "过短 %s" % bad_dur[:10] if bad_dur else "")
        overlaps, tight = [], []
        for a, b in zip(cues, cues[1:]):
            gap = b["start"] - a["end"]
            if gap < -1e-6:
                overlaps.append((a["idx"], b["idx"], round(gap, 3)))
            elif gap < min_gap - 1e-6:
                tight.append((a["idx"], b["idx"], round(gap, 3)))
        _add("无重叠", not overlaps, str(overlaps[:6]) if overlaps else "")
        _add("最小间隙", not tight, "过近 %s" % tight[:6] if tight else "")

    # 文本不变（允许中间插入缺句：原 cue 文本序列应是当前序列的子序列）
    inserted = 0
    if snapshot is not None:
        old_keys = [c.get("text_key", text_key(c.get("text", ""))) for c in snapshot]
        new_keys = [c.get("text_key", text_key(c.get("text", ""))) for c in cues]
        it = iter(new_keys)
        matched = sum(1 for k in old_keys if any(x == k for x in it))
        inserted = len(new_keys) - len(old_keys)
        _add("原字幕文本未改", matched == len(old_keys),
             "仅按序匹配 %d/%d" % (matched, len(old_keys)) if matched != len(old_keys) else "")
        _add("条数未意外变化", inserted >= 0 and len(new_keys) >= len(old_keys),
             "旧 %d → 新 %d" % (len(old_keys), len(new_keys)))

    # ASS 双语成对
    if ass_path:
        _l, events = ac.read_ass_raw(ass_path)
        en, zh = _ass_en_zh_events(None, events, track)
        if zh:
            used = set()
            unpaired = []
            for i, e in enumerate(en, 1):
                if _find_zh_pair(e, zh, used) is None:
                    unpaired.append(i)
            _add("ASS 英中成对", len(en) == len(zh) and not unpaired,
                 "EN %d / ZH %d，未配对 %s" % (len(en), len(zh), unpaired[:8]))
        else:
            _add("ASS 中文轨", False, "缺少中文轨（仅检查英文轨）")

    # ASS↔SRT 一致
    if ass_path and srt_path:
        _sl, blocks, _sbom, _snl = _srt_raw_blocks(srt_path)
        if len(blocks) != len(cues):
            _add("ASS↔SRT 条数一致", False, "SRT %d / ASS-EN %d" % (len(blocks), len(cues)))
        else:
            bad = []
            for b, c in zip(blocks, cues):
                if abs(b["start"] - c["start"]) > 0.011 or abs(b["end"] - c["end"]) > 0.011:
                    bad.append(c["idx"])
            _add("ASS↔SRT 时间一致", not bad, "不一致 %s" % bad[:8] if bad else "")

    cred_res = None
    if canon:
        from . import credential as cred
        try:
            cred_res = cred.check(canon, media=media)
        except Exception as e:  # noqa: BLE001
            cred_res = {"verdict": 3, "reasons": ["凭据检查失败：%s" % e]}
    return {
        "ok": not failures and bool(cues),
        "checks": checks,
        "failures": failures,
        "cues": len(cues),
        "inserted": inserted,
        "credential": None if cred_res is None else {
            "verdict": cred_res.get("verdict"),
            "reasons": cred_res.get("reasons"),
            "notes": cred_res.get("notes"),
        },
    }


# ---------------------------------------------------------------- 工作目录

def write_json(path: str, obj) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_json_", dir=os.path.dirname(os.path.abspath(path)) or ".")
    try:
        os.close(fd)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return path


def read_json(path: str, default=None):
    if not path or not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)