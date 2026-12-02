# tests

End-to-end test specifications for glue-engineer. Located in `tests/`.

## Key Concepts

tests 模块的核心概念：端到端测试用例。

### End-to-End Test

`test_e2e.py` exercises the full polyglot pipeline: scout, cross-search, cap-list, cap-match, bridge, and mvp-scope commands. Validates CLI output format and basic functionality.

## Test Specifications

具体测试用例清单，验证 CLI 各命令的正确性。

### CLI dispatcher handles all subcommands
Verify that `python -m polyglot <subcommand>` dispatches correctly for all registered subcommands and returns expected exit codes.

### Scout returns correct format
Verify that `python -m polyglot scout <lang> <keyword>` returns a list of candidate libraries with name, version, license, and description fields.

### Cross-search aggregates results
Verify that `python -m polyglot cross-search` aggregates results from multiple language backends into a unified output.

### Deep-init creates workspace
Verify that `python -m polyglot deep-init` creates the `.glue/deep/` directory structure with session.json.

### Validation catches missing fields
Verify that `deep-validate` correctly reports missing required fields in subagent outputs.

### License compatibility engine
Verify that `license.py` correctly classifies SPDX identifiers into the right reuse mode categories.

### MVP scoping produces P0/P1/P2
Verify that `mvp-scope` assigns priority levels to features and produces a sorted output.

## Issue 84

License hygiene 策略与 8-gram 机检的离线回归测试，位于 `test_license_ngram.py` 和 `test_license_hygiene_docs.py`。

### Identical files produce an overlap hit
Verify that a verbatim copy of an upstream file is reported as a hit, exits 1, and reports the full run length.

### Below-threshold similarity is clean
Verify that fewer than `n` shared tokens are not reported and the checker exits 0.

### Renamed identifiers do not produce false hits
Verify that structurally similar but independently renamed and reordered code does not trigger an 8-gram hit.

### Unicode comments are tokenized
Verify that copied Chinese comment text is detected, while unrelated Chinese prose is not.

### JSON contract and exit codes
Verify that `--json` emits `schema_version`, `status`, counts, and match records; exit codes are 0/1/2 as documented.

### Directory recursion skips binaries
Verify that directory scans recurse into source files, skip binary files and lockfiles, and honor `--ext`.

### Invalid paths fail with exit 2
Verify that a missing path or a scan set with no readable files produces a readable error and exit code 2.

### License hygiene docs stay linked
Verify that `SKILL.md`, the docs index, and the glossary all point at `docs/skill/license-hygiene.md`, and the checklist keeps its required sections, compatibility rules, and trace fields.

## Dependencies

tests 模块依赖的 polyglot 子模块。

- [[backends]] — Tests call scout/audit commands
- [[deep]] — Tests call deep-init/validate commands
- [[glue]] — Tests call mvp-scope command
- [[scripts]] — Tests execute `scripts/license_ngram_check.py`
- [[skill]] — Docs test reads the license-hygiene checklist