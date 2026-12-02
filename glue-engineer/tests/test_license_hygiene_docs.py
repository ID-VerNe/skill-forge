"""Docs contract tests for the license hygiene policy (issue #84)."""

import os
import subprocess
import sys
import unittest

SKILL_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
CHECKLIST = os.path.join(SKILL_ROOT, "docs", "skill", "license-hygiene.md")
SCRIPT = os.path.join(SKILL_ROOT, "scripts", "license_ngram_check.py")


def _read(relative: str) -> str:
    with open(os.path.join(SKILL_ROOT, relative), "r", encoding="utf-8") as handle:
        return handle.read()


class LicenseHygieneDocsTests(unittest.TestCase):
    def test_skill_md_routes_to_license_hygiene(self):
        skill = _read("SKILL.md")

        self.assertIn("## License hygiene", skill)
        self.assertIn("docs/skill/license-hygiene.md", skill)
        self.assertIn("能依赖就不复制", skill)
        self.assertIn("clean-room", skill)
        self.assertIn("8-gram", skill)
        self.assertIn("request changes", skill)
        self.assertIn("1b 可复制分支", skill)
        self.assertIn("绑死架构信号", skill)
        self.assertIn("polyglot/deep/license.py", skill)
        self.assertIn("类别级粗判", skill)
        self.assertIn("avoid > reference_only > port > wrap > copy", skill)
        for trigger in ("无 license", "商业许可", "与目标不兼容"):
            self.assertIn(trigger, skill)

    def test_checklist_keeps_required_sections(self):
        checklist = _read(os.path.join("docs", "skill", "license-hygiene.md"))

        for heading in (
            "## 决策流程",
            "### 兼容性判定",
            "### 绑死架构信号",
            "## Layer 1：能当依赖，就用依赖",
            "## Layer 2：clean-room 重写",
            "### 读什么",
            "### 不读什么 / 不搬什么",
            "### 怎么留痕",
            "### 怎么标注 inspired by",
            "## Layer 3：review 检查点",
            "## 边界",
        ):
            self.assertIn(heading, checklist)
        for phrase in ("依赖 ≠ 复制", "inspired by", "ported from", "8-gram", "trace",
                       "GPL-3.0 → GPL-3.0", "GPL-2.0-only", "四条均不成立",
                       "同等 copyleft", "AGPL-3.0 → GPL-3.0",
                       "avoid > reference_only > port > wrap > copy",
                       "source_license", "target_license"):
            self.assertIn(phrase, checklist)

    def test_docs_indexes_point_at_the_checklist(self):
        readme = _read(os.path.join("docs", "skill", "README.md"))
        index = _read(os.path.join("docs", "skill", "skill.md"))
        glossary = _read(os.path.join("docs", "Glossary.md"))
        scripts = _read(os.path.join("docs", "scripts.md"))
        tests = _read(os.path.join("docs", "tests.md"))

        self.assertIn("license-hygiene", readme)
        self.assertIn("[[license-hygiene]]", index)
        self.assertIn("License Hygiene", glossary)
        self.assertIn("license_ngram_check.py", scripts)
        self.assertIn("Issue 84", tests)

    def test_script_help_is_available(self):
        result = subprocess.run(
            [sys.executable, SCRIPT, "--help"],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )

        self.assertEqual(result.returncode, 0)
        self.assertIn("--new", result.stdout)
        self.assertIn("--upstream", result.stdout)


if __name__ == "__main__":
    unittest.main()
