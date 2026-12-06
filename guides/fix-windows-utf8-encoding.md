# Windows 中文乱码修复：Claude Code 子进程 UTF-8 编码配置

## 问题

在 Windows 上使用 Claude Code 时，传递给 bash 子进程的中文字符变成乱码（如 `研究` → `оһ`、`论文` → `һҵ`），导致场景关键词匹配（scenario routing）、中文搜索、中文文件处理等功能全部失效。

**根因**：Windows 默认代码页是 CP936（GBK）或 CP437，而 Python/Node.js 等子进程从 C locale 继承编码，不是 UTF-8。`BASH_ENV` 脚本只在特定条件下加载，覆盖不全。

---

## 修复方案（共 3 个文件）

### 文件 1：`~/.claude/settings.json` ← **最核心，必须修改**

在 `env` 块中添加三个环境变量。Claude Code 会在每次启动子进程时注入它们，不依赖 shell 初始化流程：

```json
{
  "env": {
    "LANG": "en_US.UTF-8",
    "LC_ALL": "en_US.UTF-8",
    "PYTHONIOENCODING": "utf-8"
  }
}
```

**各变量作用**：
| 变量 | 影响范围 | 作用 |
|---|---|---|
| `LANG=en_US.UTF-8` | 所有 POSIX 兼容工具（git, grep, awk, sed, Node.js, Go, Rust 等） | 告诉 C 运行时库用 UTF-8 编解码 stdin/stdout/stderr |
| `LC_ALL=en_US.UTF-8` | 同上（优先级更高） | 强制覆盖所有 locale 分类为 UTF-8 |
| `PYTHONIOENCODING=utf-8` | 仅 Python | 显式告诉 Python 用 UTF-8 而非从 locale 推断 |

**覆盖范围**：Python、Node.js、Go、Rust、git、grep/sed/awk、bash 管道 —— 所有走 C locale 的工具。

---

### 文件 2：`~/.claude_init.sh` ← `BASH_ENV` 指向的脚本（冗余保险）

当 Claude Code 通过 `bash -c "..."` 启动子进程时，`BASH_ENV` 指向的脚本会被 source。添加同样的三行：

```bash
# ~/.claude_init.sh
export LANG=en_US.UTF-8
export LC_ALL=en_US.UTF-8
export PYTHONIOENCODING=utf-8
chcp.com 65001 > /dev/null 2>&1
```

> `chcp 65001` 切换 Windows 控制台代码页，对原生 Windows 工具（findstr、cmd.exe 内建命令）有效。

---

### 文件 3：`~/.bashrc` ← 交互式 bash 的冗余保险

当 Git Bash 以交互模式启动时（如用户手动打开终端），`BASH_ENV` 不触发，但 `.bashrc` 会被 `.bash_profile` source。同样加三行：

```bash
# ~/.bashrc
export LANG=en_US.UTF-8
export LC_ALL=en_US.UTF-8
export PYTHONIOENCODING=utf-8
chcp.com 65001 > /dev/null 2>&1
```

---

## 执行步骤（给 agent 用）

### 步骤 1：修改 `settings.json`

```bash
# 读取当前 settings.json
cat ~/.claude/settings.json
```

在 `"env"` 块中插入三个变量（如果已存在则跳过）。确保 `BASH_ENV` 指向正确的路径：

```json
"BASH_ENV": "C:\\Users\\VerNe\\.claude_init.sh",
"LANG": "en_US.UTF-8",
"LC_ALL": "en_US.UTF-8",
"PYTHONIOENCODING": "utf-8"
```

### 步骤 2：创建/更新 `.claude_init.sh`

```bash
cat > ~/.claude_init.sh << 'EOF'
# Claude Code bash init: ensure UTF-8 encoding throughout the toolchain
export LANG=en_US.UTF-8
export LC_ALL=en_US.UTF-8
export PYTHONIOENCODING=utf-8
chcp.com 65001 > /dev/null 2>&1
EOF
```

### 步骤 3：更新 `.bashrc`

```bash
# 如果文件存在，检查是否已有这三行；如果不存在则创建
grep -q "LANG=en_US.UTF-8" ~/.bashrc 2>/dev/null || cat >> ~/.bashrc << 'EOF'

export LANG=en_US.UTF-8
export LC_ALL=en_US.UTF-8
export PYTHONIOENCODING=utf-8
chcp.com 65001 > /dev/null 2>&1
EOF
```

### 验证

