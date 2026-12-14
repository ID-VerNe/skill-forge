import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import palette_forge as pf  # noqa: E402
import palette_export as px  # noqa: E402


class TestInputValidation(unittest.TestCase):
    def test_rejects_bad_hex(self):
        for bad in ("0055FF", "#0055F", "#GGGGGG", "", None, "#0055FFFF", 123):
            with self.assertRaises(SystemExit, msg=bad):
                pf.parse_hex(bad, "--primary")

    def test_accepts_and_normalises_hex(self):
        self.assertEqual(pf.parse_hex("#0055ff", "--primary"), "#0055FF")


class TestGenerate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = pf.generate("#0055FF", "#FF6B35", 8, "测试方案")

    def test_default_count(self):
        self.assertEqual(self.payload["count"], 8)
        self.assertEqual(len(self.payload["candidates"]), 8)

    def test_all_candidates_pass_aaa_gate(self):
        for cand in self.payload["candidates"]:
            self.assertTrue(cand["gate"]["ok"], (cand["name"], cand["gate"]["failures"]))
            self.assertEqual(cand["gate"]["standard"], "AAA")

    def test_status_contrast_meets_floor(self):
        """状态色必须按各自 bg 实测 >=4.5，不能沿用固定色糊弄过去。"""
        for cand in self.payload["candidates"]:
            for mode in ("light", "dark"):
                bg = cand["tokens"][mode]["bg"]
                for role, hexv in cand["status"][mode].items():
                    self.assertGreaterEqual(
                        pf.contrast(hexv, bg), 4.5,
                        f"{cand['name']} {mode} {role} {hexv} on {bg}")

    def test_candidates_are_not_near_duplicates(self):
        cands = self.payload["candidates"]
        for i, a in enumerate(cands):
            for b in cands[i + 1:]:
                self.assertGreaterEqual(pf.similarity(a, b), 0.03,
                                        (a["name"], b["name"]))

    def test_roles_are_complete(self):
        for cand in self.payload["candidates"]:
            for mode in ("light", "dark"):
                self.assertEqual(set(cand["tokens"][mode]), set(pf.ROLES))

    def test_brand_colours_are_never_rewritten(self):
        """品牌色是锚点：每个候选的 primary/accent 必须原样取自两个输入色。"""
        payload = pf.generate("#25CDBD", "#FF6600", 8)
        for cand in payload["candidates"]:
            for mode in ("light", "dark"):
                self.assertEqual(
                    {cand["tokens"][mode]["primary"], cand["tokens"][mode]["accent"]},
                    {"#25CDBD", "#FF6600"}, (cand["name"], mode))

    def test_six_colour_formulas_present(self):
        """六个配色公式都要出现在候选里：单色/邻近/互补/三角/分裂互补/矩形。"""
        formulas = {c["axes"]["formula"] for c in self.payload["candidates"]}
        self.assertEqual(formulas, {"mono", "analogous", "complement",
                                    "triad", "split", "tetrad"})

    def test_support_colour_follows_formula(self):
        """非单色公式的辅助色必须与主色有明显色相差。"""
        for cand in self.payload["candidates"]:
            if cand["axes"]["formula"] == "mono":
                continue
            for mode in ("light", "dark"):
                roles = cand["tokens"][mode]
                gap = pf.hue_gap(pf.to_lch(roles["support"])[2],
                                 pf.to_lch(roles["primary"])[2])
                self.assertGreater(gap, 20, (cand["name"], mode, gap))

    def test_ink_variants_are_readable_on_canvas(self):
        """品牌色用于文字时走 *-ink 变体，必须 >=4.5。"""
        payload = pf.generate("#25CDBD", "#FF6600", 8)
        for cand in payload["candidates"]:
            for mode in ("light", "dark"):
                roles = cand["tokens"][mode]
                self.assertGreaterEqual(pf.contrast(roles["primary-ink"], roles["bg"]), 4.5)
                self.assertGreaterEqual(pf.contrast(roles["accent-ink"], roles["bg"]), 4.5)

    def test_status_on_colour_is_readable_pair(self):
        """badge 文字色只能是黑或白，且必须与状态色有足够反差。"""
        for cand in self.payload["candidates"]:
            for mode in ("light", "dark"):
                for role, value in cand["statusOn"][mode].items():
                    self.assertIn(value, ("#FFFFFF", "#000000"), (cand["name"], role))
                    self.assertGreaterEqual(
                        pf.contrast(cand["status"][mode][role], value), 4.5,
                        (cand["name"], mode, role))

    def test_accent_derived_when_missing(self):
        payload = pf.generate("#7B2BBE", None, 6)
        self.assertTrue(payload["accentDerived"])
        self.assertTrue(pf.HEX_RE.match(payload["accent"]))
        self.assertEqual(payload["count"], 6)

    def test_identical_input_colours_still_valid(self):
        """两个色相同/极近时，主次互换的候选会被去重，但不能崩也不能输出坏候选。"""
        payload = pf.generate("#0055FF", "#0055FF", 8)
        self.assertGreaterEqual(payload["count"], 1)
        for cand in payload["candidates"]:
            self.assertTrue(cand["gate"]["ok"])

    def test_count_below_recipe_total(self):
        payload = pf.generate("#0055FF", "#FF6B35", 3)
        self.assertEqual(payload["count"], 3)
        self.assertEqual([c["id"] for c in payload["candidates"]], ["01", "02", "03"])


