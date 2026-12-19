#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""local_align.py — 对轴模式 → 局部精修子流程（json3 导引，J0→J6）。

子命令：
  audit       J0–J2：读字幕 + json3，规则筛疑、合并 region、规划切片与间隙窗口（不需音频/模型）
  slice       J3：按 jobs 切 wav，调用 Qwen 环境里的 qwen_asr_slice.py 产出词级 ASR
  propose     J4：把 ASR 词级时间与字幕行匹配，产出 fixes.json（待确认）+ gaps.json + review.md
  apply       J5a：逐条改时间（默认 dry-run；--write 才写盘，独立 retime_local 批次）
  fill-gaps   J5b：补缺句（独立 insert_local_cue 批次；默认 dry-run；可逐条/整批/自动补）
  verify      J6：结构校验（条数/文本不变、双语成对、ASS↔SRT 一致、无重叠）+ 凭据状态

硬门：
  * `apply --auto` 只写 `confidence=high` 的时间提案；低置信一律留人工。
  * 缺句默认只报告。只有用户明确要求「无人值守全自动审校 / 无监管自动审校」时，
    才允许调用 `fill-gaps --auto-fill-gaps --write`；禁止在普通流程里默认开启。
  * 模型路径/解释器全部参数化（--qwen-python / --asr-model / --aligner-model 或
    环境变量），本脚本不内置个人目录。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from lib import align_core as ac  # noqa: E402
from lib import align_device as ad  # noqa: E402
from lib import credential as cred  # noqa: E402
from lib import local_align as la  # noqa: E402
from lib.ass_srt_pair import TRACK_EN, TRACK_ZH  # noqa: E402


# ---------------------------------------------------------------- 通用

def _sibling_srt(sub_path: str) -> str:
    if not sub_path:
        return ""
    stem, ext = os.path.splitext(sub_path)
    if ext.lower() == ".srt":
        return sub_path
    cand = stem + ".srt"
    return cand if os.path.exists(cand) else ""


def _resolve_run_dir(args) -> str:
    run_dir = getattr(args, "run_dir", "") or ""
    if not run_dir:
        work_dir = getattr(args, "work_dir", "") or ".subtitle-polish"
        run_dir = os.path.join(work_dir, "local-align")
    return os.path.abspath(run_dir)


def _load_meta(run_dir: str) -> dict:
    meta = la.read_json(os.path.join(run_dir, "meta.json"))
    if not meta:
        raise SystemExit("找不到 %s/meta.json，请先跑 audit" % run_dir)
    return meta


def _targets(args, meta=None, allow_no_srt=False):
    """解析 (sub, srt)：CLI 优先，其次 meta；ASS 旁有同名 .srt 且未禁用时自动同步。"""
    meta = meta or {}
    sub_arg = str(getattr(args, "sub", "") or "").strip()
    sub_candidate = sub_arg or str(meta.get("sub") or "").strip()
    sub = os.path.abspath(sub_candidate) if sub_candidate else ""
    if not sub or not os.path.exists(sub):
        raise SystemExit("字幕不存在：%s（用 --sub 指定，或先跑 audit）" % (sub or sub_candidate))
    no_sync = bool(getattr(args, "no_srt_sync", False))
    srt_arg = str(getattr(args, "srt", "") or "").strip()
    srt = os.path.abspath(srt_arg) if srt_arg else ""
    if srt and not os.path.exists(srt):
        raise SystemExit("SRT 不存在：%s" % srt)
    if not srt and not no_sync:
        cand = meta.get("srt") or ""
        if cand and os.path.exists(cand):
            srt = os.path.abspath(cand)
        else:
            sib = _sibling_srt(sub)
            if sib:
                srt = os.path.abspath(sib)
    if os.path.splitext(sub)[1].lower() == ".srt":
        # sub 本身就是 SRT：规范轨即 SRT，没有 ASS 目标
        return None, sub
    return sub, (srt or None)


def _atomic_write_json(path, obj):
    return la.write_json(path, obj)


# ---------------------------------------------------------------- audit

