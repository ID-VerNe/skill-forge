---
name: color-palette
version: 1.0.0
description: 从 50 组精选配色中选色、微调并生成 design token。当用户说"选配色""配色方案""color palette""从这 50 组里选""生成 design token / 主题色""品牌色配一套 token""亮暗双模式配色"时触发；用户给出主色/强调色要求"自动生成几组候选"时走 `palette_forge.py`。主路径是 CLI：交互模式弹本地 HTML 选色页，headless 模式直接出 5 格式产物，双色生成模式直接出候选 demo。零 pip 依赖（stdlib + 已有 Pillow 仅用于数据层采样）。
---

# Color Palette 选色与 Token 生成

从 50 组参考配色中检索、派生、微调，最终生成 5 种 token 产物。所有色值都来自 `references/*.jpg` 的实测色带，不凭空生成。

## 核心规则

### 1. 主路径：CLI + 读结果

**交互模式**（用户要"选一组、看看再定"时）：

```bash
python <skill-dir>/scripts/palette_picker.py [--for landing|dashboard|docs|mobile] \
  [--mode auto|pair|light|dark] [--out ./color-tokens] [--port 8765]
```

- 启动本地 HTTP 服务并打开 `http://127.0.0.1:<port>` 的选色页（单页三栏：筛选/候选/预览）。
- 端口占用会自动在后续 5 个端口里找可用端口，不用手动换。
- 用户在页面上选 1–3 组、锁槽换槽、调 L/H、给品牌色；点「确认并生成」后服务写盘并退出。
- **不要自己替用户选色**——这是交互式 skill，让用户点。

**headless 模式**（用户已知要哪组，或 agent 直接出方案）：

```bash
python <skill-dir>/scripts/palette_picker.py --no-ui \
  --palette <slug> --mode pair --out ./color-tokens [--name 方案名] [--brand '#0055FF']
```

- `--palette` 必填，取值见下方 slug 表。
- `--mode pair` 同时出亮暗两套；`auto` 用该组的 `preferredMode`。
- 直接写 5 文件并退出，不启服务。

### 1b. 双色生成（用户已给主色 / 强调色时）

品牌色已定、或用户说"给一个主题色一个强调色，自动来几组"，走生成器，不要让用户在 50 组里翻：

```bash
python <skill-dir>/scripts/palette_forge.py [--primary '#0055FF'] [--accent '#FF6B35'] \
  [--brand-policy adaptive|strict] --out ./demo --count 8 [--name 方案名]
```

- 三个输入都可不给：`--primary` 缺省用默认主色 `#0055FF`，`--accent` 缺省从主色派生（无彩色主色固定冷蓝，有彩色旋转 +145° 并约束明度/彩度），产物里分别标 `primaryDefaulted` / `accentDerived`。
- 用户拍板后想继续改，用上一轮的产物接着跑，不用重新给色：

```bash
python <skill-dir>/scripts/palette_forge.py --from ./demo/candidates.json --pick 03 \
  --out ./demo-round2
```

- `--from/--pick` 优先读取 `brand-primary` / `brand-accent`（保留原始品牌锚点），避免自适应微调后的色值在多轮迭代中漂移。
- 输出 `candidates.json` + `demo.html`；demo 是单文件静态页，双击即可比较、点选、复制 `tokens.css`、下载 `selection.json`。
- **双模式自适应微调（默认 `--brand-policy adaptive`）**：原始输入色保留在 `brand-primary` / `brand-accent`，语义色 `primary` / `accent` 按亮暗画布自适应微调，保证在 `bg`/`surface` 上的对比度与观感平衡；传入 `--brand-policy strict` 可锁定 `primary` / `accent` 严格等于输入原值。同时派生 `primary-ink` / `accent-ink` / `support-ink`（在 `bg` 与 `surface` 上均 ≥4.5:1）与 `on-primary` / `on-accent`（黑或白）。
- 候选按六个配色公式组织：单色、邻近色、互补色、三角色、分裂互补、矩形；每个候选额外派生第三色 `support`（图表第三系列/辅助标签），色相位置由公式决定且避开与 `primary`/`accent` 撞色。
- 每组候选同时含 light + dark，全部过 AAA 门禁（含 `primaryOnBg`/`accentOnBg`/`supportOnBg` ≥3.0 与 `*-ink` 双背景 ≥4.5）；状态色按各自背景实测 ≥4.5:1（明暗两套，含 `--on-success..--on-info` 与 `--gradient-brand`）。
- 交互选择器（`palette_picker.py`）左侧也支持切换到「双色生成」模式实时调参（`/api/forge`）并导出 5 格式产物。
- **把 demo.html 路径交给用户，让他自己点选**——不要替用户挑；用户每轮只拍板一个方向，按 `--from/--pick` 继续迭代即可。

