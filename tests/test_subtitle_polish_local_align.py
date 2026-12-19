# -*- coding: utf-8 -*-
"""回归测试：对轴模式 · 局部精修子流程（json3 导引 J0→J6 / local_align）。

只测纯函数 + 临时目录上的 CLI 全链路（不依赖模型、网络或真实视频）。
覆盖：
  A. json3 event 级时间解析 + J1 筛疑（late/squeezed/long/wps）
  B. 逐行局部 DP 匹配的 high 保守规则（位移 <= 0.5s）
  C. finalize_proposals：high 先行、low 冲突保留并标 conflict
  D. detect_gaps：min_words 与 min_dur 同时满足；真缺句；不误报已有字幕
  E. apply_local_fixes：只改时间、ASS 英中同步、SRT 同步、verify、日志
  F. apply_gap_fills：ASS 双语插入、SRT 重编号、缺译文拒绝、verify
  G. align_patch --revert 连续撤销补行批次与改时批次（ASS+SRT）
  H. CLI 冒烟：audit → propose → fill-gaps(dry-run/write) → verify

跑法:
  cd <skill-forge>
  python tests/test_subtitle_polish_local_align.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

SKILL_ROOT = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "subtitle-polish")
)
SCRIPTS = os.path.join(SKILL_ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

from lib import local_align as la            # noqa: E402

PASS = 0
FAIL = 0


def test(name, fn):
    global PASS, FAIL
    try:
        fn()
    except AssertionError as e:
        FAIL += 1
        print("  [FAIL] %s\n         %s" % (name, e))
    except Exception as e:  # noqa: BLE001
        FAIL += 1
        print("  [ERR ] %s\n         %s: %s" % (name, type(e).__name__, e))
    else:
        PASS += 1
        print("  [ ok ] %s" % name)


ASS_HEADER = """[Script Info]
ScriptType: v4.00+
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: 英文,Arial,16,&H00FFFFFF,&H000000FF,0,0,0,0,100,100,0,0,1,1,0,2,10,10,10,1
Style: 中文,Arial,16,&H00FFFFFF,&H000000FF,0,0,0,0,100,100,0,0,1,1,0,2,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _ass_time(sec):
    m = int(sec // 60)
    s = sec - m * 60
    return "%d:%02d:%05.2f" % (m // 60, m % 60, s)


def _srt_time(sec):
    h = int(sec // 3600)
    m = int(sec % 3600 // 60)
    s = sec % 60
    return "%02d:%02d:%06.3f" % (h, m, s)


def _fixture(d, n=5):
    """ASS+SRT 各 n 条双语对；第 3 条后留 2.6s 空档（7.0–8.2 可插入）。"""
    spans = [(1.0, 2.4), (3.0, 4.4), (5.0, 6.4), (9.0, 10.4), (11.0, 12.4)][:n]
    en = ["Clean line one is here", "Second line is clean",
          "Third line here now", "Fourth line after gap", "Fifth line ends it"][:n]
    zh = ["第一行", "第二行", "第三行", "第四行", "第五行"][:n]
    ass = os.path.join(d, "E01.ass")
    srt = os.path.join(d, "E01.srt")
    body = []
    blocks = []
    for i, (a, b) in enumerate(spans):
        st, ed = _ass_time(a), _ass_time(b)
        body.append("Dialogue: 0,%s,%s,英文,,0,0,0,,{\\be3}%s\n" % (st, ed, en[i]))
        body.append("Dialogue: 0,%s,%s,中文,,0,0,0,,{\\be3}%s\n" % (st, ed, zh[i]))
        blocks.append("%d\n%s --> %s\n%s\n" % (i + 1, _srt_time(a), _srt_time(b), en[i]))
    with open(ass, "w", encoding="utf-8") as f:
        f.write(ASS_HEADER + "".join(body))
    with open(srt, "w", encoding="utf-8") as f:
        f.write("\n".join(blocks))
    return ass, srt, spans, en


def _cue(idx, start, end, text):
    return {"idx": idx, "start": start, "end": end, "text": text,
            "text_key": la.text_key(text)}


# ---------------------------------------------------------------- A json3 筛疑

def test_json3_event_boundaries():
    d = tempfile.mkdtemp()
    try:
        p = os.path.join(d, "x.en.json3")
        raw = {"events": [
            {"tStartMs": 10000, "dDurationMs": 1500,
             "segs": [{"utf8": "Hello ", "tOffsetMs": 0},
                      {"utf8": "there ", "tOffsetMs": 500},
                      {"utf8": "friend", "tOffsetMs": 1000}]},
            {"tStartMs": 13000, "tDurationMs": 2000,
             "segs": [{"utf8": "Second ", "tOffsetMs": 0},
                      {"utf8": "line ", "tOffsetMs": 600},
                      {"utf8": "here", "tOffsetMs": 1200}]},
            {"tStartMs": 20000, "dDurationMs": 500, "segs": []},
        ]}
        json.dump(raw, open(p, "w", encoding="utf-8"))
        evs = la.load_json3(p)
        assert len(evs) == 2, evs
        assert abs(evs[0]["t0"] - 10.0) < 1e-6 and abs(evs[0]["t1"] - 11.5) < 1e-6
        assert abs(evs[1]["t1"] - 15.0) < 1e-6, evs[1]
        assert evs[0]["words"][0]["w"] == "hello", evs[0]["words"]
    finally:
        shutil.rmtree(d)


def test_analyze_flags():
    evs = [
        {"t0": 10.0, "t1": 11.5, "text": "hello there friend",
         "words": [{"t": 10.0, "w": "hello"}, {"t": 10.5, "w": "there"},
                   {"t": 11.0, "w": "friend"}]},
        {"t0": 13.0, "t1": 15.0, "text": "second line here",
         "words": [{"t": 13.0, "w": "second"}, {"t": 13.6, "w": "line"},
                   {"t": 14.2, "w": "here"}]},
    ]
    cues = [
        _cue(1, 10.0, 11.5, "Hello there friend"),
        _cue(2, 13.5, 15.0, "Second line here"),
        _cue(3, 20.0, 20.3, "This line is squeezed"),
        _cue(4, 25.0, 33.0, "This is a long duration line"),
        _cue(5, 40.0, 40.8, "one two three four five six"),
    ]
    rows = la.analyze_rows(cues, evs)
    assert rows[0]["reasons"] == [], rows[0]
    assert "late" in rows[1]["reasons"], rows[1]
    assert "squeezed" in rows[2]["reasons"], rows[2]
    assert "long" in rows[3]["reasons"], rows[3]
    assert "wps" in rows[4]["reasons"], rows[4]
    # 关掉 wps 阈值后不再报 wps
    rows2 = la.analyze_rows(cues, evs, {"wps": 99.0})
    assert "wps" not in rows2[4]["reasons"], rows2[4]
    assert rows[4]["flagged"] is True


# ---------------------------------------------------------------- B 局部 DP 匹配

def test_match_high_is_conservative():
    cues = [
        _cue(1, 10.0, 11.5, "First clean line here"),
        _cue(2, 12.5, 14.0, "Second line needs shift"),
        _cue(3, 25.0, 26.5, "Third has overlap issue"),
    ]
    raw = [
        {"start": 10.2, "end": 10.4, "text": "First"},
        {"start": 10.4, "end": 10.65, "text": "clean"},
        {"start": 10.65, "end": 10.9, "text": "line"},
        {"start": 10.9, "end": 11.7, "text": "here"},
        {"start": 14.0, "end": 14.2, "text": "Second"},
        {"start": 14.2, "end": 14.4, "text": "line"},
        {"start": 14.4, "end": 14.6, "text": "needs"},
        {"start": 14.6, "end": 15.5, "text": "shift"},
        {"start": 24.0, "end": 24.2, "text": "Third"},
        {"start": 24.2, "end": 24.4, "text": "has"},
        {"start": 24.4, "end": 24.6, "text": "overlap"},
        {"start": 24.6, "end": 25.3, "text": "issue"},
    ]
    toks = la.normalize_asr_tokens(raw)
    res = {r["idx"]: r for r in la.match_cues_to_asr(cues, toks)}
    assert res[1]["matched"] and res[1]["confidence"] == "high", res[1]
    assert abs(res[1]["new_start"] - 10.2) < 0.02 and abs(res[1]["new_end"] - 11.7) < 0.02, res[1]
    # 位移 1.5s > high_max_delta 0.5s → 只能 low
    assert res[2]["matched"] and res[2]["confidence"] == "low", res[2]
    # 位移 1.0–1.2s → low
    assert res[3]["matched"] and res[3]["confidence"] == "low", res[3]
    # 缺一个词（coverage < 0.95）不能 high
    toks2 = la.normalize_asr_tokens([{"start": 10.2, "end": 10.4, "text": "First"},
                                      {"start": 10.4, "end": 10.65, "text": "clean"},
                                      {"start": 10.9, "end": 11.7, "text": "here"}])
    r2 = la.match_cues_to_asr(cues[:1], toks2)[0]
    assert r2["matched"] and r2["confidence"] == "low", r2


# ---------------------------------------------------------------- C finalize

def test_finalize_high_first_and_conflict_kept():
    cues = [_cue(1, 10.0, 11.0, "Alpha beta gamma"),
            _cue(2, 11.2, 12.2, "Delta epsilon zeta")]
    props = [
        {"idx": 1, "new_start": 10.0, "new_end": 11.15, "coverage": 1.0,
         "exact_ratio": 1.0, "confidence": "high", "region": "R01"},
        # low 的起点会撞上 high 结算后的 #1 终点（11.15 + 0.04 > 10.8）
        {"idx": 2, "new_start": 10.8, "new_end": 12.0, "coverage": 0.8,
         "exact_ratio": 0.8, "confidence": "low", "region": "R01"},
    ]
    fixes, rejected = la.finalize_proposals(cues, props)
    by = {f["idx"]: f for f in fixes}
    assert 1 in by and abs(by[1]["new_end"] - 11.15) < 1e-6, by
    assert by[1].get("confidence") == "high"
    # 冲突 low 不丢弃：保留 ASR 原始锚定时间并标 conflict
    assert 2 in by, by
    assert by[2].get("conflict") == "overlap_conflict", by[2]
    assert abs(by[2]["new_start"] - 10.8) < 1e-6 and abs(by[2]["new_end"] - 12.0) < 1e-6, by[2]
    assert any(r["idx"] == 2 and r.get("kept_as_conflict") for r in rejected), rejected


# ---------------------------------------------------------------- D gaps

def test_detect_gaps_requires_both_thresholds():
    cues = [_cue(1, 0.0, 2.0, "Hello world")]
    toks = la.normalize_asr_tokens([
        {"start": 0.5, "end": 0.9, "text": "Hello"},
        # 0.4s 的碎片：时长不足 0.8s（即使有 2 词）也不能报缺句
        {"start": 2.5, "end": 2.7, "text": "no"},
        {"start": 2.7, "end": 2.9, "text": "way"},
        # 真缺句 3.7–5.2（与碎片间隔 0.8s > pause 0.65s，拆成独立 run）
        {"start": 3.7, "end": 4.1, "text": "Missing"},
        {"start": 4.15, "end": 4.6, "text": "sentence"},
        {"start": 4.65, "end": 5.2, "text": "here"},
    ])
    gaps = la.detect_gaps(cues, toks)
    assert len(gaps) == 1, gaps
    g = gaps[0]
    assert g["id"] == "gap_01" and g["before_idx"] == 1, g
    assert abs(g["start"] - 3.7) < 0.02 and abs(g["end"] - 5.2) < 0.02, g
    assert g["asr_en"].lower() == "missing sentence here", g
    assert g["proposed_zh"] == "" and g["status"] == "pending", g


# ---------------------------------------------------------------- E 改时间

def test_apply_local_fixes_sync_verify():
    d = tempfile.mkdtemp()
    try:
        ass, srt, _, _ = _fixture(d)
        wd = os.path.join(d, "work")
        orig_ass = open(ass, encoding="utf-8").read()
        orig_srt = open(srt, encoding="utf-8").read()
        cues = la.load_cues(ass)
        snap = [dict(c) for c in cues]
        f1 = {
            "idx": 1, "old_start": cues[0]["start"], "old_end": cues[0]["end"],
            "new_start": 1.10, "new_end": 2.60, "text_key": cues[0]["text_key"],
            "text": cues[0]["text"], "confidence": "high",
        }
        # dry-run 不写盘
        r0 = la.apply_local_fixes(ass_path=ass, srt_path=srt, fixes=[f1], write=False, work_dir=wd)
        assert r0["written"] is False
        assert open(ass, encoding="utf-8").read() == orig_ass
        # 写盘
        r1 = la.apply_local_fixes(ass_path=ass, srt_path=srt, fixes=[f1], write=True, work_dir=wd)
        assert r1["written"] is True and r1["n_fixes"] == 1, r1
        txt_ass = open(ass, encoding="utf-8").read()
        txt_srt = open(srt, encoding="utf-8").read()
        assert txt_ass.count("0:00:01.10,0:00:02.60") == 2, txt_ass   # 英文 + 中文同步
        assert "{\\be3}Clean line one is here" in txt_ass
        assert "00:00:01,100 --> 00:00:02,600" in txt_srt, txt_srt
        # 文本未被改
        new_cues = la.load_cues(ass)
        assert [c["text_key"] for c in new_cues] == [c["text_key"] for c in snap]
        # log/backup
        log_p = os.path.join(wd, "log.jsonl")
        entries = [json.loads(x) for x in open(log_p, encoding="utf-8") if x.strip()]
        assert entries[-1]["action"] == "retime_local", entries[-1]
        assert os.path.exists(r1["backups"][ass]) and os.path.exists(r1["backups"][srt])
        # verify
        vr = la.verify_files(ass_path=ass, srt_path=srt, snapshot=snap)
        assert vr["ok"], vr["failures"]
        assert vr["cues"] == 5 and vr["inserted"] == 0, vr
    finally:
        shutil.rmtree(d)


def test_apply_rejects_overlap():
    d = tempfile.mkdtemp()
    try:
        ass, srt, spans, _ = _fixture(d)
        cues = la.load_cues(ass)
        bad = {"idx": 1, "old_start": cues[0]["start"], "old_end": cues[0]["end"],
               "new_start": 2.0, "new_end": 3.5, "text_key": cues[0]["text_key"],
               "confidence": "low"}
        raised = False
        try:
            la.apply_local_fixes(ass_path=ass, srt_path=srt, fixes=[bad], write=True,
                                 work_dir=os.path.join(d, "work"))
        except SystemExit as e:
            raised = "重叠" in str(e) or "间隙" in str(e) or "校验失败" in str(e)
        assert raised, "重叠修正应被拒绝"
    finally:
        shutil.rmtree(d)


# ---------------------------------------------------------------- F 补缺句

def test_fill_gaps_bilingual_and_renumber():
    d = tempfile.mkdtemp()
    try:
        ass, srt, _, en = _fixture(d)
        wd = os.path.join(d, "work")
        snap = [dict(c) for c in la.load_cues(ass)]
        gap = {"id": "gap_01", "start": 7.0, "end": 8.2, "asr_en": "A missing line here",
               "proposed_zh": "这里缺了一行", "before_idx": 3, "after_idx": 4,
               "status": "pending"}
        # 缺译文拒绝
        g_nozh = dict(gap, proposed_zh="")
        raised = False
        try:
            la.apply_gap_fills(gaps=[g_nozh], ass_path=ass, srt_path=srt, write=True, work_dir=wd)
        except SystemExit as e:
            raised = "proposed_zh" in str(e)
        assert raised, "缺草稿译文的 gap 应拒绝"
        # dry-run 不写盘
        orig = open(ass, encoding="utf-8").read()
        r0 = la.apply_gap_fills(gaps=[gap], ass_path=ass, srt_path=srt, write=False, work_dir=wd)
        assert r0["written"] is False and open(ass, encoding="utf-8").read() == orig
        # 写盘
        r1 = la.apply_gap_fills(gaps=[gap], ass_path=ass, srt_path=srt, write=True, work_dir=wd)
        assert r1["written"] is True and r1["n_inserted"] == 1, r1
        txt_ass = open(ass, encoding="utf-8").read()
        assert "{\\be3}A missing line here" in txt_ass, txt_ass
        assert "{\\be3}这里缺了一行" in txt_ass, txt_ass
        assert txt_ass.count("0:00:07.00,0:00:08.20") == 2, txt_ass
        new_cues = la.load_cues(ass)
        assert len(new_cues) == 6 and new_cues[3]["idx"] == 4, new_cues
        assert "missing line" in new_cues[3]["text_key"], new_cues[3]
        # SRT 插入并重编号：第 4 条是缺句，第 5/6 条顺延
        blocks = open(srt, encoding="utf-8").read()
        assert "\n4\n00:00:07,000 --> 00:00:08,200\nA missing line here\n" in blocks, blocks
        assert "\n5\n00:00:09,000 --> 00:00:10,400\nFourth line after gap\n" in blocks, blocks
        assert "\n6\n" in blocks and "\n7\n" not in blocks, blocks
        log_entries = [json.loads(x) for x in open(os.path.join(wd, "log.jsonl"),
                                                  encoding="utf-8") if x.strip()]
        assert log_entries[-1]["action"] == "insert_local_cue", log_entries[-1]
        vr = la.verify_files(ass_path=ass, srt_path=srt, snapshot=snap)
        assert vr["ok"], vr["failures"]
        assert vr["inserted"] == 1 and vr["cues"] == 6, vr
    finally:
        shutil.rmtree(d)


def test_fill_gap_rejects_overlap():
    d = tempfile.mkdtemp()
    try:
        ass, srt, _, _ = _fixture(d)
        gap = {"id": "gap_01", "start": 1.5, "end": 2.8, "asr_en": "Overlaps line one",
               "proposed_zh": "重叠", "before_idx": 1, "after_idx": 2, "status": "pending"}
        raised = False
        try:
            la.apply_gap_fills(gaps=[gap], ass_path=ass, srt_path=srt, write=False,
                               work_dir=os.path.join(d, "work"))
        except SystemExit as e:
            raised = True
        assert raised, "与现有字幕重叠的 gap 应拒绝"
    finally:
        shutil.rmtree(d)


# ---------------------------------------------------------------- G 回滚

def _run(script, args):
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    p = subprocess.run([sys.executable, os.path.join(SCRIPTS, script)] + args,
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env, cwd=SKILL_ROOT)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def test_revert_two_batches():
    d = tempfile.mkdtemp()
    try:
        ass, srt, _, _ = _fixture(d)
        wd = os.path.join(d, "work")
        orig_ass = open(ass, encoding="utf-8").read()
        orig_srt = open(srt, encoding="utf-8").read()
        cues = la.load_cues(ass)
        f1 = {"idx": 1, "old_start": cues[0]["start"], "old_end": cues[0]["end"],
              "new_start": 1.10, "new_end": 2.60, "text_key": cues[0]["text_key"],
              "confidence": "high"}
        la.apply_local_fixes(ass_path=ass, srt_path=srt, fixes=[f1], write=True, work_dir=wd)
        after_retime_ass = open(ass, encoding="utf-8").read()
        gap = {"id": "gap_01", "start": 7.0, "end": 8.2, "asr_en": "A missing line here",
               "proposed_zh": "这里缺了一行", "before_idx": 3, "after_idx": 4,
               "status": "pending"}
        la.apply_gap_fills(gaps=[gap], ass_path=ass, srt_path=srt, write=True, work_dir=wd)
        assert open(ass, encoding="utf-8").read() != after_retime_ass
        # revert #1：撤销补行（ASS+SRT 同一批次一起退）
        rc1, out1 = _run("align_patch.py", ["--sub", ass, "--sub", srt, "--revert",
                                            "--work-dir", wd])
        assert rc1 == 0, out1
        assert open(ass, encoding="utf-8").read() == after_retime_ass, out1
        assert "00:00:07,000" not in open(srt, encoding="utf-8").read()
        # revert #2：撤销改时，回到原始备份
        rc2, out2 = _run("align_patch.py", ["--sub", ass, "--sub", srt, "--revert",
                                            "--work-dir", wd])
        assert rc2 == 0, out2
        assert open(ass, encoding="utf-8").read() == orig_ass
        assert open(srt, encoding="utf-8").read() == orig_srt
        # 没有更多可撤销项
        rc3, _ = _run("align_patch.py", ["--sub", ass, "--revert", "--work-dir", wd])
        assert rc3 != 0, "第三次 revert 应提示没有可撤销记录"
        log_entries = [json.loads(x) for x in open(os.path.join(wd, "log.jsonl"),
                                                  encoding="utf-8") if x.strip()]
        rev = [e for e in log_entries if e.get("action") == "revert_curve"]
        assert [e.get("reverted_action") for e in rev] == [
            "insert_local_cue", "insert_local_cue", "retime_local", "retime_local"], rev
    finally:
        shutil.rmtree(d)


# ---------------------------------------------------------------- H CLI 冒烟

def test_cli_pipeline_smoke():
    d = tempfile.mkdtemp()
    try:
        ass, srt, _, _ = _fixture(d, n=4)
        json3 = os.path.join(d, "E01.en.json3")
        json.dump({"events": []}, open(json3, "w", encoding="utf-8"))
        run = os.path.join(d, "run")
        wd = os.path.join(d, "work")
        # audit
        rc, out = _run("local_align.py", ["audit", "--sub", ass, "--srt", srt,
                                          "--json3", json3, "--run-dir", run,
                                          "--work-dir", wd])
        assert rc == 0, out
        for fn in ("meta.json", "cues.json", "rows.json", "regions.json",
                   "jobs.json", "gap_jobs.json"):
            assert os.path.exists(os.path.join(run, fn)), fn
        # 构造 ASR：第 1 行 + 空档 7.0–8.2
        asr = [
            {"id": "R01", "w_start": 1.0, "w_end": 2.4, "text": "Clean line one is here",
             "items": [
                 {"text": "Clean", "start": 1.2, "end": 1.4},
                 {"text": "line", "start": 1.4, "end": 1.6},
                 {"text": "one", "start": 1.6, "end": 1.8},
                 {"text": "is", "start": 1.8, "end": 2.0},
                 {"text": "here", "start": 2.0, "end": 2.4},
                 {"text": "A", "start": 7.0, "end": 7.3},
                 {"text": "missing", "start": 7.3, "end": 7.7},
                 {"text": "line", "start": 7.7, "end": 8.2},
             ]},
        ]
        json.dump(asr, open(os.path.join(run, "asr_slices.json"), "w", encoding="utf-8"))
        rc, out = _run("local_align.py", ["propose", "--run-dir", run, "--work-dir", wd])
        assert rc == 0, out
        for fn in ("fixes.json", "gaps.json", "gaps.md", "review.md", "proposals.json"):
            assert os.path.exists(os.path.join(run, fn)), fn
        gdoc = json.load(open(os.path.join(run, "gaps.json"), encoding="utf-8"))
        assert len(gdoc["gaps"]) == 1, gdoc
        gid = gdoc["gaps"][0]["id"]
        # 缺草稿译文时 fill-gaps 拒绝
        rc, out = _run("local_align.py", ["fill-gaps", "--run-dir", run, "--work-dir", wd,
                                          "--ids", gid, "--write"])
        assert rc != 0 and "proposed_zh" in out, out
        # 填草稿译文后 dry-run → write → verify
        gdoc["gaps"][0]["proposed_zh"] = "这里缺了一行"
        json.dump(gdoc, open(os.path.join(run, "gaps.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        rc, out = _run("local_align.py", ["fill-gaps", "--run-dir", run, "--work-dir", wd,
                                          "--ids", gid])
        assert rc == 0 and "[dry-run]" in out, out
        rc, out = _run("local_align.py", ["fill-gaps", "--run-dir", run, "--work-dir", wd,
                                          "--ids", gid, "--write"])
        assert rc == 0 and "已写入" in out, out
        rc, out = _run("local_align.py", ["verify", "--run-dir", run, "--work-dir", wd])
        assert rc == 0, out
        vr = json.load(open(os.path.join(run, "verify_report.json"), encoding="utf-8"))
        assert vr["ok"] is True and vr["inserted"] == 1, vr
        # 补行后 apply 应因条数与快照不一致而拒绝（顺序硬约束）
        fdoc = json.load(open(os.path.join(run, "fixes.json"), encoding="utf-8"))
        if fdoc.get("fixes"):
            rc, out = _run("local_align.py", ["apply", "--run-dir", run, "--work-dir", wd,
                                              "--auto", "--write"])
            assert rc != 0 and "不一致" in out, out
    finally:
        shutil.rmtree(d)


if __name__ == "__main__":
    print("== 局部对轴 local_align 回归 ==")
    for name, fn in [
        ("json3 event 边界（dDurationMs/tDurationMs）", test_json3_event_boundaries),
        ("J1 筛疑 flags", test_analyze_flags),
        ("局部 DP 匹配 high 保守规则", test_match_high_is_conservative),
        ("finalize：high 先行 + low 冲突保留", test_finalize_high_first_and_conflict_kept),
        ("detect_gaps 双阈值 + 真缺句", test_detect_gaps_requires_both_thresholds),
        ("apply_local_fixes：同步/校验/log", test_apply_local_fixes_sync_verify),
        ("apply_local_fixes：重叠拒绝", test_apply_rejects_overlap),
        ("fill-gaps：双语插入/SRT 重编号/verify", test_fill_gaps_bilingual_and_renumber),
        ("fill-gaps：重叠拒绝", test_fill_gap_rejects_overlap),
        ("revert：连续撤销补行与改时", test_revert_two_batches),
        ("CLI 冒烟：audit→propose→fill-gaps→verify", test_cli_pipeline_smoke),
    ]:
        test(name, fn)
    print("\n通过 %d / 失败 %d" % (PASS, FAIL))
    sys.exit(1 if FAIL else 0)