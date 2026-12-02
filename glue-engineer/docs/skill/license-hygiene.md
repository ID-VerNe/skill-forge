# License hygiene — 依赖优先、clean-room 重写与评审检查点

> 何时读：拿到「参考 / 移植 / 复用某个上游实现」的任务；或在 review 中检查 license 卫生时。
> 配套脚本：`scripts/license_ngram_check.py`。本文是策略与操作规范，不构成法律意见。

## 决策流程

先问「能不能直接依赖」，再问「能不能复制」，最后才问「怎么独立重写」。顺序不能反：默认复制是这条策略要消灭的行为。

```
上游实现
  │
  ├─ 有包管理器发行物，且版本/维护状态可接受？
  │    ├─ 是：引入会绑死架构（按「绑死架构信号」）？
  │    │      ├─ 否：依赖引入（wrap）→ 保留 LICENSE / NOTICE → 结束
  │    │      └─ 是：clean-room 重写
  │    └─ 否：进入许可判断
  │
  └─ 无发行物 / 必须打补丁 → 进入许可判断

许可判断
  ├─ 许可允许复制（MIT / Apache-2.0 / BSD）且复制成本低
  │    → copy / port：保留上游版权头 + NOTICE + 修改声明
  ├─ GPL / AGPL（目标非同等 copyleft，定义见「兼容性判定」）/ 无 license / 商业许可（合同未授权）
  │    → clean-room 重写（reference_only）；完全不可用则 avoid
  └─ 不确定
       → 按不可复制处理（reference_only），不要赌
```

判定记录写进 PR 描述或 `docs/licenses/<component>.md`（见「怎么留痕」）。没有记录的「我觉得没问题」不算判定。

### 兼容性判定

兼容性不是凭印象。兼容判定以 `polyglot/deep/license.py` 的 SPDX 矩阵与下方组合表为准；`python -m polyglot cap-match` 只展示注册表登记的许可证字段，可作辅助信号，不代替兼容判定。矩阵没有记录时按「不确定 → `reference_only`」。

**「同等 copyleft」定义**：仅当 `source_license` 与 `target_license` 为同一 SPDX 标识，或上游许可证文本明确允许按目标版本升级 / 合并（如 `GPL-2.0-or-later → GPL-3.0`）时成立。`GPL-2.0-only ↔ GPL-3.0`、`AGPL-3.0 ↔ GPL-3.0` 均不属同等，按不兼容。

至少记住这几条：

| 上游 → 目标 | 判定 |
|---|---|
| GPL-3.0 → GPL-3.0 | 兼容；可依赖或复制，优先依赖 |
| GPL-2.0-only ↔ GPL-3.0（跨 copyleft 代际） | 不兼容 |
| AGPL-3.0 → GPL-3.0 | 不兼容（目标同为 AGPL-3.0 才按兼容） |
| Apache-2.0 → GPL-2.0-only | 不兼容（目标为 GPL-3.0 才兼容） |
| 任何许可 → 无 license / 合同未授权 | 不兼容 |

矩阵是**类别级粗判**：它会把 `strong_copyleft → strong_copyleft` 统一判 `copy`，不区分 GPL 代际；也会把 `Apache-2.0 → GPL-2.0-only` 按 `permissive → strong` 判 `copy`，但这两个具体组合实际不兼容。**表中的具体组合优先于矩阵。** 结论冲突时按保守顺序取一：`avoid > reference_only > port > wrap > copy`（依次为禁止复用 / 仅参考 / 适配移植 / 依赖引入 / 直接复制；越靠左越保守）；矩阵、组合表、不确定默认值三方结论中取最保守者。不确定的 SPDX 组合一律 `reference_only`。

矩阵是启发式工程判据，不是法律意见；高风险场景找法务复核。判定时把 `source_license` 与 `target_license` 一起写进 trace。

### 绑死架构信号

以下任一条成立，才算「引入会绑死架构」：

- [ ] 必须继承上游基类 / 实现其回调体系 / 依赖全局单例才能工作
- [ ] 引入后必须沿用其目录、模块划分或构建系统，否则无法升级
- [ ] 接口把上游内部类型带进本项目领域层，替换等于重写核心模块
- [ ] 每次上游升级都要重打本地 patch，维护成本高于自写

四条均不成立 → 优先依赖；不得以「感觉会绑死」为由拒绝依赖。判定理由写进 trace。

## Layer 1：能当依赖，就用依赖

包管理器引入是正常使用，不是代码污染；义务是保留许可证与声明，而不是把上游源码搬进仓库。

### 判据

