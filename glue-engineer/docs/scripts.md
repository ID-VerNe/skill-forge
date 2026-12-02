# scripts

Auxiliary scripts (`scripts/`) for environment setup and quick operations. These are standalone Python scripts and shell setup scripts.

## Key Concepts

scripts 模块的主要功能：安装脚本和快速工具。

### Setup Scripts

`setup.sh` (Linux/macOS) and `setup.ps1` (Windows) automate the installation of glue-engineer dependencies and subagent definitions. Install the polyglot CLI, copy agent definitions to `~/.claude/agents/`, and configure permissions.

### Quick Tools

- `scout.py` — Quick library search wrapper
- `analyst.py` — Quick analysis wrapper
- `auditor.py` — Quick audit wrapper
- `license_ngram_check.py` — Standalone 8-gram overlap checker for license hygiene review

These scripts provide a simpler interface for common operations without the full `python -m polyglot` invocation.

### License N-gram Checker

`license_ngram_check.py` 是 license hygiene 的机检辅助：对比新增代码与上游参考目录，找出逐字重合的连续 token 片段。纯标准库、无 polyglot 依赖，可直接拷到被检查项目运行。

```bash
python scripts/license_ngram_check.py --new src/feature --upstream /path/to/upstream/src --n 8
```

退出码 `0` 无命中 / `1` 有命中 / `2` 参数或 IO 错误；`--json` 输出机器可读报告。命中是 review 信号，不是判决，详见 `docs/skill/license-hygiene.md`。

## Dependencies

scripts 模块依赖的 polyglot CLI。

- [[polyglot]] — All scripts call polyglot CLI commands internally

## Consumed By

哪些用户使用 scripts 模块。

- End users installing or quickly using glue-engineer