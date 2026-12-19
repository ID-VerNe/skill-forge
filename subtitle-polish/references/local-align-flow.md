# 对轴模式 · 局部精修子流程（json3 导引 J0→J6）

本文件是 `align-flow.md`（A0→A5）的**并存子流程**，解决的是「整集偏差不大，但逐条看
有局部错位、缺句或时间戳混乱」的情况。

- **不替换 A0→A5**：整集线性漂移、阶跃偏移、测轴结案仍走 `align_audit` / `align_patch`。
- **只在显式触发时启用**：用户说「局部对轴」「json3 对轴」才走本流程。普通
  「对轴 / 打轴 / 对齐 / 测轴」仍走 `align-flow.md` 的 A0→A5。
- **硬输入**：至少一条目标字幕（ASS 优先，或 SRT）+ 配套 `.en.json3`。缺 json3 就停，
  不要拿猜的 event 边界筛疑。
- **不碰文本**：时间修正只动时间字段；缺句另走独立 `fill-gaps` 批次。
- **不直接 Edit ASS/SRT**：所有写盘走脚本，自动备份、记 `log.jsonl`、使时间轴凭据失效。

本流程用到的脚本：

| 脚本 | 作用 |
|---|---|
| `scripts/local_align.py` | 主入口：`audit` / `slice` / `propose` / `apply` / `fill-gaps` / `verify` |
| `scripts/qwen_asr_slice.py` | 切片 ASR + 强制对齐 worker（在独立 Qwen 环境跑，由 `slice` 子进程调用） |
| `scripts/align_patch.py` | `--revert` 撤销最近一次 `retime_local` / `insert_local_cue` 批次 |
| `scripts/lib/local_align.py` | 纯函数底座（无音频/模型依赖，主环境只需 `pysubs2`） |

---

## 读哪里

| 想知道 | 去哪 |
|---|---|
| 筛疑字段、region、匹配与置信度、缺句判定 | 本文件 §J1–J4 + `scripts/lib/local_align.py` 的 `DEFAULT_FLAGS` / `DEFAULT_MATCH` / `DEFAULT_GAP` |
| 模型与解释器参数、CUDA 硬门 | 本文件 §J3 + `scripts/lib/align_device.py` |
| 凭据失效与重验 | `references/timeline-credential.md` |
| 整集偏移/复测/凭据结案 | `references/align-flow.md`、`references/align-audit.md` |

**核心原则：json3 只用来「筛疑」，不用来「定时间」。**
json3 event 级 `tStartMs/tDurationMs` 用来找可疑行；event 内的 `tOffsetMs` 是线性插值，
**绝不能**当最终时间。最终时间只来自局部切片的 Qwen3-ASR + Qwen3-ForcedAligner 词级结果。

---

## J0. 前置检查与工作目录

1. 确认触发词：「局部对轴 / json3 对轴」。否则退回 A0→A5。
2. 确认三件输入：`<ASS 或 SRT>`、配套 `<name>.en.json3`、片源或已抽好的 16k 单声道 wav。
   ASS 与 SRT 同名同目录时 `audit` 会自动探测 SRT 并同步改两边；不需要同步时加 `--no-srt-sync`。
3. 确认节点：本流程适合「整集大致对、局部错位/缺句」；若整集线性漂移明显（如整集偏 2.9 秒），
   先走 A0→A5，不要拿局部精修硬扛系统性偏移。
4. 工作目录默认 `.subtitle-polish/local-align/`；`--work-dir` 默认 `.subtitle-polish`（放 log/备份/凭据）。
   **正式工作与测试都建议把 `--work-dir` 明确传成当前项目根**，避免把记录写到别处。

```bash
python scripts/local_align.py audit \
  --sub "<sub.ass>" --srt "<sub.srt>" --json3 "<sub.en.json3>" \
  [--media "<source.mp4>"] --run-dir "<run-dir>" --work-dir "<work-dir>"
```

---

## J1–J2. 审计（`audit`）——只读，不加载音频与模型

`audit` 做三件事：

