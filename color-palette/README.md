# Color Palette · 从参考图到 Design Token

从 50 组精选配色参考图（4 个来源、4 种卡片版式）出发，检索、派生、微调，生成可直接消费的 5 种 token 产物。零 pip 依赖（数据层采样需 Pillow，运行期只用 stdlib）。

两条主路径：
- **检索选色**：从 50 组里挑、锁槽换槽、L/H 微调，本地页面点选后出 5 格式产物；
- **双色生成**：给一个主色 + 强调色，自动生成 8 组完整候选（light + dark 成对），出一个可点选的静态 demo，由用户自己挑。

## 目录结构

```
color-palette/
├── SKILL.md                    # agent 调用约定（触发/CLI/回报/失败路径）
├── references/
│   ├── yahyavision-...-01..20.jpg  # 原始 20 张（5 段色带版式）
│   ├── aecyydesign-...-01..10.jpg  # 连续渐变版式（金属阶）
│   ├── heyyashd-...-01..10.jpg     # 图片 + 10 行色阶表版式
│   ├── seanaiux-...-01..10.jpg     # 渐变背景 + 9 格横排版式
│   ├── palette-meta.json        # 人工判断层：情绪/场景标签、preferredMode、notes
│   ├── palettes.json            # 数据层：采样色阶 + light/dark tokens + 溯源
│   ├── palettes.css             # 派生产物：primitive + semantic 变量
│   └── palette-board.html       # 静态看板：50 组亮暗角色一览
├── scripts/
│   ├── extract_palettes.py      # JPG → 色阶采样 → tokens → 门禁 → 看板
│   ├── colour_ops.py            # OKLCH L/H 微调 / 品牌色重算 / ΔEok / 色域钳制
│   ├── palette_picker.py        # CLI + 本地 HTTP 服务（选色入口）
│   ├── palette_forge.py         # 双色生成器：主色 + 强调色 → 候选 + 静态 demo
│   ├── palette_export.py        # 5 格式导出 + 对比度门禁
│   └── picker_store.py          # SQLite 方案历史 + 运行记录
├── web/                         # 交互页：三栏 UI + 四模板预览 + 压力栏
└── tests/                       # 单元测试 + 端到端
```

## 数据从哪来

所有色值都来自 `references/*.jpg` 的实测，不手写、不猜：

1. 参考图有 4 种版式，`extract_palettes.py` 按文件名前缀分派采样器，颜色一律实测：

   | 前缀 | 版式 | 采样 |
   |---|---|---|
   | `yahyavision` | 左侧 5 条色带 | 每条色带中位数 |
   | `aecyydesign` | 整幅连续渐变 | 竖直方向 5 个等距点 |
   | `heyyashd` | 图片 + 10 行色阶表 | 逐行探测 → 合并 JPEG 碎片 → 等距取 5 |
   | `seanaiux` | 渐变背景 + 9 格横排 | 按面板底色做掩膜切出 9 格 → 等距取 5 |

   未知前缀直接报错；每张图必须产出 5 个互不相同的色值，否则构建失败。
   横排与色阶表还要过一道**格数校验**（`strip` 必须 9 格、`rows` 必须 10 行，
   见 `SAMPLE_LAYOUTS` 的 `blocks`）：实心色块内部被 JPEG 噪声掐断时会出现
   「49px + 6px」这种伪分段，伪分段计入候选就会把等距取点整体带偏一档，
   所以先按宽度把碎片并回所属色块，再核对格数，不符即 `SystemExit`。

2. 名称不靠 OCR、也不靠文件序：`palette-meta.json`（schemaVersion 2）每条 entry 用 `source` 绑定源图文件名，`name` 直接写在这里。加图不会重排既有 id；每张图必须被恰好一条 entry 认领，双向校验。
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

### 双色生成候选

品牌色已定时不用翻 50 组，直接生成候选：

```bash
# 什么都不说：默认主色 #0055FF，强调色自动派生
python scripts/palette_forge.py --out ./demo --name "官网主题"

# 只说主色：强调色自动派生
python scripts/palette_forge.py --primary '#E11D48' --out ./demo

# 两个都给
python scripts/palette_forge.py --primary '#0055FF' --accent '#FF6B35' --out ./demo
```

打开 `./demo/demo.html`（file:// 双击即可，无外链无 fetch）：8 张候选并排展示同一套 dashboard，可全局切换亮/暗，点选任意一组后在底部看 token 明细、复制 `tokens.css`、下载 `selection.json`。

拍板后想继续改，用上一轮的产物接着跑，不必重新报色值：

```bash
python scripts/palette_forge.py --from ./demo/candidates.json --pick 03 --out ./demo-r2
```

