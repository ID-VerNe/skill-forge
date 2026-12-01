# Color Palette · 从参考图到 Design Token

从 20 组精选配色参考图出发，检索、派生、微调，生成可直接消费的 5 种 token 产物。零 pip 依赖（数据层采样需 Pillow，运行期只用 stdlib）。

## 目录结构

```
color-palette/
├── SKILL.md                    # agent 调用约定（触发/CLI/回报/失败路径）
├── references/
│   ├── yahyavision-...-01..20.jpg  # 20 张原图（600×3762，每张 5 色带）
│   ├── palette-meta.json        # 人工判断层：情绪/场景标签、preferredMode、notes
│   ├── palettes.json            # 数据层：采样色阶 + light/dark tokens + 溯源
│   ├── palettes.css             # 派生产物：primitive + semantic 变量
│   └── palette-board.html       # 静态看板：20 组亮暗角色一览
├── scripts/
│   ├── extract_palettes.py      # JPG → 色阶采样 → tokens → 门禁 → 看板
│   ├── colour_ops.py            # OKLCH L/H 微调 / 品牌色重算 / ΔEok / 色域钳制
│   ├── palette_picker.py        # CLI + 本地 HTTP 服务（选色入口）
│   ├── palette_export.py        # 5 格式导出 + 对比度门禁
│   └── picker_store.py          # SQLite 方案历史 + 运行记录
├── web/                         # 交互页：三栏 UI + 四模板预览 + 压力栏
└── tests/                       # 单元测试 + 端到端
```

## 数据从哪来

所有色值都来自 `references/*.jpg` 的实测，不手写、不猜：

1. 每张图左侧有 5 条色带，`extract_palettes.py` 取每条色带的中位数颜色。
2. 20 个名称（Midnight Bloom … Aurora Night）在 `extract_palettes.py` 的 `NAMES` 中按顺序硬编码，与图序一一对应；不做 OCR。
3. `palette-meta.json` 是人工判断层：`tags` 下打 `hueFamily/tone/mood/moodZh/scenes`，顶层另有 `preferredMode` 与 `notes`。meta 不存色值。
4. `derive(stops, mode)` 分别派生 light/dark 两套 semantic 角色；角色带 `source`（stop 或 generated）溯源。
5. 所有下游（tokens.css、选色页、导出器）都从 `palettes.json` 读，不重新采样。

重建数据层：

```bash
python scripts/extract_palettes.py            # 重新采样并写 palettes.json/css/board
python scripts/extract_palettes.py --check    # 只校验门禁 + 产物新鲜度，不写盘
```

## 7 步实施总览

| 步骤 | 内容 | PR |
|---|---|---|
| S1 | 库层定稿：meta + 标签 + 亮暗成对派生 + 门禁 | #75 |
| S2 | CLI + SQLite 持久化 | #76 |
| S3 | 三栏选色页：筛选 + 候选 + 锁槽换槽 + 历史 | #77 |
| S4 | 四模板预览 + 对比度压力栏 | #78 |
| S5 | L/H 微调 + 品牌色重算 + `/api/preview` | #79 |
| S6 | 5 格式导出 + 对比度门禁 + override | #80 |
| S7 | SKILL.md + 端到端测试 + README | 本步 |

设计与逐条决策见 issue #74 的 S1–S7 追评。

## 怎么用

### 交互选色

```bash
python scripts/palette_picker.py --for dashboard --mode pair --out ./color-tokens
```

浏览器打开提示的本地地址，选 1–3 组配色，可锁槽换槽、调 L/H、给品牌色，点「确认并生成」后自动写 5 文件并退出。

### 直接出产物

```bash
python scripts/palette_picker.py --no-ui --palette steel-sky --mode pair \
  --out ./color-tokens --name "官网主题"
```

加品牌色：

```bash
python scripts/palette_picker.py --no-ui --palette midnight-bloom --brand '#0055FF'
```

### 对比度不达标时

```bash
# 1) 降到 AA 契约（只放松正文 7:1 -> 4.5:1，会记录 gateStandard=AA）
python scripts/palette_picker.py --no-ui --palette <slug> --contrast-standard AA

# 2) 明知不达标仍要生成（记录 runs.override=1）
python scripts/palette_picker.py --no-ui --palette <slug> --allow-weak-contrast
```