```bash
# 测试 Python 编码
echo '研究一下深度学习' | python -c "import sys; print(sys.stdin.encoding)"
# 应输出：utf-8

# 测试中文关键词匹配（模拟场景路由）
python -c "
text = '写一篇论文综述'
keywords = {'paper-review': ['论文', '综述', '文献']}
matched = [k for k, v in keywords.items() if any(kw in text for kw in v)]
print(f'matched: {matched[0] if matched else \"default\"}')"
# 应输出：matched: paper-review

# 测试 Node.js 编码
echo '研究' | node -e "process.stdin.on('data', d => console.log(d.toString().length))" 2>/dev/null || echo "node not available"
```

---

## OpenCode + Windows PowerShell 适配（2026-10 补充）

### 与 Claude Code 方案的差异

| 项 | Claude Code | OpenCode（Windows） |
|---|---|---|
| 环境变量注入 | `settings.json` 的 `env` 块，spawn 子进程时自动带上 | config 里**没有 `env` 字段**，但可用 `ctx.shell.hook("create.before")` 插件钩子改写 `event.env`（见坑 4） |
| shell 工具 | 通常是 Git Bash | Windows 默认 `pwsh`，非交互模式：`BASH_ENV`、`.bashrc`、`$PROFILE` **都不加载**（换 Git Bash 后仍不读 `.bashrc`，仍需 `BASH_ENV`，见坑 4） |
| 编码症状 | 中文关键词匹配失败 | 其实是四个不同的坑叠在一起（见下） |

### 实测会踩的三个坑（互相独立，别混淆）

**坑 1：`git status` 把中文路径显示成八进制转义**

```
 D "legacy_flask/\347\234\213\345\233\276.cmd"
```

`\347\234\213` 是 `截` 的 UTF-8 字节。这**不是乱码**，是 git 的 `core.quotepath` 默认 `true`，故意转义非 ASCII 字符。修复：

```powershell
git config --global core.quotepath false
```

**坑 2：pwsh 输出编码是 GBK（CP936）**

pwsh 的 `[Console]::OutputEncoding` 跟随控制台代码页，中文 Windows 默认为 936，于是所有非 ASCII 输出（含 PowerShell 自己的本地化错误信息）都变成 GBK 字节， Terminal 按 UTF-8 解码后显示为 `????`。留在 pwsh 的话每条命令加前缀：

```powershell
chcp.com 65001 | Out-Null
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
```

（注意：只有显式 setter 真正起效，`chcp` 在无控制台时是 no-op。若按下方最终方案换 Git Bash，此坑自动消失。）

**坑 3：pwsh 不是 bash，bash 语法直接报错**

`ls -la .plan .glue 2>$null | head -40` 在 pwsh 下会报"无法将 head 识别为 cmdlet"（且报错信息本身还是 GBK，乱码套乱码）。`ls`/`-la`/`2>$null` 的语义也和 bash 不同。PowerShell 等价写法：

```powershell
ls -la .plan .glue 2>$null | head -40
# →
Get-ChildItem -Force -Path .plan, .glue -ErrorAction SilentlyContinue |
  Select-Object -First 40
```

### OpenCode 下的持久化修复（替代原方案的文件 1/2/3）

**最终方案（2026-10-11 实测生效）：把 OpenCode 的 shell 换成 Git Bash，原指南的 bash 世界整套复用。**

`~/.config/opencode/opencode.json`（全局配置）：

```jsonc
{
  "shell": "C:\\Program Files\\Git\\bin\\bash.exe"
}
```

本机 opencode 二进制内的 spawn 逻辑（实测字符串）：

```js
if (F2(e)==="cmd") return ["/c", r];
if (rG(e)) return ["-NoLogo","-NoProfile","-NonInteractive","-Command",r];
return ["-c", r];
```

`bash.exe` 落入 `-c` 分支，命令以 argv 数组原样传入 Git Bash，**无引号损耗**；服务进程继承 `setx` 写入的环境变量，msys 工具链按 locale 输出 UTF-8。实测 `echo 测试`、`ls -la | head`、`git log/status` 中文全链路正常，无需任何命令前缀。改完需 `opencode service restart` 或退出重开（本次实测配置热加载即时生效，重启最稳）。

配套仍然需要：

1. `setx LANG / LC_ALL / PYTHONIOENCODING`（用户级，见上）
2. `git config --global core.quotepath false`（坑 1，与 shell 无关）

#### 试过但没用的路（负面结论，别再踩）