def cmd_audit(args):
    run_dir = _resolve_run_dir(args)
    sub = os.path.abspath(args.sub)
    if not os.path.exists(sub):
        raise SystemExit("字幕不存在：%s" % sub)
    json3 = os.path.abspath(args.json3)
    if not os.path.exists(json3):
        raise SystemExit("json3 不存在：%s" % json3)
    srt = os.path.abspath(args.srt) if getattr(args, "srt", "") else ""
    if not srt and not getattr(args, "no_srt_sync", False):
        sib = _sibling_srt(sub)
        if sib:
            srt = os.path.abspath(sib)
    if srt and not os.path.exists(srt):
        raise SystemExit("SRT 不存在：%s" % srt)

    cues = la.load_cues(sub, args.track)
    if not cues:
        raise SystemExit("字幕里没有读到 %s 轨的行：%s" % (args.track, sub))
    events = la.load_json3(json3)

    flags_cfg = dict(la.DEFAULT_FLAGS)
    for k, v in (("squeeze_dur", args.squeeze_dur), ("squeeze_chars", args.squeeze_chars),
                 ("cps", args.high_cps), ("early", args.early), ("late", args.late),
                 ("long_dur", args.long_dur), ("wps", args.wps),
                 ("wps_words", args.wps_words)):
        if v is not None:
            flags_cfg[k] = v
    region_cfg = dict(la.DEFAULT_REGION)
    if args.max_chunk is not None:
        region_cfg["max_chunk"] = args.max_chunk

    duration = None
    if getattr(args, "media", ""):
        media = os.path.abspath(args.media)
        if not os.path.exists(media):
            raise SystemExit("片源不存在：%s" % media)
        try:
            duration = ac.wav_duration(media)
        except Exception:
            duration = cred.probe_duration(media)
    rows = la.analyze_rows(cues, events, flags_cfg)
    regions = la.build_regions(rows, cues, region_cfg)
    jobs = la.plan_jobs(regions, region_cfg["max_chunk"])
    gap_jobs = [] if args.no_gap_jobs else la.plan_gap_jobs(cues, regions, duration=duration)

    flagged = [r for r in rows if r["flagged"]]
    reason_counts = {}
    for r in flagged:
        for why in r["reasons"]:
            reason_counts[why] = reason_counts.get(why, 0) + 1

    os.makedirs(run_dir, exist_ok=True)
    meta = {
        "version": 1, "stage": "audit", "generated_at": la._now(),
        "sub": sub, "srt": srt or None, "json3": json3, "track": args.track,
        "media_duration": duration,
        "counts": {
            "cues": len(cues), "json3_events": len(events), "flagged": len(flagged),
            "regions": len(regions), "jobs": len(jobs), "gap_jobs": len(gap_jobs),
            "job_seconds": round(sum(j["dur"] for j in jobs), 1),
            "gap_job_seconds": round(sum(j["dur"] for j in gap_jobs), 1),
        },
        "reason_counts": reason_counts,
        "thresholds": {"flags": flags_cfg, "region": {
            k: region_cfg[k] for k in ("merge_rows", "merge_sec", "pad_rows",
                                       "pad_sec", "max_chunk")}},
        "gap_thresholds": dict(la.DEFAULT_GAP),
        "srt_autodetected": bool(srt and not getattr(args, "srt", "")),
    }
    _atomic_write_json(os.path.join(run_dir, "meta.json"), meta)
    _atomic_write_json(os.path.join(run_dir, "cues.json"),
                       {"meta": {"sub": sub, "srt": srt or None, "track": args.track},
                        "cues": cues})
    _atomic_write_json(os.path.join(run_dir, "rows.json"), rows)
    _atomic_write_json(os.path.join(run_dir, "regions.json"), regions)
    _atomic_write_json(os.path.join(run_dir, "jobs.json"), jobs)
    _atomic_write_json(os.path.join(run_dir, "gap_jobs.json"), gap_jobs)
    _atomic_write_json(os.path.join(run_dir, "audit.json"), {
        "generated_at": meta["generated_at"],
        "counts": meta["counts"], "reason_counts": reason_counts,
        "flagged_rows": [{k: r[k] for k in ("idx", "start", "end", "dur", "cps",
                                             "ds", "de", "reasons", "text")}
                         for r in flagged],
        "regions": regions, "jobs": jobs, "gap_jobs": gap_jobs,
    })

    print("J0–J2 audit 完成：%s" % run_dir)
    print("  字幕 %d 条 / json3 events %d 个 / 筛出疑点 %d 条 %s"
          % (len(cues), len(events), len(flagged), reason_counts))
    print("  region %d 个，切片任务 %d 段共 %.1f s；间隙补探 %d 段共 %.1f s"
          % (len(regions), len(jobs), meta["counts"]["job_seconds"],
             len(gap_jobs), meta["counts"]["gap_job_seconds"]))
    for g in regions:
        print("    %s  #%d-#%d  %.2f-%.2f (%.1fs)  flags=%s"
              % (g["id"], g["pad_first"], g["pad_last"], g["w_start"], g["w_end"],
                 g["w_dur"], ",".join(g["reasons"])))
    for gj in gap_jobs:
        print("    %s  gap窗口 %.2f-%.2f (%.1fs)" % (gj["id"], gj["start"], gj["end"], gj["dur"]))
    print("下一步：python scripts/local_align.py slice --run-dir \"%s\" ...（需要音频+Qwen 环境）"
          % run_dir)
    return 0


# ---------------------------------------------------------------- slice

def _load_jobs(run_dir, which):
    reg = la.read_json(os.path.join(run_dir, "jobs.json"), []) or []
    gap = la.read_json(os.path.join(run_dir, "gap_jobs.json"), []) or []
    post = la.read_json(os.path.join(run_dir, "gap_jobs_post.json"), []) or []
    if which == "region":
        return list(reg)
    if which == "gap":
        return list(gap)
    if which == "post":
        return list(post)
    # which == all：region + 初始间隙，不重复时间窗口（post 单独按需跑）
    jobs = list(reg)
    for g in gap:
        dup = any(min(g["end"], j["end"]) - max(g["start"], j["start"])
                  >= 0.8 * min(g["dur"], j["dur"]) for j in jobs)
        if not dup:
            jobs.append(g)
    return jobs


def _job_key(j):
    return (str(j["id"]), round(float(j["start"]), 2), round(float(j["end"]), 2))


def _merge_asr_records(records):
    """按时间排序输出；id 重复时保留后到的（但调用方已按 id 合并）。"""
    return sorted(records, key=lambda r: (float(r["w_start"]), float(r["w_end"]), str(r["id"])))