- 上游在 Maven Central / Google Maven / crates.io / npm / NuGet / vcpkg / Conan 等注册表有正式发行物
- 版本可锁定，维护状态可接受（最近 release、issue 响应、是否有安全公告）
- API 能满足需求，不需要改上游内部实现

### 义务

| 许可证 | 需要保留 |
|---|---|
| MIT / BSD / ISC | 版权声明 + 许可证文本（发行物内通常已带，分发时不要删） |
| Apache-2.0 | LICENSE + **NOTICE**（如有）+ 修改声明（如果 patch 过） |
| MPL-2.0 / LGPL | 许可证文本 + 修改文件声明；LGPL 还要保留替换 / 重链接能力 |
| 商业许可 | 按合同执行；合同未明确授予源码复制权时，按不可复制处理 |

### 依赖 ≠ 复制

- 在 `build.gradle` / `Cargo.toml` / `package.json` / `vcpkg.json` 里加一行，是依赖。
- 把上游源码解压进 `src/`、改两个包名再编译，是 vendoring，按复制处理：保留版权头、NOTICE、修改声明，并在 review 中单独说明为什么不能走依赖。
- 传递依赖同样要过许可证审查；不要只看直接依赖。

## Layer 2：clean-room 重写

clean-room 的目标是「独立实现同样的功能」，不是「把源码改头换面」。合规依据来自独立实现 + 过程可追溯，不来自假装没看过。

> 本节四小节即 clean-room checklist：**读什么 / 不读什么 / 怎么留痕 / 怎么标注 inspired by**。review 时再用 Layer 3 的逐条清单打勾。

### 读什么

| 可以读 | 用途 |
|---|---|
| 架构说明、README、设计文档 | 理解模块边界与数据流 |
| 协议 / 规范 / 格式文档（RFC、IDL、头文件、API 文档） | 复现接口形状与行为契约 |
| 公开 API 签名、类型定义、示例调用 | 对齐调用方式，不靠猜 |
| issue / 讨论 / 测试的**行为期望** | 知道边界条件该是什么 |
| 上游许可证文本 | 判定能不能复制；不能复制时只用于记录 |

### 不读什么 / 不搬什么

- **默认不读**实现源码：不打开 `.cpp/.java/.kt/.py` 等实现文件，不复制、不做「改个类名」的搬运。
- **不搬**注释原句、错误字符串清单、日志文案；这些是受版权保护的表达，也是最容易被检出的指纹。
- **不搬**上游独有的命名体系（类名、函数名、常量名、缩写习惯）和文件布局（目录拆分、文件切分方式）。
- **不搬**上游版权头。新文件用本项目自己的 license 头。
- 例外通道（必须留痕）：如果为了理解行为确实必须读实现源码，可以读，但要记进阅读清单，并且**读完抽象成行为规格再实现**，实现时不再对照源码逐行写。读了却声称没读，比读了留痕更糟。

### 怎么留痕

每个 clean-room 组件留一份 trace，建议放在目标仓库 `docs/licenses/<component>.md`，或直接写进 PR 描述。最小模板：

```markdown
# License trace: <component>

- upstream: <repo URL>@<commit>
- source_license: <SPDX>
- target_license: <SPDX>
- decision: clean-room（原因：GPL-3.0 与 MIT 目标不兼容 / 引入会绑死架构）
- read: <文档/协议/API 清单>
- not_read: <未读的实现文件；或「读过行为，未保留摘录」>
- spec: <行为规格文件路径>
- implementer: <人 / agent>
- comparison: `python scripts/license_ngram_check.py ...` → 0 hits（报告附在 PR）
- reviewer: <人 / agent>
- inspired_by: <url> — 仅借鉴 <一句话说明的思路>
```

规则：

- `read` / `not_read` 按实际填写，不美化。
- `comparison` 必须有命令与结果；命中项要么重写，要么在 review 里逐条解释为什么是通用写法。
- `implementer` 与 `reviewer` 不能是同一个主体（agent 场景下由不同 subagent 承担）。

### 怎么标注 inspired by

注释与 commit message 只写「借鉴了思路」，不写「来自某段代码」：

```cpp
// inspired by https://github.com/example/softcam — DirectShow C API shape and letterbox fit policy only.
// Implementation is original; no upstream source code was copied.
```

```
feat(camera): add letterbox scaling policy

inspired by https://github.com/example/softcam — borrows the letterbox fit idea only.
```

禁止使用 `ported from` / `based on` / `adapted from` 描述 clean-room 代码——这些措辞意味着衍生复制。宽松许可下真正允许的复制/移植（copy/port）相反：保留上游版权头、在 NOTICE 中署名、写清修改内容，可以而且应该标注 `adapted from <url>`。