1. **筛疑（J1）**：把字幕行与 json3 event 文本做词级对齐，用下列信号标 `flagged`：
   - `late` / `early`：行起点相对 json3 event 的 `ds = start - event.t0` 越界（默认 `ds >= 0.30` / `ds <= -0.45`）；
   - `high_cps`：字符/秒 ≥ 35；
   - `wps`（词/秒）：≥ 5 个词且 ≥ 6.5 词/秒，抓被塞进过短时段的长句/坏 event；
   - `squeezed`：时长 ≤ 0.401s 且字符数达标；
   - `long_dur`：单行 ≥ 7s；
   - json3 `de = event.t1 - cue.end` 也写入行分析，供报告查看。
   > 这些只是**筛疑规则**，不是结论；一条行可能命中多个原因。
2. **合并 region（J2）**：疑点行之间最多隔 3 条未报警行、或时间间隔 ≤ 6s 就归入同一 region；
   region 前后各带 1 条字幕、并外扩 1.5s 音频；每个 region 单独记录窗口 `w_start/w_end`。
3. **规划切片任务**：region 超 55s 自动拆段成 `jobs.json`；另按字幕空档规划 `gap_jobs.json`
   （≥2s 的空档各切一小段，专门查「语音有、字幕没有」的缺句）。

产物（都在 `--run-dir`）：`meta.json`、`cues.json`（带 `text_key` 的审计快照）、`rows.json`、
`regions.json`、`jobs.json`、`gap_jobs.json`、`audit.json`。

`audit` 结束时打印疑点数、region 数、切片总秒数、缺句补探窗口，并给出下一步 `slice` 命令。
若疑点为 0，仍可跑 gap 窗口；确实没有 `jobs/gap_jobs` 时 `slice` 会提示不需要跑 ASR。

> 常用阈值覆盖参数：`--squeeze-dur --squeeze-chars --high-cps --early --late --long-dur --wps --wps-words --max-chunk`。
> 除非有明确理由，不要为了让疑点变少而放宽默认阈值。

---

## J3. 局部切片 ASR（`slice`）——需要 Qwen 环境 + CUDA

**主环境不跑模型。** `local_align.py slice` 在主环境完成：参数解析、音频抽取（给 `--media` 时
用 ffmpeg 抽 16k 单声道 wav）、任务缓存、调用 worker；真正的 Qwen3-ASR + 强制对齐在独立解释器里跑。

所需参数（**全部参数化，不写死个人目录**）：

| 参数 | 环境变量 | 说明 |
|---|---|---|
| `--qwen-python` | `QWEN_PYTHON` / `WHISPERX_PYTHON` / `WHISPERX_HOME` | 带 CUDA + `torch` + `qwen_asr` + `soundfile` 的 python.exe；`WHISPERX_HOME` 会找 `<home>/python_embed/python.exe` |
| `--asr-model` | `QWEN_ASR_MODEL` | Qwen3-ASR 模型目录（本地 snapshot 目录） |
| `--aligner-model` | `QWEN_ALIGNER_MODEL` | Qwen3-ForcedAligner 模型目录 |

```bash
python scripts/local_align.py slice \
  --run-dir "<run-dir>" --work-dir "<work-dir>" \
  --audio "<audio16k.wav>"            # 或 --media "<source.mp4>" 自动抽 wav
  [--which all|region|gap|post]       # 默认 all = region + 初始 gap 窗口
  --qwen-python "<qwen python>" \
  --asr-model "<qwen3-asr dir>" --aligner-model "<qwen3-aligner dir>" \
  [--language English] [--chunk 55] [--context "..."]
```

规则：

- **CUDA 硬门**：主环境先探测一次、worker 内再验一次；无 CUDA 默认**直接失败**，只有显式
  `--allow-cpu` 才放行。不要为了绕过报错偷偷退回 CPU。
- worker 每个 job 内再按 `--chunk`（默认 55s）硬切；输出 `items[].start/end` 已加回切片偏移，
  是**原始音频全局秒数**，可直接和字幕时间比较。
- 结果落 `<run-dir>/asr_slices.json`；每个 job 同时写 `asr_cache/<id>.json`。重跑默认命中缓存
  （按 job 时间、音频文件元数据、模型路径、语言、chunk 校验）；`--no-cache` 强制重跑。