def cmd_slice(args):
    run_dir = _resolve_run_dir(args)
    meta = _load_meta(run_dir)
    which = args.which
    jobs = _load_jobs(run_dir, which)
    if not jobs:
        print("没有切片任务（which=%s）；不需要跑 ASR。" % which)
        return 0

    qwen_py = ad.find_qwen_python(args.qwen_python)
    if not qwen_py:
        raise SystemExit("找不到 Qwen 解释器。请用 --qwen-python 指定带 CUDA + qwen_asr 的 "
                         "python.exe，或设置 QWEN_PYTHON / WHISPERX_HOME。")
    asr_model = args.asr_model or os.environ.get("QWEN_ASR_MODEL", "")
    aligner_model = args.aligner_model or os.environ.get("QWEN_ALIGNER_MODEL", "")
    if not asr_model or not aligner_model:
        raise SystemExit("缺少模型路径：--asr-model 与 --aligner-model（或环境变量 "
                         "QWEN_ASR_MODEL / QWEN_ALIGNER_MODEL），本流程不内置个人路径。")
    for label, p in (("asr-model", asr_model), ("aligner-model", aligner_model)):
        if not os.path.exists(p):
            raise SystemExit("%s 不存在：%s" % (label, p))

    # 设备硬门（在主环境先探一次，清楚打印设备；worker 内也会再验）
    dev = ad.require_cuda(qwen_py, allow_cpu=args.allow_cpu,
                          purpose="局部切片 ASR + 强制对齐", require_qwen=True)
    print(ad.fmt_line(dev))

    audio_arg = args.audio or ""
    if not audio_arg and args.media:
        media = os.path.abspath(args.media)
        if not os.path.exists(media):
            raise SystemExit("片源不存在：%s" % media)
        wav_dir = os.path.join(run_dir, "audio")
        os.makedirs(wav_dir, exist_ok=True)
        print("抽 16k 单声道 wav：%s" % media)
        audio_arg = ac.media_to_wav(media, wav_dir, 16000)
    if not audio_arg:
        raise SystemExit("需要 --audio（已抽好的 16k wav）或 --media（视频/音频片源）")
    audio_arg = os.path.abspath(audio_arg)
    if not os.path.exists(audio_arg):
        raise SystemExit("音频不存在：%s" % audio_arg)
    audio_stat = {"path": audio_arg, "size": os.path.getsize(audio_arg),
                  "mtime": int(os.path.getmtime(audio_arg))}

    cache_dir = os.path.join(run_dir, "asr_cache")
    os.makedirs(cache_dir, exist_ok=True)
    out_path = os.path.join(run_dir, "asr_slices.json")
    existing = la.read_json(out_path, []) or []
    by_id = {str(r.get("id")): r for r in existing if r.get("id")}
    cache_meta_extra = {"audio": audio_stat, "asr_model": os.path.abspath(asr_model),
                        "aligner_model": os.path.abspath(aligner_model),
                        "language": args.language, "chunk": float(args.chunk)}

    def _cache_ok(rec, job):
        if not rec:
            return False
        cpath = os.path.join(cache_dir, str(job["id"]) + ".json")
        cm = la.read_json(cpath, {}) or {}
        if not cm:
            return False
        oldj = cm.get("job") or {}
        if _job_key(oldj) != _job_key(job):
            return False
        cmx = cm.get("meta") or {}
        return (cmx.get("audio") == cache_meta_extra["audio"]
                and cmx.get("asr_model") == cache_meta_extra["asr_model"]
                and cmx.get("aligner_model") == cache_meta_extra["aligner_model"]
                and cmx.get("language") == cache_meta_extra["language"]
                and float(cm.get("chunk", 0)) == cache_meta_extra["chunk"])

    todo = []
    for j in jobs:
        if args.no_cache:
            todo.append(j)
            continue
        if str(j["id"]) in by_id and _cache_ok(by_id[str(j["id"])], j):
            continue
        todo.append(j)
    if not todo:
        print("全部 %d 个切片命中缓存，无需调用 ASR（--no-cache 可强制重跑）" % len(jobs))
        return 0

    worker = os.path.join(SCRIPTS_DIR, "qwen_asr_slice.py")
    tmp_jobs = os.path.join(run_dir, "_jobs_todo.json")
    _atomic_write_json(tmp_jobs, todo)
    out_new = os.path.join(run_dir, "asr_slices_partial.json")
    if os.path.exists(out_new) and args.no_cache:
        os.remove(out_new)
    cmd = [qwen_py, worker, "--audio", audio_arg, "--jobs", tmp_jobs,
           "--out", out_new, "--asr-model", asr_model,
           "--aligner-model", aligner_model, "--language", args.language,
           "--chunk", str(args.chunk)]
    if args.context:
        cmd += ["--context", args.context]
    if args.allow_cpu:
        cmd += ["--allow-cpu"]
    print("调用 worker：%d 个切片，%s" % (len(todo), os.path.basename(worker)))
    rc = subprocess.run(cmd).returncode
    partial = la.read_json(out_new, []) or []
    if rc != 0:
        # 已跑完的切片结果仍然收进缓存，方便断点续跑
        for rec in partial:
            by_id[str(rec["id"])] = rec
        if partial:
            _atomic_write_json(out_path, _merge_asr_records(list(by_id.values())))
            print("worker 退出码 %d，已保存完成的 %d 个切片结果到 %s，重跑会续跑剩余切片"
                  % (rc, len(partial), out_path))
        raise SystemExit(rc)

    for rec in partial:
        rid = str(rec["id"])
        by_id[rid] = rec
        job = next((j for j in jobs if str(j["id"]) == rid), None)
        if job is not None:
            _atomic_write_json(os.path.join(cache_dir, rid + ".json"), {
                "job": job, "chunk": float(args.chunk),
                "meta": cache_meta_extra, "rec": rec,
            })
    # 只保留“当前 jobs + 之前已有但不在 jobs 的合法缓存记录”会越攒越多；
    # 以 jobs 顺序为主，额外保留有 id 的旧记录（例如单独补跑的 gap）避免丢结果
    ordered = [by_id[str(j["id"])] for j in jobs if str(j["id"]) in by_id]
    extra = [r for rid, r in by_id.items()
             if rid not in {str(j["id"]) for j in jobs}]
    merged = _merge_asr_records(ordered + extra)
    _atomic_write_json(out_path, merged)
    if os.path.exists(tmp_jobs):
        os.remove(tmp_jobs)
    total_sec = sum(float(r["w_end"]) - float(r["w_start"]) for r in ordered)
    print("J3 slice 完成：%d 个切片，音频总长 %.1f s → %s（共 %d 条记录）"
          % (len(ordered), total_sec, out_path, len(merged)))
    print("下一步：python scripts/local_align.py propose --run-dir \"%s\"" % run_dir)
    return 0


# ---------------------------------------------------------------- propose