### 2. 产物：固定 5 种格式

两种模式都写同样 5 个文件到 `--out` 目录：

| 文件 | 用途 |
|---|---|
| `selection.json` | 完整契约：palette/mode/tweaks/brand/tokens/contrast/gate/outputs |
| `tokens.css` | `:root` primitive（仅注释溯源）+ `[data-palette][data-mode]` semantic/status 变量 |
| `tokens.json` | DTCG draft 风格 `{$type:"color",$value:"#..."}`，分 light/dark/status/gradient |
| `theme.css` | Tailwind v4 `@theme` 块 + `[data-mode="dark"]` 覆盖 |
| `tailwind.config.js` | Tailwind v3 `theme.extend.colors` 片段 |

只暴露 semantic + status + `--gradient-brand`；primitive 只在注释里出现，不产出可直接消费的 primitive 变量。

### 3. 对比度门禁（硬门禁 + 可覆盖）

- 两档显式契约：`AAA`（默认）与 `AA`。差别只在正文/背景一项：`fgOnBg≥7` vs `≥4.5`，其余四项（`mutedOnBg≥4.5`、`onPrimary≥4.5`、`onAccent≥4.5`、`primaryOnBg≥3.0`）两档相同。
- 标准是显式参数（交互页「改为 AA 标准」按钮 / headless `--contrast-standard AA`），不会自动降级；选定后写入 `selection.json.gateStandard`、`tokens.css` 头注释与 SQLite payload。
- 测的是 tweaks/品牌色重算**之后**的最终 tokens，不是原始色阶。
- `/api/preview` 只黄标不拦截；确认/headless 时若失败：
  - 交互页弹黄标横幅，用户须勾选「我了解对比度不达标」才能确认；AA 只能救下「4.5–7 之间」的正文项，低于 4.5 时不会出现该按钮。
  - headless 须显式加 `--allow-weak-contrast`。
- 两种显式出路，语义不同、留痕位置也不同：切 `AA` 记 `gateStandard=AA`（`runs.override` 仍为 0）；勾 override / 加 `--allow-weak-contrast` 记 `runs.override=1`。**不要默认带 override 或默认切 AA**——只在用户明确接受风险、或明确说「按 AA 验收」时才用。

### 4. 结果回报模板

跑完后向用户回报：

```
- 配色：<名称>（<slug>）
- 模式：<auto/pair/light/dark> → 实际产出 <light/dark/both>
- 微调：L <±n> / H <±n>°；品牌色 <HEX 或 无>
- 门禁：<通过 / N 项不达标（已覆盖）>
- 产物：<out 目录>/{selection.json, tokens.css, tokens.json, theme.css, tailwind.config.js}
- 历史：scheme #<id>（存于 <db>）
```

若交互模式，还需等用户点确认——服务在收到 `/api/select` 前不会退出。

### 5. 失败路径