`--pick` 优先读取 `brand-primary` 与 `brand-accent`（保留原始品牌锚点，避免自适应微调后多轮漂移）作为新一轮输入，`candidates.json` 里记 `derivedFrom`；也可以再叠 `--primary/--accent` 或 `--brand-policy strict` 手动覆盖。

| 产物 | 说明 |
|---|---|
| `candidates.json` | 输入色 + 每组候选的 tokens / 对比度 / 门禁 / 预渲染 CSS |
| `demo.html` | 单文件静态页，数据与样式全部内联 |

候选按六个配色公式组织（每个候选带一个派生出的第三色 `support`，用于图表第三系列与辅助标签）：

| 公式 | 色相关系 | 性格 |
|---|---|---|
| 单色 `mono` | 同色相，只调明度与饱和度 | 最稳、最统一 |
| 邻近色 `analogous` | 色相相邻 | 协调自然、层次丰富 |
| 互补色 `complement` | 色环对侧 | 冲击力最强，需控饱和与明度 |
| 三角色 `triad` | 色环上等边三角 | 三色互相冲撞，靠配比压住 |
| 分裂互补 `split` | 互补色两侧取一 | 对比鲜明又不刺眼 |
| 矩形 `tetrad` | 两组对比色 | 层次最丰富，最需克制 |

生成规则：

- **默认双模式自适应微调（`--brand-policy adaptive`）**：原始输入色保留在 `--brand-primary` / `--brand-accent`，语义色 `--primary` / `--accent` 按亮暗画布自适应微调以保证 ≥3.0 对比度与观感平衡；传入 `--brand-policy strict` 可锁定 `--primary` / `--accent` 严格等于输入原值；另派生 `--primary-ink` / `--accent-ink` / `--support-ink`（在 `bg` 与 `surface` 上均 ≥4.5:1）和 `--on-primary` / `--on-accent`（黑或白）；
- 中性色带（`pure` / `gray`）带微弱主色底韵、独立生成，不借品牌色阶，避免暗色 surface-2 过饱和与 `*-deep` 塌缩；
- 每组同时出 light + dark，全部过 AAA 门禁（含 `primaryOnBg`/`accentOnBg`/`supportOnBg` ≥3.0 与 `*-ink` 双背景 ≥4.5）；状态色按明暗各一套并按背景实测校准到 ≥4.5:1，同时输出 `--on-success..--on-info` 与 `--gradient-brand`；
- 候选间按关键角色的最大 ΔEok 去重（<0.03 视为重复，同色输入时也会跳过无意义的主次互换配方，记入 `skipped`），不凑数；
- 缺省 `--accent` 时从主色派生（无彩色主色固定冷蓝 250°，有彩色旋转 +145° 并约束明度/彩度），产物标 `accentDerived: true`；
- 交互选色器（`palette_picker.py`）支持切换「双色生成」标签页实时调用 `/api/forge` 调参并导出 5 格式产物。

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
| 主路径 | 检索 + 派生，CLI + 读结果 | 50 组是起点不是终点 |
| 交互形式 | 本地 HTML + HTTP 监听回写 | 不用剪贴板，选完直接落盘 |
| 服务端 | stdlib `http.server` | 零 pip 依赖 |
| 选色粒度 | 整组 / 锁槽换槽 / L-H 微调 | 三层粒度 |
| 预览 | 四模板 + 压力栏 | Landing / Dashboard / Docs / Mobile |
| 对比度 | 硬门禁 + 可覆盖 | 409 + override 留痕 |
| 明暗 | 默认成对 | `pair` 模式同时出 light/dark |
| 标签 | 助手先打、用户审 | `palette-meta.json` |
| 微调维度 | L + H，chroma 锁定 | 避免破坏彩度平衡 |
| 品牌色 | 套原 L 阶梯重算 | 保留原色阶明暗节奏 |
| 中性卡 accent | 合成冷调蓝（250°、chroma ≥0.08） | 灰没有色相可借，随机旋转会显得偶然 |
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
- 近中性卡（`primary`/`accent` 的 OKLCH chroma 都 < 0.04）的 accent 是合成的：同亮度、固定 250° 色相、chroma 提到 0.08，因为卡片本身没有可用彩度；这类 accent 在 `palettes.json` 里标 `generated`。`#07 Steel Sky` 因此从
`#564F65` 换成了 `#2E567E`：旧值与原 primary 的 OKLab 距离只有 0.028（低于 0.035
的「accent 不能读成第二个 primary」线），是既有数据里一处潜在违例，不是新增漂移。

## 测试

```bash
cd color-palette
python -m unittest discover tests
node --check web/app.js && node --check web/preview.js
python scripts/extract_palettes.py --check
```

端到端测试在 `tests/test_e2e.py`，用临时目录跑 headless CLI → 校验 5 文件与 DB，不污染仓库。
双色生成器的测试在 `tests/test_palette_forge.py`（含门禁、状态色、去重与 demo 自包含的反向用例）。