def _render_review_md(meta, cues, regions, rows, fixes, rejected, gaps, unmatched):
    L = []
    L.append("# 局部对轴复核报告（review.md）")
    L.append("")
    L.append("- 字幕：`%s`" % meta.get("sub"))
    L.append("- json3：`%s`（只用 event 级时间筛疑）" % meta.get("json3"))
    L.append("- 生成时间：%s" % la._now())
    L.append("- 字幕 %d 条；候选修正 %d 条（high %d / low %d）；被拒 %d 条；缺句候选 %d 条"
             % (len(cues), len(fixes),
                sum(1 for f in fixes if f.get("confidence") == "high"),
                sum(1 for f in fixes if f.get("confidence") != "high"),
                len(rejected), len(gaps)))
    L.append("")
    L.append("> 规则：本文件只报告、不改盘。时间修正走 `apply`；缺句必须人工补齐 "
             "`proposed_zh` 并确认后走独立 `fill-gaps` 批次。")
    L.append("")
    L.append("## A. 高置信候选（apply --auto 只会选这一档）")
    L.append("")
    if not any(f.get("confidence") == "high" for f in fixes):
        L.append("（无）")
    else:
        L.append("| idx | 旧起止 | 新起止 | Δ起/Δ止 | 覆盖 | region | 文本 |")
        L.append("|---:|---|---|---|---:|---|---|")
        for f in fixes:
            if f.get("confidence") != "high":
                continue
            L.append("| %d | %.2f–%.2f | %.2f–%.2f | %+.2f/%+.2f | %.2f | %s | %s |"
                     % (f["idx"], f["old_start"], f["old_end"], f["new_start"],
                        f["new_end"], f["new_start"] - f["old_start"],
                        f["new_end"] - f["old_end"], float(f.get("coverage") or 0),
                        f.get("region") or "", f.get("text", "").replace("|", "\\|")))
    L.append("")
    L.append("## B. 低置信候选（只供人工复核；需用 --ids 显式选，或核对 ASR 词级证据后手改 fixes.json）")
    L.append("")
    lows = [f for f in fixes if f.get("confidence") != "high"]
    if not lows:
        L.append("（无）")
    else:
        L.append("| idx | 旧起止 | 新起止 | Δ起/Δ止 | 覆盖 | region | 状态 | 文本 |")
        L.append("|---:|---|---|---|---:|---|---|---|")
        for f in lows:
            tag = "⚠ 与邻行冲突，需成组核对" if f.get("conflict") else "候选"
            L.append("| %d | %.2f–%.2f | %.2f–%.2f | %+.2f/%+.2f | %.2f | %s | %s | %s |"
                     % (f["idx"], f["old_start"], f["old_end"], f["new_start"],
                        f["new_end"], f["new_start"] - f["old_start"],
                        f["new_end"] - f["old_end"], float(f.get("coverage") or 0),
                        f.get("region") or "", tag, f.get("text", "").replace("|", "\\|")))
    L.append("")
    if rejected:
        L.append("### 被拒候选（重叠/过短保护）")
        L.append("")
        for r in rejected:
            L.append("- #%d %s：%.3f–%.3f（拒因 %s）"
                     % (r["idx"], r.get("text", "")[:50], r["new_start"],
                        r["new_end"], r["reason"]))
        L.append("")
    if unmatched:
        L.append("## C. 筛疑但 ASR 未能可靠匹配 / 仍需人工听审的行")
        L.append("")
        L.append("| idx | 旧起止 | 疑因 | json3 ds/de | 文本 |")
        L.append("|---:|---|---|---|---|")
        for r in unmatched:
            L.append("| %d | %.2f–%.2f | %s | %s/%s | %s |"
                     % (r["idx"], r["start"], r["end"], ",".join(r["reasons"]),
                        r.get("ds"), r.get("de"), (r.get("text") or "").replace("|", "\\|")))
        L.append("")
    L.append("## D. 缺句候选（gaps：默认只报告，不写盘）")
    L.append("")
    if not gaps:
        L.append("（无）")
    else:
        L.append("| id | 起止 | 时长 | 插入位置 | ASR 英文 | 草稿中文 proposed_zh | 状态 |")
        L.append("|---|---|---:|---|---|---|---|")
        for g in gaps:
            L.append("| %s | %.2f–%.2f | %.2f | #%d 后 | %s | %s | %s |"
                     % (g["id"], g["start"], g["end"], g["end"] - g["start"],
                        int(g.get("before_idx") or 0),
                        g["asr_en"].replace("|", "\\|"),
                        (g.get("proposed_zh") or "（待补）").replace("|", "\\|"),
                        g.get("status") or "pending"))
        L.append("")
        L.append("缺句处理：给 `gaps.json` 中确认要补的条目填上 `proposed_zh`（可参考上下文给草稿），"
                 "逐条确认用 `fill-gaps --ids gap_01`，整批确认用 `--all`。"
                 "只有用户明确要求「无人值守全自动审校 / 无监管自动审校」时，才允许 "
                 "`fill-gaps --auto-fill-gaps`。")
    L.append("")
    L.append("## E. Region 概览")
    L.append("")
    L.append("| region | 行范围 | 窗口(s) | 疑因 |")
    L.append("|---|---|---|---|")
    for g in regions:
        L.append("| %s | #%d–#%d | %.2f–%.2f (%.1f) | %s |"
                 % (g["id"], g["pad_first"], g["pad_last"], g["w_start"],
                    g["w_end"], g["w_dur"], ",".join(g["reasons"])))
    L.append("")
    return "\n".join(L) + "\n"


def _render_gaps_md(gaps, sub_path=""):
    L = ["# 缺句候选（gaps.md）", ""]
    if sub_path:
        L.append("- 字幕：`%s`" % sub_path)
    L.append("- 说明：默认只报告不写盘；补 `proposed_zh` 后逐条 `fill-gaps --ids` "
             "或整批 `fill-gaps --all` 确认写盘。")
    L.append("")
    L.append("| id | 起止 | 时长 | 插入位置 | ASR 英文 | 草稿中文 | 状态 |")
    L.append("|---|---|---:|---|---|---|---|")
    for g in gaps or []:
        L.append("| %s | %.3f–%.3f | %.2f | #%d 后 | %s | %s | %s |"
                 % (g.get("id"), float(g["start"]), float(g["end"]),
                    float(g["end"]) - float(g["start"]), int(g.get("before_idx") or 0),
                    str(g.get("asr_en", "")).replace("|", "\\|"),
                    str(g.get("proposed_zh") or "（待补）").replace("|", "\\|"),
                    g.get("status") or "pending"))
    if not gaps:
        L.append("| — | — | — | — | （无缺句候选） | — | — |")
    L.append("")
    return "\n".join(L) + "\n"