class TestNegativeCases(unittest.TestCase):
    def test_fit_status_repairs_low_contrast(self):
        """反向用例：把状态色放在近黑底上，必须被修到 >=4.5。"""
        bad = dict(pf.STATUS_LIGHT)
        fixed = pf.fit_status(bad, "#090A1E")
        for role, hexv in fixed.items():
            self.assertGreaterEqual(pf.contrast(hexv, "#090A1E"), 4.5, role)

    def test_gate_rejects_bad_tokens(self):
        """反向用例：fg 与 bg 相同，门禁必须判定失败。"""
        roles = {role: "#808080" for role in pf.ROLES}
        gate = px.evaluate_gate({"tokens": {"light": roles}}, "AAA")
        self.assertFalse(gate["ok"])
        metrics = {f["metric"] for f in gate["failures"]}
        self.assertIn("fgOnBg", metrics)

    def test_similarity_flags_identical_candidates(self):
        a = pf.build_candidate("#0055FF", "#FF6B35", pf.RECIPES[0])
        b = pf.build_candidate("#0055FF", "#FF6B35", pf.RECIPES[0])
        self.assertLess(pf.similarity(a, b), 0.001)


class TestArtifacts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = pf.generate("#0055FF", "#FF6B35", 8, "测试方案")
        cls.cand = cls.payload["candidates"][0]

    def test_tokens_css_importable_without_attributes(self):
        css = pf.render_tokens_css(self.payload, self.cand)
        self.assertIn(":root {", css)
        self.assertIn('[data-mode="dark"]', css)
        for role in pf.ROLES:
            self.assertIn(f"--{role}:", css)
        for role in pf.STATUS_ROLES:
            self.assertIn(f"--{role}:", css)

    def test_selection_json_contract(self):
        doc = json.loads(pf.render_selection_json(self.payload, self.cand))
        self.assertEqual(doc["schemaVersion"], 1)
        self.assertEqual(set(doc["tokens"]), {"light", "dark"})
        self.assertTrue(doc["gate"]["ok"])
        self.assertEqual(doc["generator"]["primary"], "#0055FF")
        self.assertEqual(doc["generator"]["accent"], "#FF6B35")

    def test_demo_is_self_contained(self):
        """demo 必须 file:// 可用：无外链、无 fetch。"""
        html = pf.render_demo(self.payload)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("fetch(", html)
        self.assertNotIn("<link", html)
        self.assertIn('id="forge-data"', html)
        self.assertIn('id="copy-css"', html)
        self.assertIn('id="download-json"', html)

    def test_demo_embeds_every_candidate(self):
        html = pf.render_demo(self.payload)
        for cand in self.payload["candidates"]:
            self.assertIn(cand["name"], html)