| 方案 | 结果 | 原因 |
|---|---|---|
| `HKCU\Console\CodePage=65001` | 无效 | harness 的 pwsh 没挂控制台（stdout 是管道），.NET 回退系统 ANSI 代码页 936；`chcp.com 65001` 也是 no-op（实测 `OutputEncoding` 不变） |
| `$PROFILE` 启动注入编码 | 无效 | spawn 参数固定带 `-NoProfile`，profile 根本不加载（marker 文件实测未生成） |
| cmd 包装器 `%*` 转发 | 失败 | batch 里 `SHIFT` 不影响 `%*`，`/c` 前缀剥不掉 |
| pwsh 每命令编码前缀 | 有效但每次都要带 | `chcp 65001` + `[Console]::OutputEncoding=UTF8` + `$OutputEncoding=UTF8`；仅在必须留在 pwsh 时使用 |

### 验证（2026-10-11 换 Git Bash 后实测通过，bash 裸跑无前缀）

```bash
echo "测试-中文"          # 直接输出正常，无需任何编码前缀
ls -la .plan | head -3    # bash 语法原生可用（配坑 3 一并解决）
git log --oneline -2      # 中文提交信息正常
git status --short        # 中文文件名直接显示（配坑 1）
```

---

## 坑 4：换 Git Bash 之后 **仍然** 乱码（2026-11-24 补充）

### 症状

上一节把 shell 换成 Git Bash 后，bash 自己的输出（`echo 中文`、`git log`）是好的，但**凡是调用 Windows 原生程序就乱码**：

```bash
cmd //c "echo 中文"                          # → ����
powershell -NoProfile -Command "echo 中文"   # → ���Ĳ���
```

### 根因

`chcp.com` 在 OpenCode 的 bash 里查到的是 **936**，不是 65001。原因：

> **OpenCode 用 `bash -c "<命令>"` 启动 shell。这是"非交互、非登录"shell，bash 只读 `$BASH_ENV`，压根不读 `~/.bashrc`。**

所以之前写进 `~/.bashrc` 的那句 `chcp.com 65001` **从来没执行过**，坑 2 的修复在 OpenCode 环境下等于没做。

实测对照（同一个 Git Bash，三种启动方式）：

```bash
bash -c 'chcp.com'    # → Active code page: 936    非交互，不读 .bashrc
bash -l -c 'chcp.com' # → Active code page: 65001  登录式，读 profile
bash -i -c 'chcp.com' # → Active code page: 65001  交互式，读 .bashrc
```

完整链路：控制台停在 936 → `cmd.exe` / `powershell.exe` 按 936 输出 **GBK 字节**（`中文` → `d6d0 cec4`）→ OpenCode 按 UTF-8 解码 → `����`。

> 注意这和坑 1（`core.quotepath` 的八进制转义）是两回事，别混。也和在 bash 里混用 `cmd //c` 的引号无关——那是 MSYS 路径/参数转换，属于另一个坑。

### 修复：OpenCode `shell` 插件钩子注入 `BASH_ENV`

OpenCode v2.3.0 提供 `ctx.shell.hook("create.before", …)`，可在命令执行前改写 `command / cwd / timeout / shell / env`：

```ts
interface ShellCreateBefore {
  command: string
  cwd: string
  timeout: number
  shell: string
  env: Record<string, string | undefined>
}
```

**文件 1：`~/.config/opencode/plugins/shell-utf8.js`**

放在 `plugins/` 目录下会被**自动发现**，不必写进 `opencode.json` 的 `plugins` 数组（同级已存在的 `magpie-models.js` 就是这么加载的）。

```js
// Keep the shell tool on UTF-8 so Windows child processes do not emit mojibake.
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

// Resolved from this file, so the setup keeps working on any machine or user.
const SCRIPT = join(dirname(fileURLToPath(import.meta.url)), "..", "shell-utf8.sh")

export default {
  id: "shell.utf8",

  setup: async (ctx) => {
    if (!ctx?.shell?.hook) return

    await ctx.shell.hook("create.before", (event) => {
      // Only for bash; other shells do not read BASH_ENV.
      if (!/\bbash(\.exe)?\b/i.test(event.shell ?? "")) return
      event.env ??= {}
      event.env.BASH_ENV = SCRIPT
    })
  },
}
```

**文件 2：`~/.config/opencode/shell-utf8.sh`**

```bash
chcp.com 65001 >/dev/null 2>&1

export LANG=en_US.UTF-8
export LC_ALL=en_US.UTF-8
export PYTHONIOENCODING=utf-8
```

路径用 `import.meta.url` 相对解析，**不要硬编码 `C:\Users\<name>\...`**——换机器、换用户名、改 `XDG_CONFIG_HOME` 都不用改代码。