def cmd_propose(args):
    run_dir = _resolve_run_dir(args)
    meta = _load_meta(run_dir)
    cues_data = la.read_json(os.path.join(run_dir, "cues.json")) or {}
    cues = cues_data.get("cues") or []
    regions = la.read_json(os.path.join(run_dir, "regions.json"), []) or []
    rows = la.read_json(os.path.join(run_dir, "rows.json"), []) or []
    asr_path = os.path.abspath(args.asr) if args.asr else os.path.join(run_dir, "asr_slices.json")
    slices = la.read_json(asr_path, []) or []
    if not slices:
        raise SystemExit("找不到 ASR 切片结果 %s；请先跑 slice，或用 --asr 指定已有结果。" % asr_path)

    match_cfg = dict(la.DEFAULT_MATCH)
    for k in ("min_coverage", "high_coverage", "min_change", "min_gap", "min_dur",
              "max_adjust"):
        v = getattr(args, k, None)
        if v is not None:
            match_cfg[k] = v
    gap_cfg = dict(la.DEFAULT_GAP)
    if args.gap_min_words is not None:
        gap_cfg["min_words"] = args.gap_min_words
    if args.gap_min_dur is not None:
        gap_cfg["min_dur"] = args.gap_min_dur

    # 合并所有切片的词级条目
    raw_items = []
    for rec in slices:
        for it in rec.get("items") or []:
            raw_items.append(it)
    tokens = la.normalize_asr_tokens(raw_items)

    # J4：每个 region 窗口内，把与之重叠的字幕行和局部 ASR 词做 LCS 匹配
    proposals_by_idx = {}
    for g in regions:
        ws, we = float(g["w_start"]), float(g["w_end"])
        cwin = [c for c in cues
                if float(c["start"]) < we + 0.05 and float(c["end"]) > ws - 0.05
                and int(g["pad_first"]) - 1 <= c["idx"] <= int(g["pad_last"]) + 1]
        if not cwin:
            continue
        twin = [t for t in tokens
                if float(t["end"]) > ws - 0.25 and float(t["start"]) < we + 0.25]
        if not twin:
            continue
        matches = la.match_cues_to_asr(cwin, twin, match_cfg=match_cfg)
        for m in matches:
            c = next(x for x in cwin if x["idx"] == m["idx"])
            m = dict(m)
            m["region"] = g["id"]
            m["text"] = c.get("text", "")
            m["text_key"] = c.get("text_key", "")
            m["dur_old"] = round(float(c["end"]) - float(c["start"]), 3)
            proposals_by_idx.setdefault(m["idx"], []).append(m)

    # 同一条被多个 region 命中：保留 high > 覆盖率高
    merged_props = []
    for idx, ps in proposals_by_idx.items():
        ps = [p for p in ps if p.get("matched")]
        if not ps:
            continue
        ps.sort(key=lambda p: (p.get("confidence") == "high",
                               float(p.get("coverage") or 0)), reverse=True)
        merged_props.append(ps[0])

    fixes, rejected = la.finalize_proposals(cues, merged_props, match_cfg)

    # gaps：在「套用所有已匹配提案后的时间轴」上找空档，否则错位行会把
    # 自己对应的 ASR 词露成假空档；真缺句（没有任何字幕行认领的词）仍会留下。
    timeline = []
    for c in cues:
        cc = dict(c)
        p = next((x for x in merged_props if x["idx"] == c["idx"]), None)
        if p is not None and p.get("new_start") is not None:
            ns, ne = float(p["new_start"]), float(p["new_end"])
            if ne - ns >= 0.05:
                cc["start"], cc["end"] = ns, ne
        timeline.append(cc)
    gaps = [] if args.no_gaps else la.detect_gaps(timeline, tokens, gap_cfg)
    old_gaps_path = os.path.join(run_dir, "gaps.json")
    old_gaps = (la.read_json(old_gaps_path, {}) or {}).get("gaps") or []
    for g in gaps:
        for og in old_gaps:
            ov = min(g["end"], og["end"]) - max(g["start"], og["start"])
            if ov > 0.5 * min(g["end"] - g["start"], og["end"] - og["start"]):
                if og.get("proposed_zh"):
                    g["proposed_zh"] = og["proposed_zh"]
                g["previous_status"] = og.get("status", "pending")
                break

    # 暴露给人工的未解决疑点：flagged 行既没有可写 fix、也没有被拒记录（覆盖率不够等）
    fix_idxs = {f["idx"] for f in fixes}
    rej_idxs = {r["idx"] for r in rejected}
    unmatched = [r for r in rows
                 if r.get("flagged") and r["idx"] not in fix_idxs and r["idx"] not in rej_idxs]

    fixes_doc = {
        "version": 1, "generated_at": la._now(),
        "sub": meta.get("sub"), "srt": meta.get("srt"), "json3": meta.get("json3"),
        "thresholds": match_cfg, "asr_slices": asr_path,
        "n_fixes": len(fixes),
        "n_high": sum(1 for f in fixes if f.get("confidence") == "high"),
        "n_low": sum(1 for f in fixes if f.get("confidence") != "high"),
        "fixes": fixes, "rejected": rejected,
        "apply_history": [],
    }
    gaps_doc = {
        "version": 1, "generated_at": la._now(),
        "sub": meta.get("sub"), "srt": meta.get("srt"),
        "thresholds": gap_cfg, "gaps": gaps,
    }
    _atomic_write_json(os.path.join(run_dir, "fixes.json"), fixes_doc)
    _atomic_write_json(old_gaps_path, gaps_doc)
    with open(os.path.join(run_dir, "gaps.md"), "w", encoding="utf-8") as f:
        f.write(_render_gaps_md(gaps, meta.get("sub") or ""))
    with open(os.path.join(run_dir, "review.md"), "w", encoding="utf-8") as f:
        f.write(_render_review_md(meta, cues, regions, rows, fixes, rejected, gaps, unmatched))
    # 调试/json 版全量匹配结果
    _atomic_write_json(os.path.join(run_dir, "proposals.json"), {
        "generated_at": la._now(), "tokens": len(tokens),
        "proposals": merged_props,
    })

    print("J4 propose 完成：%s" % run_dir)
    print("  ASR 切片 %d 段，词级条目 %d 个（规整后）"
          % (len(slices), len(tokens)))
    print("  fixes: %d 条（high %d / low %d），rejected %d，缺句候选 %d"
          % (len(fixes), fixes_doc["n_high"], fixes_doc["n_low"],
             len(rejected), len(gaps)))
    for g in gaps:
        print("    [%s] %.3f–%.3f  EN: %s  ZH: %s"
              % (g["id"], g["start"], g["end"], g["asr_en"][:70],
                 g.get("proposed_zh") or "（待补草稿译文）"))
    print("请先看 review.md / gaps.md；确认后：")
    print("  apply:     python scripts/local_align.py apply --run-dir \"%s\" --auto|--ids ... [--write]"
          % run_dir)
    print("  fill-gaps: python scripts/local_align.py fill-gaps --run-dir \"%s\" --ids gap_01 [--write]"
          % run_dir)
    return 0


# ---------------------------------------------------------------- apply

def _parse_ids(text, allowed_prefix=""):
    out = []
    for part in str(text or "").replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if allowed_prefix and part.startswith(allowed_prefix):
            out.append(part)
        elif allowed_prefix:
            raise SystemExit("id 格式应为 %sNN，收到：%s" % (allowed_prefix, part))
        else:
            try:
                out.append(int(part))
            except ValueError:
                raise SystemExit("--ids 需要逗号分隔的整数，收到：%s" % part)
    if not out:
        raise SystemExit("--ids 不能为空")
    return out


