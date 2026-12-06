---
name: tell-parents
version: 0.1.2
description: >-
  把回答变成一张给爸妈看的图解页：少字、多图、可旋转的 3D 模型、编号图例、下料单和变更页。
  只负责排版与画图：工程数值全部来自 `design.json` 或对话里已经算好的结果，排版派生量由排版器计算并标注。
  当用户的问题涉及露营车、家具、水电、装修、手工制作等设计/施工类话题，或用户说“画出来 / 图解 / 给我爸妈看”时使用；
  在爸妈的豆包 Work 里默认每次回答都出页。
---

# tell-parents：给爸妈的图解页

## 定位

这是一个**展示规范**，不是计算器。工程数值由豆包负责算，skill 负责把算出来的东西摆成爸妈一眼能看懂的样子：

- 少字。一页只讲一件事。
- 图优先。能用模型讲清的，不用段落讲。
- 数值分两类，口径分开：
  - **工程数值**（载荷、应力、挠度、拉力、安全系数等）**绝不复算**，只能来自 `design.json` 或对话里已经算好的结果；材料清单里的输入数量（`bom`/`panels`/节点的 `qty`）也是输入，渲染器只按它展开，不重算。
  - **排版派生量**（张数、利用率等）允许排版器计算，页面上注明“由排版器算出”；锯缝（默认 6mm）、边距（默认 12mm）是排版常量，不是算法输出。
- 每页必须写清“依据与假设”，让爸妈知道这个结论凭什么成立。

## 目录

```
tell-parents/
  SKILL.md
  render.mjs              # 唯一的渲染入口
  lib/                    # 等轴测 SVG、页面样式、3D 客户端、下料排版
  models/
    index.json            # 模型注册表：id / tags / 参数 schema / 锚点
    parts/                # 参数化零件（型材、板材、连接件…）
    scenes/               # 可复用的组合（床架、抽屉、水箱架…）
  projects/<项目>/
    design.json           # 唯一事实源（当前版本）
    design-v1.json        # 上一版，变更页要用
  pages/                  # 生成的页面与 manifest.json（gitignore）
  shots/                  # 自检截图（gitignore）
```

## 工作流

1. **判断页面类型**：页面集合由内容决定，不固定凑四页——总览恒有；`steps`、`panels` 非空（length > 0，空数组也算无）才分别出装配页（爆炸图 + 步骤）、下料页（板材排版 + 零件表）；有 `design-v1.json` 才出变更页（参数与材料增减）。
2. **落设计记录**：把这次对话里的尺寸、材料、结论、假设、核验结果写进 `projects/<项目>/design.json`；改版前先把旧文件存成 `design-v1.json`。
3. **选模型**：读 `models/index.json`，按 tags 和参数匹配；命中就改参数复用，没有才新建并登记。
4. **渲染**：`node render.mjs --project projects/<项目> --out pages --check`。`--check` 会用 Chromium 截图自检。
5. **交付**：默认 `node build-hub.mjs` 生成 `pages/hub.html`，发布成一条云端链接交付（按 `pages/manifest.json` 里存在的页出 tab，缺页不出现死链；全屏/打印都在页顶）；需要离线或打印时再交付 `pages/overview.html`。
6. **自检**：截图非空白、中文不糊、文字不溢出、模型不穿模。把“无 3D”当常态路径验收：固定跑一次断网场景，确认降级为静态等轴测后无黑屏；步骤按钮处于禁用态并显示“静态图：按编号顺序装”，不出现“点数字看每一步”之类的误导交互提示。

## design.json 最小结构

