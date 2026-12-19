#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""qwen_asr_slice.py — 局部精修（J3）切片 ASR + 强制对齐 worker。

**必须在带 CUDA 的 Qwen 环境里跑**（有 torch / numpy / soundfile / qwen_asr）。
主环境的 `local_align.py slice` 会用子进程调用它，输出 JSON 交接。

与现有 `qwen_align.py` 的分工：
  - `qwen_align.py`：对**已有字幕文本**跑 Qwen3-ForcedAligner，不跑 ASR；
  - 本脚本：对**切下来的音频**先跑 Qwen3-ASR 转写，同时用 forced aligner
    取词级时间戳，用来复核「字幕行时间是否错位」并发现缺句。

时间戳口径：返回的 `items[].start/end` 是**原始音频全局秒数**（已加回切片
偏移），可直接和字幕时间比较。每个 job 内部仍硬切 <= --chunk 秒，避免长
音频一次送入的显存/效果问题。

模型路径不写死：`--asr-model` / `--aligner-model`，或环境变量
`QWEN_ASR_MODEL` / `QWEN_ALIGNER_MODEL`；解释器由调用方 `--qwen-python` 指定。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lib import align_device as ad  # noqa: E402


def _read_audio(path: str):
    """读音频为 (mono float32, sr)；优先 soundfile，退回 wave。"""
    try:
        import soundfile as sf
        data, sr = sf.read(path, dtype="float32", always_2d=True)
        if data.shape[1] > 1:
            data = data.mean(axis=1)
        else:
            data = data[:, 0]
        return np.ascontiguousarray(data, dtype=np.float32), int(sr)
    except Exception:  # noqa: BLE001
        with wave.open(path, "rb") as w:
            sr = w.getframerate()
            ch = w.getnchannels()
            n = w.getnframes()
            sw = w.getsampwidth()
            raw = w.readframes(n)
        if sw != 2:
            raise SystemExit("wave 兜底只支持 16-bit PCM；请安装 soundfile 或先转 16-bit wav")
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if ch > 1:
            data = data.reshape(-1, ch).mean(axis=1)
        return data, sr


def _resample_linear(data, sr, target=16000):
    if sr == target or len(data) == 0:
        return data, sr
    n = int(round(len(data) * target / float(sr)))
    x_old = np.linspace(0.0, 1.0, num=len(data), endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n, endpoint=False)
    return np.interp(x_new, x_old, data).astype(np.float32), target


def _item_to_dict(it):
    return {
        "text": str(getattr(it, "text", "") or ""),
        "start": float(getattr(it, "start_time", getattr(it, "start", 0.0))),
        "end": float(getattr(it, "end_time", getattr(it, "end", 0.0))),
    }