def cmd_apply(args):
    run_dir = _resolve_run_dir(args)
    meta = _load_meta(run_dir)
    sub, srt = _targets(args, meta)
    fixes_path = os.path.abspath(args.fixes) if args.fixes else os.path.join(run_dir, "fixes.json")
    doc = la.read_json(fixes_path)
    if not doc or "fixes" not in doc:
        raise SystemExit("找不到 fixes.json：%s（先跑 propose）" % fixes_path)
    all_fixes = doc.get("fixes") or []

    # 选择口径：三选一
    sel_modes = [bool(args.auto), bool(args.all), bool(args.ids)]
    if sum(sel_modes) != 1:
        raise SystemExit("请在 --auto / --all / --ids 中选且只选一个（--auto 只选 high 置信）")
    if args.auto:
        selected = [f for f in all_fixes
                    if f.get("status", "candidate") == "candidate"
                    and f.get("confidence") == "high"]
        mode = "auto"
    elif args.all:
        selected = [f for f in all_fixes if f.get("status", "candidate") == "candidate"]
        mode = "all"
    else:
        ids = set(_parse_ids(args.ids))
        by_idx = {int(f["idx"]): f for f in all_fixes}
        selected = []
        for i in sorted(ids):
            f = by_idx.get(i)
            if f is None:
                rej = next((r for r in doc.get("rejected") or [] if int(r["idx"]) == i), None)
                if rej:
                    raise SystemExit("#%d 在 rejected 列表（%s），不能 apply；请核对后手改 fixes.json"
                                     % (i, rej.get("reason")))
                raise SystemExit("fixes.json 里没有 #%d" % i)
            if f.get("status") == "applied":
                raise SystemExit("#%d 已经 apply 过（%s）；如需重改请重跑 audit/propose"
                                 % (i, f.get("batch_id")))
            selected.append(f)
        mode = "ids"
    if not selected:
        print("没有符合条件的候选（mode=%s）；不写盘。" % mode)
        return 0

    # 盘面与 audit 快照一致性（防止 fixes 过期/字幕被别的流程改过）
    snap = (la.read_json(os.path.join(run_dir, "cues.json"), {}) or {}).get("cues") or []
    canon = sub if sub else srt
    cur_cues = la.load_cues(canon, args.track)
    if snap:
        if len(cur_cues) != len(snap):
            raise SystemExit("当前字幕条数 %d 与 audit 快照 %d 不一致（可能已补过缺句或其它流程改过）；"
                             "请重跑 audit/propose，避免按旧序号改错行。" % (len(cur_cues), len(snap)))
        mism = [c["idx"] for c, s in zip(cur_cues, snap)
                if c.get("text_key") != s.get("text_key")]
        if mism:
            raise SystemExit("当前字幕文本与 audit 快照不一致（#%s）；请重跑 audit/propose。"
                             % mism[:8])

    print("J5a apply（mode=%s，%s，sub=%s，srt=%s）"
          % (mode, "写盘" if args.write else "dry-run", sub, srt or "无"))
    res = la.apply_local_fixes(
        ass_path=sub, srt_path=srt, fixes=selected, write=args.write,
        tag=args.tag, track=args.track, min_gap=args.min_gap, min_dur=args.min_dur,
        work_dir=os.path.abspath(args.work_dir))
    batch_id = res.get("batch_id") or la._now().replace(":", "").replace("-", "")
    report = {"generated_at": la._now(), "mode": mode, "write": bool(args.write),
              "fixes_file": fixes_path, "selection": [f["idx"] for f in selected],
              "result": res}
    _atomic_write_json(os.path.join(run_dir, "apply_report.json"), report)
    if args.write and res.get("written"):
        applied = set(res.get("selection") or [int(f["idx"]) for f in selected])
        for f in all_fixes:
            if int(f["idx"]) in applied:
                f["status"] = "applied"
                f["batch_id"] = batch_id
                f["applied_at"] = la._now()
        doc.setdefault("apply_history", []).append({
            "batch_id": batch_id, "mode": mode, "n_fixes": len(selected),
            "at": la._now(), "files": res.get("files") or [],
        })
        _atomic_write_json(fixes_path, doc)
        # 让 remaining pending gaps 的锚点在此刻盘面下保持可用
        _refresh_gaps_after_change(run_dir, sub, srt, args.track, args.min_gap)
        # 改完时间后计算暴露空档的补探窗口（给 J3 第二轮 / 发现缺句用）
        try:
            new_cues = la.load_cues(sub or srt, args.track)
            post_jobs = la.plan_gap_jobs_post(snap, new_cues, selected)
            _atomic_write_json(os.path.join(run_dir, "gap_jobs_post.json"), post_jobs)
            if post_jobs:
                print("  改时后暴露空档 %d 段（%s）：建议再切一次 ASR 复检缺句："
                      % (len(post_jobs),
                         ", ".join("%s %.2f-%.2f" % (j["id"], j["start"], j["end"])
                                   for j in post_jobs[:4]) + (" ..." if len(post_jobs) > 4 else "")))
                print("    python scripts/local_align.py slice --run-dir \"%s\" --which post ..."
                      % run_dir)
                print("    python scripts/local_align.py propose --run-dir \"%s\"  # 合并新切片"
                      % run_dir)
        except Exception as e:  # noqa: BLE001
            print("  [warn] 生成改时后空档窗口失败：%s" % e)
    print("J5a 完成：%d 条%s" % (len(selected), "已写盘" if res.get("written") else "（未写盘）"))
    print("下一步：python scripts/local_align.py verify --run-dir \"%s\"" % run_dir)
    return 0


def _refresh_gaps_after_change(run_dir, sub, srt, track=TRACK_EN, min_gap=None):
    """写盘后重新计算 gaps 的 before_idx/after_idx 锚点，避免多批次补行序号漂移。"""
    gpath = os.path.join(run_dir, "gaps.json")
    gdoc = la.read_json(gpath)
    if not gdoc or not gdoc.get("gaps"):
        return
    canon = sub or srt
    if not canon or not os.path.exists(canon):
        return
    cues = la.load_cues(canon, track)
    changed = False
    for g in gdoc["gaps"]:
        if g.get("status") == "filled":
            continue
        ws, we = float(g["start"]), float(g["end"])
        # 仅当时间轴里没有 cue 压住该 gap 时才重算锚点
        if any(float(c["end"]) > ws + 0.02 and float(c["start"]) < we - 0.02 for c in cues):
            continue
        before, after = 0, len(cues) + 1
        for c in cues:
            if float(c["end"]) <= ws + 0.05:
                before = c["idx"]
            if float(c["start"]) >= we - 0.05:
                after = c["idx"]
                break
        if before != g.get("before_idx") or after != g.get("after_idx"):
            g["before_idx"], g["after_idx"] = before, after
            changed = True
    if changed:
        _atomic_write_json(gpath, gdoc)


# ---------------------------------------------------------------- fill-gaps