```json
{
  "project": "露营车改造",
  "subtitle": "床架 · 加宽到 1.4 米",
  "version": "v2",
  "updated": "2026-12-06",
  "conclusion": "一句话结论，最多两行。",
  "conclusionNote": "计算口径，谁算的",
  "keyNumbers": [{ "value": "1.4", "unit": "m", "label": "床面宽度", "note": "v1 是 1.2m" }],
  "checks": [{ "status": "warn", "name": "结构", "text": "挠度 1.9mm，余量 5%" }],
  "assumptions": ["按简支梁、均布 150kg 估算", "数值由豆包计算，本页只呈现"],
  "steps": ["四根立柱装角件，立起来"],
  "scene": { "id": "camper-bed", "params": { "length": 1900, "width": 1400 } },
  "params": [{ "key": "bed_width", "label": "床面宽度", "value": 1400, "unit": "mm" }],
  "bom": [{ "name": "4040 长梁", "spec": "1900mm", "qty": 2, "unit": "根" }],
  "panels": [{ "id": "P1", "name": "床板左", "w": 1900, "h": 700, "qty": 1, "material": "18mm 桦木" }]
}
```

`checks.status`：`pass` / `warn` / `bad`。`params` 用于变更页对比，改版时保留上一版。

## 页面写作规范

- 结论一句话，最多两行；不要出现“综上所述”。
- 字号按“老人能看清”定：结论 ≥25px、正文与图例 ≥15px、注释 ≥13px；宁可换行、留白、多一页，也不要缩字号。移动端结论保持 22px 以上。
- 一页最多 3 个关键数字，每个数字配一句人话注释。
- 图例最多 6 条，编号和模型锚点一一对应；文案里不重复图例内容。
- 术语翻译：挠度→“压下去多少”，载流量→“电线能过多大电流”，角件→“固定角码”。
- 不确定就写在 `assumptions` 里；不要用“应该没问题”。
- 每页底部必须有“依据与假设”，写清算谁算的、按什么假设。

## 模型库规范

- 零件进 `models/parts/`，组合进 `models/scenes/`；每个模型导出 `meta` 与 `build(params)`。
- 节点：`{ id, name, type:'box'|'cyl', size, pos, color, step, explode, spec, qty }`，单位 mm，y 向上。
- 斜拉绳与细杆：`cyl`/`box` 节点可附 `dir: [dx,dy,dz]` 方向向量沿轴摆放（方向向量自动归一）；`type:'line'` 用 `from`/`to` 两端点直接连线，可选 `radius`（绳径 mm，缺省 2）。静态兜底图连续画线，不再用阶梯盒子近似。
- 锚点：`{ id, node, offset, num, text, sub }`，页面只画编号，文字留给图例；锚点跟随零件移动。
- 新模型必须登记到 `models/index.json`：id、name、module、tags、params、anchors、thumb。
- 复用优先：先按 tags 找现成的，改参数；确实没有才新建。新建后在项目里至少用一次，确认可用再留。

## 交付方式

- **云端链接（默认）**：`node build-hub.mjs` 生成 `pages/hub.html`（存在的页面内嵌，顶部按 manifest 顺序切换），再 `lark-cli apps +deploy --file-path ./pages/hub.html` 发布，得到一条链接发给爸妈。发布后按 `+release-get` 轮询到 `finished`。
- 默认 `present_files` 交付页面文件，应用内卡片打开。
- 页面顶部有“全屏看”按钮：进入后同一按钮变为“退出全屏”，Esc 也可退出；全屏 API 被拦时退化为隐藏顶栏的沉浸模式，右上角常驻“退出全屏”。
- 需要自动弹浏览器时，在 Windows 上渲染后执行 `start "" "<绝对路径>"`；`open.cmd` 是手动入口。
- 页面自包含（three.js 走 CDN，8 秒超时守卫，超时/断网即降级为静态等轴测 SVG），不依赖本地服务；降级装配页步骤按钮处于禁用态，提示“静态图：按编号顺序装”。

## gitignore

`pages/`、`shots/`、`projects/*/shots/`、`*.tmp`、`node_modules/` 不进版本库；
`design.json`、`design-v1.json`、`models/` 是资产，必须提交。
