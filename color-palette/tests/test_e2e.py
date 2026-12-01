"""S7 end-to-end: derived artifacts -> headless CLI -> five outputs -> DB.

Uses temporary directories; never writes into the repository. Validates that
derived artifacts are present, consistent with extract_palettes' contract, and
consumable by the headless CLI.

Pillow dependency: only test_extractor_check_reports_fresh needs it, because
`extract_palettes.py --check` re-samples all 50 JPGs to verify artifacts are
not stale. The picker/export runtime imports no Pillow (verified separately);
build() imports it lazily.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import extract_palettes as ep  # noqa: E402


class E2ETest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.extractor = SCRIPTS / "extract_palettes.py"
        cls.picker = SCRIPTS / "palette_picker.py"

    def run_cli(self, out: Path, db: Path, *extra):
        return subprocess.run(
            [sys.executable, str(self.picker), "--no-ui", "--palette", "steel-sky",
             "--mode", "pair", "--out", str(out), "--db", str(db), *extra],
            capture_output=True, text=True, timeout=60)

    def test_derived_artifacts_present_and_consistent(self):
        refs = ROOT / "references"
        for name in ("palettes.json", "palettes.css", "palette-board.html",
                     "palette-meta.json"):
            self.assertTrue((refs / name).is_file(), name)
        data = json.loads((refs / "palettes.json").read_text(encoding="utf-8"))
        self.assertEqual(data["schemaVersion"], 2)
        self.assertEqual(len(data["palettes"]), 50)
        for p in data["palettes"]:
            self.assertEqual(len(p["stops"]), 5)
            self.assertIn("light", p["tokens"])
            self.assertIn("dark", p["tokens"])
            self.assertTrue(p["gradient"]["reconstructed"])

    def test_headless_full_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "tokens"
            db = Path(tmp) / "picker.db"
            result = self.run_cli(out, db, "--name", "e2e")
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout.strip().splitlines()[-1])

            # 5 files
            for name in ("selection.json", "tokens.css", "tokens.json",
                         "theme.css", "tailwind.config.js"):
                self.assertTrue((out / name).is_file(), name)
            self.assertEqual(report["outputs"], ["selection.json", "tokens.css",
                                                 "tokens.json", "theme.css",
                                                 "tailwind.config.js"])

            # selection contract
            sel = json.loads((out / "selection.json").read_text(encoding="utf-8"))
            self.assertEqual(sel["name"], "e2e")
            self.assertEqual(sel["palette"]["slug"], "steel-sky")
            for key in ("tokens", "contrast", "gate", "tweaks", "brand",
                        "deltaE", "deltaEMethod", "sourceStops", "outputs"):
                self.assertIn(key, sel)
            self.assertTrue(sel["gate"]["ok"], sel["gate"]["failures"])
            self.assertFalse(sel.get("gateOverride", False))

            # tokens.css exposes semantic + status, primitive only in comments
            css = (out / "tokens.css").read_text(encoding="utf-8")
            for role in ("bg", "surface", "fg", "primary", "on-primary", "ring"):
                self.assertIn(f"--{role}:", css)
            for status in ("success", "warning", "danger", "info"):
                self.assertIn(f"--{status}:", css)
            self.assertIn("/* --c-", css)

            # tokens.json is valid DTCG-shaped
            tj = json.loads((out / "tokens.json").read_text(encoding="utf-8"))
            self.assertIn("light", tj)
            self.assertIn("dark", tj)
            self.assertEqual(tj["light"]["primary"]["$type"], "color")

            # theme.css / tailwind config are syntactically sound
            theme = (out / "theme.css").read_text(encoding="utf-8")
            self.assertIn("@theme", theme)
            self.assertIn('[data-mode="dark"]', theme)
            r = subprocess.run(["node", "--check", str(out / "tailwind.config.js")],
                               capture_output=True, text=True, timeout=15)
            self.assertEqual(r.returncode, 0, r.stderr)

            # DB: 1 scheme + 1 run, override=0
            sys.path.insert(0, str(SCRIPTS))
            from picker_store import Store
            store = Store(db)
            try:
                schemes = store.list_schemes()
                self.assertEqual(len(schemes), 1)
                self.assertEqual(schemes[0]["name"], "e2e")
                runs = store.runs_for(report["schemeId"])
                self.assertEqual(len(runs), 1)
                self.assertEqual(runs[0]["override"], 0)
            finally:
                store.close()

    def test_override_path_records_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "tokens"
            db = Path(tmp) / "picker.db"
            result = self.run_cli(out, db, "--allow-weak-contrast")
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout.strip().splitlines()[-1])
            sel = json.loads((out / "selection.json").read_text(encoding="utf-8"))
            self.assertTrue(sel["gateOverride"])
            sys.path.insert(0, str(SCRIPTS))
            from picker_store import Store
            store = Store(db)
            try:
                runs = store.runs_for(report["schemeId"])
                self.assertEqual(runs[0]["override"], 1)
            finally:
                store.close()

    def test_contrast_standard_flag_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "tokens"
            db = Path(tmp) / "picker.db"
            result = self.run_cli(out, db, "--contrast-standard", "AA",
                                  "--name", "aa")
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout.strip().splitlines()[-1])
            self.assertEqual(report["gate"]["standard"], "AA")
            sel = json.loads((out / "selection.json").read_text(encoding="utf-8"))
            self.assertEqual(sel["gateStandard"], "AA")
            self.assertEqual(sel["gate"]["standard"], "AA")
            sys.path.insert(0, str(SCRIPTS))
            from picker_store import Store
            store = Store(db)
            try:
                runs = store.runs_for(report["schemeId"])
                self.assertEqual(json.loads(runs[0]["contrast_json"])["light"]["standard"],
                                 "AA")
            finally:
                store.close()

    def test_runtime_has_no_pillow_dependency(self):
        """picker/export/colour_ops must import with PIL blocked (stdlib-only)."""
        import os
        import tempfile
        blocker = (
            "import sys\n"
            "class _Block:\n"
            "    def find_spec(self, fullname, path=None, target=None):\n"
            "        if fullname == 'PIL' or fullname.startswith('PIL.'):\n"
            "            raise ImportError('PIL blocked')\n"
            "sys.meta_path.insert(0, _Block())\n"
        )
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "sitecustomize.py").write_text(blocker, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = d
            # Self-check: the blocker must actually prevent importing PIL,
            # otherwise this test is a false positive.
            self_check = "import PIL; print('PIL_LEAKED')"
            r0 = subprocess.run([sys.executable, "-c", self_check],
                                capture_output=True, text=True, timeout=20, env=env)
            self.assertNotIn("PIL_LEAKED", r0.stdout,
                             "PIL blocker is ineffective; test is invalid")
            self.assertNotEqual(r0.returncode, 0, "PIL blocker did not block")

            code = ("import sys; sys.path.insert(0, r'%s'); "
                    "import palette_picker, palette_export, colour_ops; "
                    "print('OK')" % SCRIPTS)
            r = subprocess.run([sys.executable, "-c", code],
                               capture_output=True, text=True, timeout=20, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("OK", r.stdout)

    def test_skill_frontmatter_and_doc_contract(self):
        import re
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        m = re.match(r"^---\n(.*?)\n---\n", skill, re.S)
        self.assertIsNotNone(m, "SKILL.md missing YAML frontmatter")
        fm = m.group(1)
        for key in ("name", "version", "description"):
            self.assertIsNotNone(re.search(rf"^{key}:", fm, re.M), key)
        desc = re.search(r"^description:(.*)$", fm, re.M).group(1)
        for word in ("选配色", "配色方案", "color palette", "design token"):
            self.assertIn(word, desc, f"description missing trigger: {word}")
        body = skill[m.end():]
        for section in ("CLI", "回报", "失败路径", "slug"):
            self.assertIn(section, body, section)

        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for section in ("目录结构", "5 种产物", "版本假设", "已知限制", "issue #74"):
            self.assertIn(section, readme, section)
        # Names used to be a hardcoded NAMES array; they now live in the meta
        # file, pinned to the card by `source`. The README must say so.
        self.assertIn("palette-meta.json", readme)
        self.assertIn("schemaVersion 2", readme)
        self.assertIn("`source`", readme)
        self.assertIn("版式", readme, "README must document the per-layout samplers")
        self.assertNotIn("标题从图中 OCR", readme, "README must not claim title OCR")

        # Counts and layout kinds are user-visible claims; they went stale once
        # (docs said 20 palettes / 3 layouts while the code had 50 / 4).
        count = len(json.loads(
            (ROOT / "references" / "palettes.json").read_text(encoding="utf-8"))["palettes"])
        layouts = len(ep.SAMPLE_LAYOUTS)
        for doc, text in (("SKILL.md", skill), ("README.md", readme)):
            self.assertNotIn("20 组", text, f"{doc} still advertises 20 palettes")
            self.assertNotIn("3 种版式", text, f"{doc} still advertises 3 layouts")
            self.assertNotIn("3 种卡片版式", text, f"{doc} still advertises 3 layouts")
            self.assertIn(f"{count} 组", text, f"{doc} must state the real count")
            self.assertIn(f"{layouts} 种", text, f"{doc} must state the real layout count")
        # every palette must be reachable from the quick reference
        for p in json.loads(
                (ROOT / "references" / "palettes.json").read_text(encoding="utf-8"))["palettes"]:
            self.assertIn(f"`{p['slug']}`", body, f"SKILL.md omits slug {p['slug']}")

    def test_extractor_check_reports_fresh(self):
        # --check never writes; exit 0 means gate ok + artifacts up to date.
        result = subprocess.run(
            [sys.executable, str(self.extractor), "--check"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("contrast gate OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