| 情况 | 处理 |
|---|---|
| `references/palettes.json is missing` | 先跑 `python scripts/extract_palettes.py` 从 JPG 重建数据层 |
| `--palette` 报 unknown palette | 用下方 slug 表核对；大小写敏感 |
| 端口全部占用 | `find_port` 已在 5 个连续端口里找；仍失败说明本机端口耗尽，报告即可 |
| 对比度 409 | 读响应里的 `gate.failures` 明细，交用户决定是否 override |
| tweaks/brand 返回 400 | 检查值：L 是 ±15 的有限数、H 是 ±60 的有限数、品牌色是 `#RRGGBB`；不接受 bool/NaN/role-keyed 键 |
| 无候选就确认 | 前端提示"至少选一组配色"，不会写盘 |
| 历史方案引用的配色不存在 | 跳过该条，不要猜测替代 |
| `--primary` 不是 `#RRGGBB` | 生成器报错退出，按提示补全后重跑 |
| `--from` 文件不存在 / `--pick` 找不到 | 报错退出；用 `candidates.json` 里真实的候选 id 重试 |
| 生成候选少于 `--count` | 去重会跳过过近的配方，`skipped` 里有原因；如实报告，不要凑数 |

### 6. 默认约定（已定决策，不要改）

- UI 语言：中文 + 英文术语（如 `primary`、`on-primary` 保留英文）。
- 状态色 `success/warning/danger/info`：固定通用集，不随配色变。
- 微调只开 L（±15 百分点）+ H（±60°），chroma 锁定；品牌色套原 L 阶梯重算。
- ΔEok 是 OKLab 欧氏距离，**不是** ΔE2000；回报时如实标注。
- 渐变保留为 `--gradient-brand`（reconstructed，非设计原值）。
- 历史走 SQLite `color-palette/.data/picker.db`，支持快速回填。
- 双色生成的状态色按明暗分两套并按背景实测校准；这是生成器专属规则，不影响 50 组检索路径。
- 服务端零 pip 依赖：stdlib `http.server` + `argparse` + `sqlite3`。

## 50 组 slug 速查

`midnight-bloom`, `grape-soda`, `peacock`, `electric-dream`, `cherry-cola`, `rose-gold`,
`steel-sky`, `tropical-punch`, `volcanic`, `cotton-candy`, `matcha-latte`, `deep-ocean`,
`coral-reef`, `lilac-haze`, `desert-sand`, `neon-citrus`, `sea-glass`, `watermelon`,
`mango-tango`, `aurora-night`, `graphite`, `titanium`, `aluminum`, `steel`, `silver`,
`platinum`, `gold`, `brass`, `bronze`, `copper`, `sky-blue`, `bubblegum-pink`,
`warm-alabaster`, `electric-violet`, `electric-mint`, `periwinkle`, `soft-peach`,
`soft-mint`, `butter-yellow`, `coral-peach`, `ink`, `flamingo`, `clay`, `plum`,
`glacier`, `iris`, `moss`, `lagoon`, `ember`, `saffron`

不确定哪组合适时，用交互模式让用户挑；别靠 slug 猜情绪。每组的中文情绪标签与场景在 `references/palette-meta.json`。

## 目录速览

- `scripts/extract_palettes.py` — 按版式从 JPG 采样色阶、派生 tokens、跑门禁、生成静态看板
- `scripts/colour_ops.py` — OKLCH 微调 / 品牌色重算 / ΔEok / 色域钳制
- `scripts/palette_picker.py` — CLI + 本地 HTTP 服务，选色与确认的入口
- `scripts/palette_forge.py` — 双色生成器：主色 + 强调色 → 候选配色 + 静态 demo
- `scripts/palette_export.py` — 5 格式导出 + 门禁评估
- `scripts/picker_store.py` — SQLite 方案历史与运行记录
- `web/` — 交互页三栏 UI + 四模板预览 + 压力测试栏
- `references/` — 50 张原图（4 个来源、4 种版式）+ 派生产物（palettes.json/css/board）
- `tests/` — 数据层、色彩运算、CLI/HTTP、预览、导出、端到端测试

详细设计取舍见 `README.md` 与 issue #74 的 S1–S7 追评。