- 切片范围 = 疑点 region + 空档 gap 窗口，**不是全量跑**。长片通常只跑几十秒到十几分钟音频。
- 中途失败/中断后直接重跑相同命令，已完成的切片会保留并续跑剩余任务。

产物：`asr_slices.json`（数组，每条 `{id,w_start,w_end,text,items:[{text,start,end}],elapsed}`）、
`audio/`（如从 media 抽 wav）、`asr_cache/`。

---

## J4. 提案（`propose`）——只报告、不改盘

```bash
python scripts/local_align.py propose --run-dir "<run-dir>" --work-dir "<work-dir>" \
  [--asr "<asr_slices.json>"] [--no-gaps]
```

做什么：

1. 把 ASR 词级结果规整成 token 流（小写、去标点、统一撇号）。
2. **只在每个 region 窗口内**，对与其重叠的字幕行做**逐行局部 DP 匹配**（旧时间前后各 ±4s 搜索，
   exact/前缀/相似度打分）；行首/行尾漏词优先借用窗口内相邻 ASR 词，借不到才按 0.22s/词外推。
   不靠全局 LCS——后者在真实数据上置信度不可靠。
3. **置信度规则（保守，不要放宽）**：
   - `high` 必须同时满足：`coverage >= 0.95`、`exact_ratio >= 0.95`、首尾词都精确命中且词数 ≥ 2、
     单边最大位移 `<= 0.50s`、新旧时长比在 `0.70–1.40`、不压相邻旧字幕、时长合法。
   - 其余匹配都降为 `low`，只供人工复核；大位移、缺词、近似匹配不自动写。
   - `high` 先行结算并更新盘面；`low` 只与「high 结算后的盘面」比较。`low` 若与邻行冲突**不丢弃**：
     保留 ASR 原始锚定时间并标 `conflict: "overlap_conflict"`（review.md 标 ⚠ 需成组核对）；
     单独选中这条会被 `apply` 的间隙/时长校验拦截。
4. **缺句检测（gaps）**：在「套用所有已匹配时间提案后的内存时间轴」上找没有被任何字幕认领的
   ASR 词段；连续词 ≥ 2 且时长 ≥ 0.8s、词间停顿 > 0.65s 断开；且不能与紧邻字幕文本高度重合
   （≥80%，那通常是错位行被重复识别而不是缺句）。
5. 产出：
   - `fixes.json`：`fixes[]`（每条含 `idx old_start old_end new_start new_end text text_key
     confidence coverage exact_ratio max_delta delta_s region status adjusted`，冲突条带 `conflict`）
     + `rejected[]`（重叠/过短被拒，或 `kept_as_conflict`）。
   - `gaps.json` / `gaps.md`：缺句候选（`id start end asr_en words before_idx after_idx
     proposed_zh status`）。
   - `review.md`：高置信表、低置信表（含 Δ起/Δ止、冲突标记）、被拒、筛疑但未匹配（仍需人工听审）、
     缺句表、region 概览。
   - `proposals.json`：全量匹配调试数据。

**草稿译文（默认动作）**：`gaps.json` 里 `proposed_zh` 初始为空。助手在复核 `gaps.md` 时，
按上下文为每条可确认的缺句写一条**草稿中文译文**填入 `gaps.json` 的 `proposed_zh`（不写盘字幕）。
如希望报告中显示草稿，可重跑一次 `propose`——它会按时间重叠保留旧 `gaps.json` 里的 `proposed_zh`。
**不要把「字幕行存在但 ASR 文本不同」当成缺句**；也不允许编造空译文的行。

**复核规则**：

- `high` 仍需扫一遍 `review.md`；`low` 必须逐条（或成组）人工核对 ASR 词级证据后再决定是否 `--ids`。
- `conflict` 行不要单条选；要么把相邻几条一起核对后成组选，要么跳过。
- 筛疑但未匹配的行列入「仍需人工听审」，流程不能静默地把它们当已解决。
- 不写文本修正（文本问题归自动审校模式）。

---

## J5a. 改时间（`apply`）——默认 dry-run