def cmd_fill_gaps(args):
    run_dir = _resolve_run_dir(args)
    meta = _load_meta(run_dir)
    sub, srt = _targets(args, meta)
    gaps_path = os.path.abspath(args.gaps) if args.gaps else os.path.join(run_dir, "gaps.json")
    gdoc = la.read_json(gaps_path)
    if not gdoc or "gaps" not in gdoc:
        raise SystemExit("找不到 gaps.json：%s（先跑 propose）" % gaps_path)
    gaps = gdoc.get("gaps") or []

    sel_modes = [bool(args.all), bool(args.ids), bool(args.auto_fill_gaps)]
    if sum(sel_modes) != 1:
        raise SystemExit("请在 --all / --ids / --auto-fill-gaps 中选且只选一个")
    if args.auto_fill_gaps:
        print("⚠ --auto-fill-gaps：仅当用户明确要求「无人值守全自动审校 / 无监管自动审校」"
              "时才允许启用；普通流程请用 --ids 或 --all 人工确认。")
        selected = [g for g in gaps
                    if g.get("status", "pending") == "pending"
                    and str(g.get("asr_en") or "").strip()
                    and str(g.get("proposed_zh") or "").strip()]
        skipped = [g["id"] for g in gaps
                   if g.get("status", "pending") == "pending" and g not in selected]
        if skipped:
            print("  跳过无草稿译文/无效的 gap：%s（不会自动凭空补文本）" % ", ".join(skipped))
        mode = "auto-fill-gaps"
        if not selected:
            print("没有可自动补的 gap；不写盘。")
            return 0
    elif args.all:
        selected = [g for g in gaps if g.get("status", "pending") == "pending"]
        mode = "all"
    else:
        ids = _parse_ids(args.ids, allowed_prefix="gap_")
        by_id = {g["id"]: g for g in gaps}
        selected = []
        for gid in ids:
            g = by_id.get(gid)
            if g is None:
                raise SystemExit("gaps.json 里没有 %s" % gid)
            if g.get("status") == "filled":
                raise SystemExit("%s 已经补过（%s）" % (gid, g.get("fill_batch_id")))
            selected.append(g)
        mode = "ids"
    if not selected:
        print("没有待补的 gap（mode=%s）；不写盘。" % mode)
        return 0

    # 校验中文草稿：--all / --ids 不允许缺译文；auto 已在上面跳过
    missing_zh = [g["id"] for g in selected if not str(g.get("proposed_zh") or "").strip()]
    if missing_zh:
        raise SystemExit("以下 gap 缺 proposed_zh（草稿译文）：%s\n请先在 gaps.json 填入译文"
                         "（助手可按上下文自动给草稿）并确认后再执行。" % ", ".join(missing_zh))

    # 按当前盘面刷新锚点（可能先做过若干次 retime/补行）；并拒绝与现有 cue 重叠的 gap
    canon = sub or srt
    cur_cues = la.load_cues(canon, args.track)
    for g in selected:
        ws, we = float(g["start"]), float(g["end"])
        hit = next((c for c in cur_cues
                    if float(c["end"]) > ws + 0.02 and float(c["start"]) < we - 0.02), None)
        if hit is not None:
            raise SystemExit("gap %s 窗口 %.3f–%.3f 与当前字幕 #%d 重叠，拒绝插入；请重跑 propose。"
                             % (g["id"], ws, we, hit["idx"]))
        before, after = 0, len(cur_cues) + 1
        for c in cur_cues:
            if float(c["end"]) <= ws + 0.05:
                before = c["idx"]
            if float(c["start"]) >= we - 0.05:
                after = c["idx"]
                break
        if before > 0 and after <= len(cur_cues) and after != before + 1:
            raise SystemExit("gap %s 位于非相邻字幕之间（before=#%d after=#%d），无法安全插行"
                             % (g["id"], before, after))
        g["before_idx"], g["after_idx"] = before, after

    print("J5b fill-gaps（mode=%s，%s）" % (mode, "写盘" if args.write else "dry-run"))
    res = la.apply_gap_fills(
        gaps=selected, ass_path=sub, srt_path=srt, write=args.write,
        tag=args.tag, track=args.track, min_gap=args.min_gap, min_dur=args.min_dur,
        work_dir=os.path.abspath(args.work_dir))
    batch_id = res.get("batch_id") or ""
    report = {"generated_at": la._now(), "mode": mode, "write": bool(args.write),
              "gaps_file": gaps_path, "selection": [g["id"] for g in selected],
              "result": res}
    _atomic_write_json(os.path.join(run_dir, "gaps_fill_report.json"), report)
    if args.write and res.get("written"):
        by_id = {g["id"]: g for g in selected}
        for g in gaps:
            if g["id"] in by_id:
                g["status"] = "filled"
                g["fill_batch_id"] = batch_id
                g["filled_idx"] = by_id[g["id"]].get("new_idx_preview")
                g["filled_at"] = la._now()
        gdoc["gaps"] = gaps
        _atomic_write_json(gaps_path, gdoc)
        with open(os.path.join(run_dir, "gaps.md"), "w", encoding="utf-8") as f:
            f.write(_render_gaps_md(gaps, meta.get("sub") or ""))
        if sub or srt:
            _refresh_gaps_after_change(run_dir, sub, srt, args.track, args.min_gap)
    print("J5b 完成：%d 条%s" % (len(selected), "已写入" if res.get("written") else "（未写盘）"))
    print("下一步：python scripts/local_align.py verify --run-dir \"%s\"" % run_dir)
    return 0


# ---------------------------------------------------------------- verify

def cmd_verify(args):
    run_dir = _resolve_run_dir(args)
    meta = _load_meta(run_dir)
    sub, srt = _targets(args, meta)
    snap = (la.read_json(os.path.join(run_dir, "cues.json"), {}) or {}).get("cues") or []
    media = os.path.abspath(args.media) if getattr(args, "media", "") else None
    res = la.verify_files(
        ass_path=sub, srt_path=srt, snapshot=snap or None, track=args.track,
        min_gap=args.min_gap, min_dur=args.min_dur, media=media)
    res["generated_at"] = la._now()
    res["sub"] = sub or srt
    res["srt"] = srt
    report_path = os.path.abspath(args.json_out) if getattr(args, "json_out", "") \
        else os.path.join(run_dir, "verify_report.json")
    _atomic_write_json(report_path, res)

    print("J6 verify：%s" % report_path)
    for c in res["checks"]:
        print("  [%s] %s%s" % ("PASS" if c["ok"] else "FAIL", c["name"],
                              (" — " + c["detail"]) if c["detail"] else ""))
    print("  字幕 %d 条（相对 audit 快照 %d 条，新增 %d 条）"
          % (res["cues"], len(snap), res["inserted"]))
    cr = res.get("credential") or {}
    verdict = cr.get("verdict")
    vname = {0: "PASS", 1: "FAIL", 2: "UNVERIFIED", 3: "AMBIGUOUS"}.get(verdict, str(verdict))
    print("  时间轴凭据：%s%s" % (vname, ("（%s）" % "；".join(cr.get("reasons") or []))
                                   if cr.get("reasons") else ""))
    if cr.get("notes"):
        for n in cr["notes"]:
            print("    note: %s" % n)
    if not res["ok"]:
        print("J6 结构校验未通过：")
        for f in res["failures"]:
            print("  - %s" % f)
        return 2
    print("J6 结构校验通过。注意：时间轴凭据若为 UNVERIFIED，属预期——局部改动已使旧凭据失效，"
          "如需重新结案请按需重跑整集时间轴凭据流程。")
    return 0


# ---------------------------------------------------------------- CLI