### 为什么选 `BASH_ENV` 而不是别的

| 方案 | 结果 | 原因 |
|---|---|---|
| 把 `chcp 65001` 写进 `~/.bashrc` | **无效** | `bash -c` 非交互，不读 `.bashrc`（这正是坑 4 的根因） |
| 在 `opencode.json` 加 `env` 字段 | **不存在该字段** | v2 的 `opencode.json` 只有 `shell` / `model` / `agents` / `plugins` 等，没有 `env` 块 |
| 用 `policies` 或 config 注入环境变量 | 不适用 | 没有 shell spawn 级的环境注入点 |
| `ctx.shell.hook("create.before")` 注入 `BASH_ENV` | **有效** | ✅ 只对非交互 shell 生效，不污染用户手动开的 Git Bash 窗口 |
| 插件里直接改 `event.command` 加前缀 | 可行但脏 | 每个命令都被包装，引号/转义容易出事，且污染命令历史与日志 |
| `setx` 全局写 `BASH_ENV` | 不推荐 | 影响所有 bash（含交互式），每次开窗口都多跑一次 `chcp` |

### 验证（2026-11-24 实测通过）

```bash
echo "BASH_ENV=${BASH_ENV:-<unset>}"
# → BASH_ENV=C:\Users\VerNe\.config\opencode\shell-utf8.sh

chcp.com
# → Active code page: 65001

cmd //c "echo 中文cmd"                          # → 中文cmd
powershell -NoProfile -Command "Write-Output 中文ps"  # → 中文ps
```

修复前后字节对照（`node spawnSync` 直接抓 stdout）：

```text
[no BASH_ENV] hex: d6d0cec4636d640d0a   →  ����cmd      GBK 字节被当 UTF-8 解码
[BASH_ENV]    hex: e4b8ade69687636d640d0a →  中文cmd   正确 UTF-8
```

配置热加载，无需 `opencode service restart`。

### 一句话总结

> **`.bashrc` 是给"人"用的，`BASH_ENV` 是给"`bash -c`"用的。** OpenCode / Claude Code / CI 这类程序化调用的都是非交互 shell，改编码必须走 `BASH_ENV`（或宿主的原生 env 注入），写 `.bashrc` 只会得到"我明明改了啊"的错觉。

---

## 原理：为什么这三个变量就够了

Windows 上的编码问题链路：

```
Claude Code 启动子进程
  └─ bash（或直接 spawn）
      └─ 子进程（python / node / git / ...）
           └─ C 运行时库决定 stdin/stdout 编码
              └─ 从 locale 获取 → 默认 CP936/GBK → 中文乱码
```

修复后的链路：

```
settings.json env 注入
  └─ LC_ALL=en_US.UTF-8 强制 C 运行时用 UTF-8
  └─ LANG=en_US.UTF-8    兜底 fallback
  └─ PYTHONIOENCODING=utf-8  Python 不走 locale，直接 UTF-8
```

`settings.json` 里的 `env` 块是 **Claude Code 原生支持的环境变量注入机制**，每次 spawn 子进程都会带上，**不依赖 .bashrc / .bash_profile / BASH_ENV 等任何 shell 初始化流程**。这是最可靠的一层。`BASH_ENV` 和 `.bashrc` 只是冗余保险，确保无论子进程以什么方式启动，UTF-8 都能生效。

> OpenCode 没有 `env` 块，对应的"最可靠一层"是 `ctx.shell.hook("create.before")` 插件钩子，见坑 4。

---

## 注意事项

1. **需要重启 Claude Code 会话** 才能生效（settings.json 只在启动时读取）。OpenCode 的插件与 shell 配置则是热加载，无需重启。
2. 如果使用代理/转发器，确保代理端也正确处理 UTF-8 编码。
3. 这三个变量只影响 **子进程的文本编码**，不影响 Claude Code 本身与 API 的通信。
4. 如果遇到 `LC_ALL: cannot change locale` 警告，可忽略或在系统中安装 `en_US.UTF-8` locale。Windows Git Bash 通常不报此警告。
5. **改编码类的修复，验证时一定要抓字节，不要只看终端里"看着对不对"**。`xxd` / `spawnSync` 的 hex 输出能立刻区分"真的修好了"和"显示层碰巧对上了"：

   ```bash
   cmd //c "echo 中文" | xxd | head -1
   # 修好：e4b8 ade6 9687   （UTF-8）
   # 没修：d6d0 cec4         （GBK）
   ```