```bash
# 先预览（不加 --write）
python scripts/local_align.py apply --run-dir "<run-dir>" --work-dir "<work-dir>" --auto
python scripts/local_align.py apply --run-dir "<run-dir>" --work-dir "<work-dir>" --ids 137,140

# 确认后写盘
python scripts/local_align.py apply --run-dir "<run-dir>" --work-dir "<work-dir>" --auto --write
python scripts/local_align.py apply --run-dir "<run-dir>" --work-dir "<work-dir>" --ids 137,140 --write
```

选择口径三选一（不能同时给）：`--auto`（只选 `confidence=high` 且 `status=candidate`）、
`--ids`（逐条确认；含已 apply 的会报错）、`--all`（全部 candidate，**只能用于人工已逐条复核过的盘面**）。

写盘前硬校验：

- 必须与 `cues.json` 审计快照条数一致、每行 `text_key` 一致（防旧序号改错行）；
- 每条 fix 的 `old_start/old_end` 与当前盘面差 ≤ 0.021s，否则要求重跑 audit/propose；
- 选中集合在内存里模拟后不能重叠、不能小于 `min_gap`（默认 0.04s）或 `min_dur`（默认 0.10s）；
- ASS 英文轨与中文配对行必须成对；ASS↔SRT 条数和文本顺序必须一致才同步改。

写盘时：只改时间字段（ASS 英文行 + 对应中文行同步；SRT 时间行同步），文本/样式/字节原样；
自动备份 `.bak`、写 `log.jsonl`（`action=retime_local`）、`backups.jsonl`，使时间轴凭据失效。

写盘后 `apply` 会：

- 更新 `fixes.json` 中已改行的 `status=applied / batch_id`，并在 `apply_history` 追加记录；
- 刷新 `gaps.json` 的锚点，并在改时后暴露新空档时生成 `gap_jobs_post.json`（提示可跑
  `slice --which post` → `propose` 二次查缺句；异常只 warn 不阻断）。

**已知顺序约束**：

- 补过缺句后条数变化，`apply` 会因快照条数不一致而拒绝——所以**先完成全部改时批次，最后补行**。
- 若 `apply` 后想再查一批改时：先重跑 `audit`（再 `slice`/`propose`），不要直接在旧
  `fixes.json` 上二次 `propose`（会丢失 `apply_history`，且旧提案基于原始时间）。
- 改完时间后建议看一眼 `gap_jobs_post.json`；要查暴露空档就跑 `slice --which post` 后重跑 `propose`。

---

## J5b. 补缺句（`fill-gaps`）——独立批次，默认 dry-run

**顺序：所有改时批次完成 → 最后补行。** 补行是独立的 `insert_local_cue` 批次，可单独回滚，
会使凭据失效。

1. 复核 `gaps.md`；给确认要补的条目在 `gaps.json` 填 `proposed_zh`（默认由助手按上下文给
   草稿译文，用户可改）。`--ids/--all` 缺少 `proposed_zh` 会直接拒绝。
2. 先预览，再 `--write`：

```bash
python scripts/local_align.py fill-gaps --run-dir "<run-dir>" --work-dir "<work-dir>" --ids gap_01
python scripts/local_align.py fill-gaps --run-dir "<run-dir>" --work-dir "<work-dir>" --ids gap_01 --write
# 整批确认（用户明确确认全部 pending）：
python scripts/local_align.py fill-gaps --run-dir "<run-dir>" --work-dir "<work-dir>" --all --write
```

写盘前校验：`asr_en` 与 `proposed_zh` 非空、时长 ≥ 0.10s、与该 gap 前后字幕保持 `min_gap`、
不与当前任何字幕重叠、锚点相邻（`before_idx` 与 `after_idx` 连续）、同批 gap 之间不重叠；
不满足直接拒绝。写盘行为：

- ASS：按锚点行的样式模板插入**英文 + 中文一对 Dialogue 行**（保留模板前导特效标签如 `{\be3}`），
  中文轨必须存在；
- SRT：按锚点插入英文块并**全文件重编号**；
- 记账 `action=insert_local_cue`，在 `gaps.json` 标 `status=filled / fill_batch_id / filled_idx`。

**自动补缺句的硬门**：只有用户**明确要求**「无人值守全自动审校 / 无监管自动审校」时，才允许用
`--auto-fill-gaps --write`；它是独立于 `--auto` 的第二开关，普通流程一律 `--ids` 或 `--all`
人工确认。自动补时跳过缺 `proposed_zh` 或无效的 gap（不自动编造空译文），结构硬校验不跳过。