def build_parser():
    ap = argparse.ArgumentParser(description="对轴模式 · 局部精修子流程（json3 导引 J0→J6）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    # audit
    p = sub.add_parser("audit", help="J0–J2：筛疑/合并 region/规划切片（不需要音频与模型）")
    p.add_argument("--sub", required=True, help="字幕文件（.ass 优先，或 .srt）")
    p.add_argument("--srt", default="", help="配套 SRT（默认自动探测同名 .srt）")
    p.add_argument("--json3", required=True, help="YouTube 自动字幕 .en.json3")
    p.add_argument("--media", default="", help="片源（可选；仅用于求时长以收敛间隙窗口）")
    p.add_argument("--run-dir", default="", help="本集工作目录（默认 <work-dir>/local-align）")
    p.add_argument("--work-dir", default=".subtitle-polish", help="日志/备份根目录（默认 .subtitle-polish）")
    p.add_argument("--track", default=TRACK_EN)
    p.add_argument("--no-srt-sync", action="store_true")
    p.add_argument("--no-gap-jobs", action="store_true", help="不生成间隙补探窗口")
    p.add_argument("--squeeze-dur", type=float, default=None)
    p.add_argument("--squeeze-chars", type=int, default=None)
    p.add_argument("--high-cps", type=float, default=None)
    p.add_argument("--early", type=float, default=None)
    p.add_argument("--late", type=float, default=None)
    p.add_argument("--long-dur", type=float, default=None)
    p.add_argument("--wps", type=float, default=None, help="词/秒阈值（默认 6.5）")
    p.add_argument("--wps-words", type=int, default=None, help="wps 检查最小词数（默认 5）")
    p.add_argument("--max-chunk", type=float, default=None)
    p.set_defaults(func=cmd_audit)

    # slice
    p = sub.add_parser("slice", help="J3：切片 ASR（调用 Qwen 环境 worker）")
    p.add_argument("--run-dir", default="")
    p.add_argument("--work-dir", default=".subtitle-polish")
    p.add_argument("--audio", default="", help="已抽好的 16k 单声道 wav")
    p.add_argument("--media", default="", help="片源（内部用 ffmpeg 抽 16k wav）")
    p.add_argument("--which", choices=["region", "gap", "post", "all"], default="all")
    p.add_argument("--qwen-python", default="", help="带 CUDA 的 Qwen 解释器")
    p.add_argument("--asr-model", default="", help="Qwen3-ASR 模型目录（或 QWEN_ASR_MODEL）")
    p.add_argument("--aligner-model", default="", help="Qwen3-ForcedAligner 模型目录（或 QWEN_ALIGNER_MODEL）")
    p.add_argument("--language", default="English")
    p.add_argument("--context", default="")
    p.add_argument("--chunk", type=float, default=55.0)
    p.add_argument("--allow-cpu", action="store_true")
    p.add_argument("--no-cache", action="store_true")
    p.set_defaults(func=cmd_slice)

    # propose
    p = sub.add_parser("propose", help="J4：产出 fixes.json / gaps.json / review.md（只报告不改盘）")
    p.add_argument("--run-dir", default="")
    p.add_argument("--work-dir", default=".subtitle-polish")
    p.add_argument("--asr", default="", help="ASR 切片结果（默认 <run-dir>/asr_slices.json）")
    p.add_argument("--no-gaps", action="store_true")
    p.add_argument("--min-coverage", type=float, default=None)
    p.add_argument("--high-coverage", type=float, default=None)
    p.add_argument("--min-change", type=float, default=None)
    p.add_argument("--min-gap", type=float, default=None)
    p.add_argument("--min-dur", type=float, default=None)
    p.add_argument("--max-adjust", type=float, default=None)
    p.add_argument("--gap-min-words", type=int, default=None)
    p.add_argument("--gap-min-dur", type=float, default=None)
    p.set_defaults(func=cmd_propose)

    # apply
    p = sub.add_parser("apply", help="J5a：逐条改时间（默认 dry-run；--write 才写盘）")
    p.add_argument("--run-dir", default="")
    p.add_argument("--work-dir", default=".subtitle-polish")
    p.add_argument("--sub", default="")
    p.add_argument("--srt", default="")
    p.add_argument("--fixes", default="")
    p.add_argument("--auto", action="store_true", help="只选 confidence=high 的候选自动写时间")
    p.add_argument("--all", action="store_true", help="选全部 candidate（低置信也选，须人工确认过）")
    p.add_argument("--ids", default="", help="逗号分隔字幕 idx（可逐条确认）")
    p.add_argument("--write", action="store_true")
    p.add_argument("--tag", default="local")
    p.add_argument("--track", default=TRACK_EN)
    p.add_argument("--no-srt-sync", action="store_true")
    p.add_argument("--min-gap", type=float, default=None)
    p.add_argument("--min-dur", type=float, default=None)
    p.set_defaults(func=cmd_apply)

    # fill-gaps
    p = sub.add_parser("fill-gaps", help="J5b：补缺句（独立 insert_local_cue 批次，默认 dry-run）")
    p.add_argument("--run-dir", default="")
    p.add_argument("--work-dir", default=".subtitle-polish")
    p.add_argument("--sub", default="")
    p.add_argument("--srt", default="")
    p.add_argument("--gaps", default="")
    p.add_argument("--all", action="store_true", help="整批确认全部 pending gaps")
    p.add_argument("--ids", default="", help="逗号分隔 gap_01,gap_02（逐条确认）")
    p.add_argument("--auto-fill-gaps", action="store_true",
                   help="仅在用户明确要求无人值守全自动/无监管自动审校时允许；跳过缺译文条目")
    p.add_argument("--write", action="store_true")
    p.add_argument("--tag", default="gapfill")
    p.add_argument("--track", default=TRACK_EN)
    p.add_argument("--no-srt-sync", action="store_true")
    p.add_argument("--min-gap", type=float, default=None)
    p.add_argument("--min-dur", type=float, default=None)
    p.set_defaults(func=cmd_fill_gaps)

    # verify
    p = sub.add_parser("verify", help="J6：结构校验 + 凭据状态")
    p.add_argument("--run-dir", default="")
    p.add_argument("--work-dir", default=".subtitle-polish")
    p.add_argument("--sub", default="")
    p.add_argument("--srt", default="")
    p.add_argument("--media", default="")
    p.add_argument("--track", default=TRACK_EN)
    p.add_argument("--no-srt-sync", action="store_true")
    p.add_argument("--min-gap", type=float, default=None)
    p.add_argument("--min-dur", type=float, default=None)
    p.add_argument("--json-out", default="")
    p.set_defaults(func=cmd_verify)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())