### 文件头

- 新文件：本项目 license 头（或仓库约定的 SPDX 标识）。
- 不粘贴上游版权头、作者名、项目名。
- 依赖引入的文件不进入源码树，因此也不需要改头。

### 专利

clean-room 不解决专利问题。编解码、协议实现、硬件接口等可能涉及专利的组件，单独做专利评估；本策略只覆盖 copyright。

## Layer 3：review 检查点

每个新增文件都过一遍；任何一项命中即打回，不讨论「就这一段没关系」。

### 逐条打勾

- [ ] 判定已记录：依赖 / copy / port / clean-room / avoid，附理由；trace 中 `source_license` / `target_license` 均已填 SPDX
- [ ] 依赖路径：包管理器清单有对应条目；LICENSE / NOTICE 保留；没有把上游源码 vendoring 进树
- [ ] copy / port 路径：上游版权头保留；NOTICE 已更新；修改声明写清改了什么
- [ ] clean-room 路径：trace 存在；decision 理由 / comparison 结果 / 阅读清单 / 规格 / 实现人 / reviewer 齐全
- [ ] 新增文件没有上游独有常量名、错误字符串、注释原句
- [ ] 没有整段结构雷同：同样的函数拆分、同样的变量命名序列、同样的文件布局
- [ ] 没有误粘贴的上游版权头或作者信息
- [ ] 8-gram 扫描已跑；命中项全部解释或重写
- [ ] `inspired by` 标注格式正确；clean-room 代码没有 `ported from` / `based on`
- [ ] 涉专利组件已单独标记评估

### 8-gram 机检

脚本是信号，不是判决。它能抓逐字复制，抓不到「重命名变量 + 重排函数」的洗稿；后者靠上面的结构检查。

```bash
python scripts/license_ngram_check.py \
  --new <目标仓库>/src/feature \
  --upstream <上游克隆>/src \
  --n 8
```

- 阈值：8 个连续 token。低于 8 会被常见写法（`if (x) { return y; }`、license header 模板）刷出大量噪声；高于 8 会漏掉短函数片段。
- 退出码：`0` 无命中；`1` 有命中；`2` 参数 / IO 错误。可直接接 CI。
- `--json` 输出机器可读报告，建议把结果贴进 trace 或 PR。
- 命中处理：先看样例是不是通用写法；是则记录理由，不是则重写该段。不要为了过扫描改几个标点。

## 边界

| 说法 | 实际 |
|---|---|
| copyright 保护表达 | 功能、协议、接口形状、算法思想可以独立实现；表达（代码、注释、命名、结构）不能抄 |
| clean-room 合规依据 | 独立实现 + 留痕，不是「没看过」；读了就记，别演；具体案件仍需法务确认 |
| 商标是另一条线 | 项目名、logo、产品名不因代码重写而自动可用 |
| 专利是另一条线 | 编解码 / 协议实现可能另有专利，clean-room 不豁免 |
| 本策略不是法律意见 | 高风险或商业发行场景，找法务复核 |

## 示例：AndroidMic#53 相机管线

同一个提案里两种上游，正好对应两条不同的路径。

| 上游 | 许可证 | 走法 |
|---|---|---|
| RootEncoder（Android RTSP/RTP） | Apache-2.0 | **依赖**：Gradle / Maven 引入，保留 LICENSE + NOTICE；不把其 Java/Kotlin 源码拷进 AndroidMic |
| softcam（Windows DirectShow 虚拟摄像头） | MIT，但 C++ 实现与项目栈差异大 | **clean-room**：只借鉴公开 C API 形状与 letterbox 缩放策略；C++ 实现独立重写；注释写 `inspired by <url>`，不贴上游版权头 |

第二个例子是策略的关键：MIT 允许复制，但「引进来会绑死架构」同样触发 clean-room——许可是下限，不是默认选项。

## 常见误区

| 误区 | 纠正 |
|---|---|
| 「MIT/Apache 就可以随便抄」 | 可以复制，但要保留版权头 / NOTICE / 修改声明；且优先走依赖 |
| 「依赖会污染我们的 license」 | 依赖是正常使用，不是污染；把源码 vendoring 进树才是复制 |
| 「改个类名、换个变量名就不算抄」 | 结构、命名序列、注释原句仍是表达；8-gram 与结构检查都会抓 |
| 「clean-room 就是不能看源码」 | 可以看，但要留阅读记录并抽象成规格；不能边看边抄 |
| 「加一句 inspired by 就没事了」 | 标注不能洗白复制；先判定能不能复制，再谈标注 |