---

## J6. 校验与结案（`verify`）

```bash
python scripts/local_align.py verify --run-dir "<run-dir>" --work-dir "<work-dir>" [--media "<source>"]
```

结构检查（全 PASS 才算过）：可读到字幕、单条时长、无重叠、最小间隙、**原字幕文本未改**
（原 `text_key` 序列是当前序列的有序子序列，允许中间插行）、条数未意外减少、ASS 英中成对、
ASS↔SRT 条数/时间一致（差 ≤ 0.011s）。结果写 `verify_report.json`。

时间轴凭据：改时/补行已使旧凭据失效，`verify` 显示 `UNVERIFIED` 属预期——**必须如实报告
「局部改动后整集凭据已失效」**，不能写成全部通过。需要重新结案时按 `align-flow.md` 跑
`align_audit --sub <ass> --media <片源> --write-credential` 重出凭据（是否值得整集重测按用户
要求决定）。只改时间不改文本的流程不需要跑 `cross_check`（文本未动）。

`verify` 退出码：0 = 结构全 PASS；2 = 有结构失败，必须处理后再交。

### 回滚

```bash
python scripts/align_patch.py --sub "<ass>" --sub "<srt>" --revert --work-dir "<work-dir>"
```

从 `.bak` 还原**最近一次**文件级时间轴动作（`retime_curve` / `retime_local` / `insert_local_cue`），
写 `log.jsonl`（`action=revert_curve`，带 `reverted_action/reverted_batch` 防重复撤销）并再次使凭据失效。
撤销一个批次要把 ASS 与 SRT **在同一次调用里都传给 `--sub`**；连续撤销按批次从新到旧逐次执行。
不要用 `apply_fixes.py --rollback` 撤局部改时/补行。

---

## 监管轴：逐步（默认）与无人值守

| 阶段 | 逐步（默认） | 无人值守（仅显式要求「无人值守全自动审校 / 无监管自动审校」） |
|---|---|---|
| J0–J2 | 自动执行，报告疑点/region/窗口 | 同左 |
| J3 | 参数齐全则执行 | 同左 |
| J4 | 产出报告；助手补 `proposed_zh` 草稿 | 同左 |
| J5a | dry-run 预览给人看；确认后 `--ids` 或人工复核过的 `--all`；`--auto --write` 只写 high | 直接 `--auto --write`；**只写 high**，low/unmatched/conflict 全部留给人工报告 |
| J5b | 默认只报告 + 草稿；用户逐条/整批确认后写 | 助手补草稿后可用 `--auto-fill-gaps --write`（跳过无草稿项）；结构校验不跳过 |
| J6 | 跑 verify 并出报告 | 同左，并在最终报告列出所有未自动处理项（low/conflict/unmatched/无草稿 gap）与凭据 UNVERIFIED 状态 |

**禁止**：未收到用户的显式无人值守措辞时自行开启 `--auto-fill-gaps`；为多自动几条而放宽 `high` 阈值；
把低置信提案静默当已解决；自动编造空 `proposed_zh`；改文本或直接 Edit 字幕文件。

---

## 产物清单（`--run-dir` 内）

| 文件 | 说明 |
|---|---|
| `meta.json` / `cues.json` / `rows.json` / `regions.json` / `jobs.json` / `gap_jobs.json` / `audit.json` | J1–J2 审计与快照 |
| `asr_slices.json` + `asr_cache/` + `audio/` | J3 切片 ASR 结果与缓存 |
| `fixes.json` / `proposals.json` / `gaps.json` / `gaps.md` / `review.md` | J4 提案与复核报告 |
| `apply_report.json` / `gaps_fill_report.json` | J5 写盘/预览回执 |
| `gap_jobs_post.json` | 改时后暴露空档的补探窗口（可选二次切片） |
| `verify_report.json` | J6 结构校验与凭据状态 |

`.subtitle-polish/log.jsonl` 与 `backups.jsonl` 记录 `retime_local` / `insert_local_cue` 批次，
是所有回滚与跨流程台账的依据；不可手改。