class TestDefaultsAndIteration(unittest.TestCase):
    def test_runs_with_no_colour_arguments(self):
        """什么都不说：走默认主色 + 派生强调色，仍要出满 8 组。"""
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(io.StringIO()):
                rc = pf.main(["--out", tmp])
            self.assertEqual(rc, 0)
            payload = json.loads((Path(tmp) / "candidates.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["primary"], pf.DEFAULT_PRIMARY)
        self.assertTrue(payload["primaryDefaulted"])
        self.assertTrue(payload["accentDerived"])
        self.assertEqual(payload["count"], 8)

    def test_primary_only(self):
        """只说主题色：强调色自动派生，主色不被标记为默认值。"""
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(io.StringIO()):
                pf.main(["--primary", "#E11D48", "--out", tmp, "--no-demo"])
            payload = json.loads((Path(tmp) / "candidates.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["primary"], "#E11D48")
        self.assertFalse(payload["primaryDefaulted"])
        self.assertTrue(payload["accentDerived"])

    def test_iterate_from_previous_candidate(self):
        """拍板后继续改：以某候选的实际主色/强调色为起点再生成一轮。"""
        with tempfile.TemporaryDirectory() as first:
            with contextlib.redirect_stdout(io.StringIO()):
                pf.main(["--primary", "#0055FF", "--accent", "#FF6B35", "--out", first])
            source = json.loads((Path(first) / "candidates.json").read_text(encoding="utf-8"))
            target = source["candidates"][2]
            with tempfile.TemporaryDirectory() as second:
                with contextlib.redirect_stdout(io.StringIO()):
                    pf.main(["--from", str(Path(first) / "candidates.json"),
                             "--pick", target["id"], "--out", second, "--no-demo"])
                out = json.loads((Path(second) / "candidates.json").read_text(encoding="utf-8"))
        self.assertEqual(out["primary"], target["tokens"]["light"]["primary"])
        self.assertEqual(out["accent"], target["tokens"]["light"]["accent"])
        self.assertEqual(out["derivedFrom"]["candidateId"], target["id"])
        self.assertFalse(out["primaryDefaulted"])
        self.assertEqual(out["count"], 8)

    def test_unknown_pick_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(io.StringIO()):
                pf.main(["--primary", "#0055FF", "--out", tmp, "--no-demo"])
            with self.assertRaises(SystemExit):
                pf.main(["--from", str(Path(tmp) / "candidates.json"),
                         "--pick", "99", "--out", tmp, "--no-demo"])


class TestCli(unittest.TestCase):
    def test_writes_both_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(io.StringIO()):
                rc = pf.main(["--primary", "#0055FF", "--accent", "#FF6B35",
                              "--out", tmp, "--name", "e2e"])
            self.assertEqual(rc, 0)
            self.assertTrue((Path(tmp) / "candidates.json").exists())
            html = (Path(tmp) / "demo.html").read_text(encoding="utf-8")
            self.assertIn("候选配色", html)
            self.assertIn("e2e", html)

    def test_no_demo_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(io.StringIO()):
                pf.main(["--primary", "#0055FF", "--out", tmp, "--no-demo"])
            self.assertTrue((Path(tmp) / "candidates.json").exists())
            self.assertFalse((Path(tmp) / "demo.html").exists())

    def test_count_bounds(self):
        for bad in ("0", "99"):
            with self.assertRaises(SystemExit):
                with contextlib.redirect_stdout(io.StringIO()):
                    pf.main(["--primary", "#0055FF", "--count", bad])


if __name__ == "__main__":
    unittest.main()