def main():
    ap = argparse.ArgumentParser(description="局部切片 Qwen3-ASR + ForcedAligner worker")
    ap.add_argument("--audio", required=True, help="16k 单声道 wav（或可读音频）")
    ap.add_argument("--jobs", required=True, help="JSON: [{id,start,end}, ...]（全局秒）")
    ap.add_argument("--out", required=True, help="输出 JSON 路径")
    ap.add_argument("--asr-model", default=os.environ.get("QWEN_ASR_MODEL", ""),
                    help="Qwen3-ASR 模型目录（或 QWEN_ASR_MODEL）")
    ap.add_argument("--aligner-model", default=os.environ.get("QWEN_ALIGNER_MODEL", ""),
                    help="Qwen3-ForcedAligner 模型目录（或 QWEN_ALIGNER_MODEL）")
    ap.add_argument("--language", default="English")
    ap.add_argument("--context", default="")
    ap.add_argument("--chunk", type=float, default=55.0, help="单个送模型切片上限（秒）")
    ap.add_argument("--allow-cpu", action="store_true")
    ap.add_argument("--device", default="", help="默认 cuda:0（无 CUDA 自动 cpu）")
    args = ap.parse_args()

    if not args.asr_model or not args.aligner_model:
        raise SystemExit("必须提供 --asr-model 与 --aligner-model（或环境变量 "
                         "QWEN_ASR_MODEL / QWEN_ALIGNER_MODEL）；本脚本不内置模型路径。")
    for label, p in (("asr-model", args.asr_model), ("aligner-model", args.aligner_model)):
        if not os.path.exists(p):
            raise SystemExit("%s 不存在：%s" % (label, p))

    dev = ad.require_cuda(allow_cpu=args.allow_cpu, purpose="局部切片 ASR + 强制对齐",
                          require_qwen=True)
    print(ad.fmt_line(dev), flush=True)

    import torch
    from qwen_asr import Qwen3ASRModel

    device_map = args.device or ("cuda:0" if dev.get("cuda_available") else "cpu")
    data, sr = _read_audio(args.audio)
    data, sr = _resample_linear(data, sr, 16000)
    duration = len(data) / float(sr)
    print("audio %.2fs sr=%d jobs=%s" % (duration, sr, args.jobs), flush=True)

    with open(args.jobs, encoding="utf-8") as f:
        jobs = json.load(f)
    if isinstance(jobs, dict):
        jobs = jobs.get("jobs") or []

    t0 = time.time()
    print("loading Qwen3-ASR ...", flush=True)
    model = Qwen3ASRModel.from_pretrained(
        args.asr_model, dtype=torch.bfloat16, device_map=device_map,
        forced_aligner=args.aligner_model)
    print("model loaded in %.1fs" % (time.time() - t0), flush=True)

    out = []
    for job in jobs:
        jid = str(job.get("id") or ("J%02d" % (len(out) + 1)))
        js = max(0.0, float(job.get("start", 0.0)))
        je = float(job.get("end", 0.0))
        if je <= js + 0.05:
            print("[%s] 跳过非法窗口 %.2f-%.2f" % (jid, js, je), flush=True)
            continue
        if js >= duration:
            print("[%s] 起点超出音频长度 %.1fs，跳过" % (jid, duration), flush=True)
            continue
        je = min(je, duration)
        all_items, all_text = [], []
        t1 = time.time()
        p = js
        while p < je - 0.05:
            q = min(je, p + args.chunk)
            a = int(max(0.0, p) * sr)
            b = int(min(duration, q) * sr)
            seg = data[a:b]
            if len(seg) < int(0.15 * sr):
                p = q
                continue
            kwargs = dict(audio=(seg, sr), language=args.language,
                          return_time_stamps=True)
            if args.context:
                kwargs["context"] = args.context
            res = model.transcribe(**kwargs)[0]
            items = res.time_stamps.items if getattr(res, "time_stamps", None) else []
            for it in items:
                d = _item_to_dict(it)
                txt = " ".join(d["text"].split())
                if not txt:
                    continue
                d["text"] = txt
                d["start"] = round(p + d["start"], 3)
                d["end"] = round(p + d["end"], 3)
                all_items.append(d)
            all_text.append(res.text or "")
            p = q
        dt = time.time() - t1
        rec = {"id": jid, "w_start": round(js, 3), "w_end": round(je, 3),
               "text": " ".join(x.strip() for x in all_text if x.strip()),
               "items": all_items, "elapsed": round(dt, 1)}
        out.append(rec)
        print("[%s] %.2f-%.2f (%.1fs) took %.1fs, %d items :: %s"
              % (jid, js, je, je - js, dt, len(all_items), rec["text"][:100]), flush=True)
        tmp = args.out + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        os.replace(tmp, args.out)

    if not out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump([], f)
    meta = {
        "tool": "qwen_asr_slice.py", "models": {
            "asr": args.asr_model, "aligner": args.aligner_model},
        "language": args.language, "chunk": args.chunk,
        "device": ad.record(dev), "elapsed_total": round(time.time() - t0, 1),
        "n_jobs": len(out), "audio": os.path.abspath(args.audio),
    }
    with open(args.out + ".meta.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    print("DONE total %.1fs → %s" % (time.time() - t0, args.out), flush=True)


if __name__ == "__main__":
    main()