交互模式则在黄标横幅勾选「我了解对比度不达标」，或点「改为 AA 标准」按钮（仅当失败项能在 4.5:1 达标时出现）。三种路径都留痕：`AA` 记 `gateStandard`，override 记 `runs.override=1`。

## 5 种产物

| 文件 | 格式 | 说明 |
|---|---|---|
| `selection.json` | JSON | 完整契约；含 `tokens` / `contrast` / `gate` / `tweaks` / `brand` / `deltaE` / `outputs` |
| `tokens.css` | CSS | `:root` 里 primitive 仅作注释溯源；`[data-palette][data-mode]` 下 semantic + status |
| `tokens.json` | DTCG draft | 叶子 `{"$type":"color","$value":"#..."}`，分组 light/dark/status/gradient |
| `theme.css` | Tailwind v4 | `@theme { --color-* }` + `[data-mode="dark"]` 覆盖 |
| `tailwind.config.js` | Tailwind v3 | `module.exports = { theme: { extend: { colors: {...} } } }` 片段 |

只暴露 semantic + status + `--gradient-brand`。primitive 只在 `tokens.css` 注释里溯源，不作为可直接消费的变量。

### 版本假设

- **DTCG**：按 draft 风格的 `$type`/`$value` 产出；不同工具的 DTCG 版本对渐变类型支持不一，`gradient.brand` 以结构化对象给出，前端自行拼 `linear-gradient`。
- **Tailwind v4**：`@theme` 语法假设 v4；亮色为默认，暗色用 `[data-mode="dark"]` 覆盖。
- **Tailwind v3**：只产 `theme.extend.colors` 对象片段，供粘贴进现有 config；**未做构建集成**，不生成完整项目脚手架。

## 设计决策索引

| 决策 | 结论 | 理由 |
|---|---|---|
| 主路径 | 检索 + 派生，CLI + 读结果 | 20 组是起点不是终点 |
| 交互形式 | 本地 HTML + HTTP 监听回写 | 不用剪贴板，选完直接落盘 |
| 服务端 | stdlib `http.server` | 零 pip 依赖 |
| 选色粒度 | 整组 / 锁槽换槽 / L-H 微调 | 三层粒度 |
| 预览 | 四模板 + 压力栏 | Landing / Dashboard / Docs / Mobile |
| 对比度 | 硬门禁 + 可覆盖 | 409 + override 留痕 |
| 明暗 | 默认成对 | `pair` 模式同时出 light/dark |
| 标签 | 助手先打、用户审 | `palette-meta.json` |
| 微调维度 | L + H，chroma 锁定 | 避免破坏彩度平衡 |
| 品牌色 | 套原 L 阶梯重算 | 保留原色阶明暗节奏 |
| 状态色 | 固定通用集 | 不随 palette 漂移 |
| 导出层 | 只出 semantic + status + gradient | primitive 仅注释溯源 |
| 历史 | SQLite | 快速回填，轻量 |
| 界面语言 | 中文 + 英文术语 | 保留 token 名原文 |
| ΔE | ΔEok（OKLab 欧氏距离） | 不是 ΔE2000，如实标注 |

## 已知限制

- ΔEok 是 OKLab 欧氏距离，不等同于感知更准确的 ΔE2000；用于相对比较，不做绝对色差承诺。
- 品牌色极亮/极暗时，色域钳制可能削弱品牌辨识度；UI 会显示钳制提示与逐阶 ΔE，由使用者判断。
- 状态色固定通用集，不随所选配色变化；如需品牌化状态色需手动改 `tokens.css`。
- 渐变是 `reconstructed: true`，从色阶重建，非设计原值。

## 测试

```bash
cd color-palette
python -m unittest discover tests
node --check web/app.js && node --check web/preview.js
python scripts/extract_palettes.py --check
```

端到端测试在 `tests/test_e2e.py`，用临时目录跑 headless CLI → 校验 5 文件与 DB，不污染仓库。
