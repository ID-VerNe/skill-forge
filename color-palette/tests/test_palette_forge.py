import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
        """默认 adaptive 策略在 brand-primary/brand-accent 保留原值，strict 策略锁定 primary/accent。"""
        payload = pf.generate("#25CDBD", "#FF6600", 8)
        self.assertEqual(payload["brandPolicy"], "adaptive")
        self.assertGreaterEqual(payload["count"], 6)
        for cand in payload["candidates"]:
            for mode in ("light", "dark"):
                self.assertEqual(
                    {cand["tokens"][mode]["brand-primary"], cand["tokens"][mode]["brand-accent"]},
                    {"#25CDBD", "#FF6600"}, (cand["name"], mode))
                self.assertEqual(
                    {cand["tokens"][mode]["primary"], cand["tokens"][mode]["accent"]},
                    {"#25CDBD", "#FF6600"}, (cand["name"], mode))
                self.assertGreaterEqual(
                    pf.contrast(cand["tokens"][mode]["primary"], cand["tokens"][mode]["bg"]), 1.5)
                self.assertGreaterEqual(
                    pf.contrast(cand["tokens"][mode]["accent"], cand["tokens"][mode]["bg"]), 1.5)

        # 极暗色在暗色模式下仍会触发最小可见度拉离，避免融进深色画布
        dark_brand = pf.generate("#1E1B4B", "#F59E0B", 4)
        self.assertGreaterEqual(dark_brand["count"], 1)
        for cand in dark_brand["candidates"]:
            self.assertGreaterEqual(
                pf.contrast(cand["tokens"]["dark"]["primary"], cand["tokens"]["dark"]["bg"]), 2.2)

        strict_payload = pf.generate("#1D4ED8", "#B42318", 8, brand_policy="strict")
        self.assertEqual(strict_payload["brandPolicy"], "strict")
        self.assertGreaterEqual(strict_payload["count"], 1)
        for cand in strict_payload["candidates"]:
            for mode in ("light", "dark"):
                self.assertEqual(
                    {cand["tokens"][mode]["primary"], cand["tokens"][mode]["accent"]},
                    {"#1D4ED8", "#B42318"}, (cand["name"], mode))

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
        """品牌色用于文字时走 *-ink 变体，在 bg 和 surface 上都必须 >=4.5。"""
        payload = pf.generate("#25CDBD", "#FF6600", 8)
        for cand in payload["candidates"]:
            for mode in ("light", "dark"):
                roles = cand["tokens"][mode]
                for bg_role in ("bg", "surface"):
                    self.assertGreaterEqual(pf.contrast(roles["primary-ink"], roles[bg_role]), 4.5)
                    self.assertGreaterEqual(pf.contrast(roles["accent-ink"], roles[bg_role]), 4.5)
                    self.assertGreaterEqual(pf.contrast(roles["support-ink"], roles[bg_role]), 4.5)

    def test_achromatic_input_and_dark_deep_and_dedup(self):
        """无彩色主色不注入噪声色相，暗色 *-deep 不塌缩，同色输入去重。"""
        achrom = pf.generate("#808080", None, 8)
        self.assertTrue(achrom["accentDerived"])
        self.assertGreaterEqual(achrom["count"], 6)
        self.assertGreater(pf.to_lch(achrom["accent"])[1], 0.08)

        for cand in achrom["candidates"]:
            dark = cand["tokens"]["dark"]
            self.assertGreater(pf.to_lch(dark["primary-deep"])[0], pf.to_lch(dark["bg"])[0] + 0.05)
            self.assertGreater(pf.to_lch(dark["support-deep"])[0], pf.to_lch(dark["bg"])[0] + 0.05)

        ident = pf.generate("#0055FF", "#0055FF", 8)
        skipped_keys = {s["key"] for s in ident["skipped"]}
        self.assertIn("complementA", skipped_keys)
        self.assertIn("analogousA", skipped_keys)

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
        _, acc_c, acc_h = pf.to_lch(payload["accent"])
        self.assertGreaterEqual(acc_c, 0.10)
        self.assertFalse(78.0 <= acc_h <= 126.0, f"accent fell into murky olive zone: {acc_h}")

        dark_payload = pf.generate("#1E1B4B", None, 4)
        self.assertGreaterEqual(pf.to_lch(dark_payload["accent"])[0], 0.60)

        soft = pf.derive_accent("#25CDBD", "soft")
        vivid = pf.derive_accent("#25CDBD", "vivid")
        clash = pf.derive_accent("#25CDBD", "clash")
        self.assertGreater(pf.to_lch(vivid)[1], pf.to_lch(soft)[1])
        self.assertGreater(pf.hue_gap(pf.to_lch(vivid)[2], pf.to_lch(clash)[2]), 40)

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
            self.assertIn(f"--on-{role}:", css)
        self.assertIn("--gradient-brand:", css)

    def test_selection_json_contract(self):
        doc = json.loads(pf.render_selection_json(self.payload, self.cand))
        self.assertEqual(doc["schemaVersion"], 1)
        self.assertEqual(set(doc["tokens"]), {"light", "dark"})
        self.assertTrue(doc["gate"]["ok"])
        self.assertEqual(doc["generator"]["primary"], "#0055FF")
        self.assertEqual(doc["generator"]["accent"], "#FF6B35")
        self.assertEqual(doc["generator"]["brandPolicy"], "adaptive")
        self.assertIn("from", doc["gradient"])

    def test_demo_escapes_name_and_is_self_contained(self):
        """demo 必须转义方案名且 file:// 可用：无外链、无 fetch。"""
        xss_payload = pf.generate("#0055FF", "#FF6B35", 2, '<script>alert(1)</script>')
        html = pf.render_demo(xss_payload)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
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
            with mock.patch.object(pf.px, "open_browser") as mock_open:
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = pf.main(["--out", tmp])
            self.assertEqual(rc, 0)
            mock_open.assert_called_once()
            self.assertTrue(mock_open.call_args.args[0].endswith("/demo.html"))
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
            with mock.patch.object(pf.px, "open_browser"):
                with contextlib.redirect_stdout(io.StringIO()):
                    pf.main(["--primary", "#0055FF", "--accent", "#FF6B35", "--out", first])
            source = json.loads((Path(first) / "candidates.json").read_text(encoding="utf-8"))
            target = source["candidates"][2]
            with tempfile.TemporaryDirectory() as second:
                with contextlib.redirect_stdout(io.StringIO()):
                    pf.main(["--from", str(Path(first) / "candidates.json"),
                             "--pick", target["id"], "--out", second, "--no-demo"])
                out = json.loads((Path(second) / "candidates.json").read_text(encoding="utf-8"))
        self.assertEqual(out["primary"], target["tokens"]["light"]["brand-primary"])
        self.assertEqual(out["accent"], target["tokens"]["light"]["brand-accent"])
        self.assertEqual(out["derivedFrom"]["candidateId"], target["id"])
        self.assertFalse(out["primaryDefaulted"])
        self.assertEqual(out["count"], 8)

    def test_strict_brand_policy_cli_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(io.StringIO()):
                rc = pf.main(["--primary", "#1D4ED8", "--accent", "#B42318",
                              "--brand-policy", "strict", "--out", tmp, "--no-demo"])
            self.assertEqual(rc, 0)
            payload = json.loads((Path(tmp) / "candidates.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["brandPolicy"], "strict")
        self.assertEqual(payload["candidates"][0]["tokens"]["dark"]["primary"], "#1D4ED8")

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
            with mock.patch.object(pf.px, "open_browser") as mock_open:
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = pf.main(["--primary", "#0055FF", "--accent", "#FF6B35",
                                  "--out", tmp, "--name", "e2e"])
            self.assertEqual(rc, 0)
            mock_open.assert_called_once()
            self.assertTrue((Path(tmp) / "candidates.json").exists())
            html = (Path(tmp) / "demo.html").read_text(encoding="utf-8")
            self.assertIn("候选配色", html)
            self.assertIn("e2e", html)

    def test_no_open_flag_skips_browser(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(pf.px, "open_browser") as mock_open:
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = pf.main(["--primary", "#0055FF", "--out", tmp, "--no-open"])
            self.assertEqual(rc, 0)
            mock_open.assert_not_called()
            self.assertTrue((Path(tmp) / "demo.html").exists())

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


class TestForgePickerIntegration(unittest.TestCase):
    def _req(self, url, method="GET", payload=None):
        import urllib.error
        import urllib.request
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_forge_api_preview_select_and_history_roundtrip(self):
        import palette_picker as pp
        from picker_store import Store
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from httpfixture import serving

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "picker.db")
            state = {"palettes": pp.load_palettes(),
                     "args": {"use": "dashboard", "mode": "pair", "name": "forge-test", "brand": None}}
            out = Path(tmp) / "out"
            server = pp.PickerServer(("127.0.0.1", 0), pp.Handler, state, store, out)
            url = f"http://127.0.0.1:{server.server_port}"
            with serving(server, store.close):
                st, forge_data = self._req(url + "/api/forge", "POST", {
                    "primary": "#25CDBD", "accent": None, "brandPolicy": "adaptive"
                })
                self.assertEqual(st, 200, forge_data)
                self.assertGreaterEqual(forge_data["count"], 6)
                first = forge_data["candidates"][0]
                self.assertTrue(first["slug"].startswith("forge-"))

                st, pv = self._req(url + "/api/preview", "POST", {
                    "paletteId": first["slug"], "mode": "pair", "standard": "AAA",
                    "tweaks": {"lightness": 5, "hue": -10},
                    "forge": {"primary": "#25CDBD", "accent": None, "brandPolicy": "adaptive"}
                })
                self.assertEqual(st, 200, pv)
                self.assertIn("light", pv["roles"])
                self.assertIn("dark", pv["roles"])
                self.assertIn("status", pv)

                st, sel = self._req(url + "/api/select", "POST", {
                    "paletteId": first["slug"], "mode": "pair", "standard": "AAA",
                    "name": "双色方案", "tweaks": {"lightness": 5},
                    "forge": {"primary": "#25CDBD", "accent": None, "brandPolicy": "adaptive"}
                })
                self.assertEqual(st, 200, sel)
                self.assertEqual(sel["outputs"], list(px.OUTPUT_FILES))
                for fname in px.OUTPUT_FILES:
                    self.assertTrue((out / fname).is_file(), fname)
                css = (out / "tokens.css").read_text(encoding="utf-8")
                self.assertIn("--brand-primary:", css)
                self.assertIn("--on-success:", css)
                self.assertIn("--gradient-brand:", css)

                st, hist = self._req(url + f"/api/history/{sel['schemeId']}")
                self.assertEqual(st, 200, hist)
                self.assertEqual(hist["scheme"]["palette_id"], first["slug"])

                st_bad, _ = self._req(url + "/api/forge", "POST", {"primary": "not-hex"})
                self.assertEqual(st_bad, 400)

                st, swapped = self._req(url + "/api/preview", "POST", {
                    "paletteId": "forge-mono", "mode": "light", "standard": "AAA",
                    "slotSources": {"bg": "forge-analogous"},
                    "forge": {"primary": "#25CDBD", "accent": None, "brandPolicy": "adaptive"}
                })
                self.assertEqual(st, 200, swapped)
                st_a, ana = self._req(url + "/api/preview", "POST", {
                    "paletteId": "forge-analogous", "mode": "light", "standard": "AAA",
                    "forge": {"primary": "#25CDBD", "accent": None, "brandPolicy": "adaptive"}
                })
                self.assertEqual(st_a, 200, ana)
                self.assertEqual(swapped["roles"]["light"]["bg"], ana["roles"]["light"]["bg"])

                st_unk, _ = self._req(url + "/api/preview", "POST", {
                    "paletteId": "forge-mono", "mode": "light", "standard": "AAA",
                    "slotSources": {"bg": "no-such-palette"},
                    "forge": {"primary": "#25CDBD", "accent": None, "brandPolicy": "adaptive"}
                })
                self.assertEqual(st_unk, 400)

                st_bh, bh_pv = self._req(url + "/api/preview", "POST", {
                    "paletteId": "forge-mono", "mode": "light", "standard": "AAA",
                    "brandHex": "#FF3366",
                    "forge": {"primary": "#25CDBD", "accent": None, "brandPolicy": "strict"}
                })
                self.assertEqual(st_bh, 200, bh_pv)
                self.assertEqual(bh_pv["roles"]["light"]["brand-primary"], "#FF3366")
                self.assertEqual(bh_pv["roles"]["light"]["primary"], "#FF3366")

    def test_forge_serve_confirm_writes_five_exports(self):
        import threading
        import urllib.request
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "serve-out"
            out.mkdir()
            payload = pf.generate("#25CDBD", "#FF6600", 8, "serve-test")
            payload["interactive"] = True
            html_doc = pf.render_demo(payload)
            port = pf._find_port(18910, 20)
            holder: dict = {}

            def _run():
                holder["res"] = pf.serve_demo(payload, html_doc, out, port, auto_open=False)

            t = threading.Thread(target=_run, daemon=True)
            t.start()
            import time
            for _ in range(40):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1) as r:
                        self.assertEqual(r.status, 200)
                        break
                except OSError:
                    time.sleep(0.05)

            st, res = self._req(f"http://127.0.0.1:{port}/api/confirm", "POST", {"id": "05"})
            self.assertEqual(st, 200, res)
            self.assertEqual(res["candidateId"], "05")
            self.assertEqual(res["outputs"], list(px.OUTPUT_FILES))
            for fname in px.OUTPUT_FILES:
                self.assertTrue((out / fname).is_file(), fname)
            t.join(timeout=5)
            self.assertFalse(t.is_alive())
            self.assertEqual(holder["res"]["candidateId"], "05")

    def test_logo_third_colour_tokens_and_controls(self):
        payload = pf.generate("#25CDBD", "#FF6600", 8, "三色测试", logo="#FFEF2C")
        self.assertEqual(payload["logo"], "#FFEF2C")
        self.assertGreaterEqual(payload["count"], 6)
        for cand in payload["candidates"]:
            for mode in ("light", "dark"):
                roles = cand["tokens"][mode]
                self.assertEqual(roles["brand-logo"], "#FFEF2C")
                self.assertEqual(roles["logo"], "#FFEF2C")
                self.assertGreaterEqual(pf.contrast(roles["logo"], roles["logo-bg"]), 4.5)
        html_doc = pf.render_demo(payload)
        self.assertIn('id="logo-style"', html_doc)
        self.assertIn('id="support-mode"', html_doc)
        self.assertIn("Logo #FFEF2C", html_doc)

    def test_accent_mood_help_matches_default_clash(self):
        help_text = pf.build_parser().format_help()
        self.assertIn("clash（默认）", help_text)

    def test_demo_js_exports_reflect_logo_and_support_toggles(self):
        import shutil
        import subprocess
        if not shutil.which("node"):
            self.skipTest("node unavailable")
        payload = pf.generate("#25CDBD", "#FF6600", 4, "导出同步测试", logo="#FFEF2C")
        cands = []
        for cand in payload["candidates"]:
            item = dict(cand)
            item["tokensCss"] = pf.render_tokens_css(payload, cand)
            item["selectionJson"] = pf.render_selection_json(payload, cand)
            cands.append(item)
        data_json = json.dumps({**payload, "candidates": cands}, ensure_ascii=False)
        demo_js = (ROOT / "web" / "demo.js").read_text(encoding="utf-8")
        script = r"""
const vm = require('vm');
const dataText = process.env.FORGE_DATA;
const listeners = {};
const elements = {};
function makeEl(id) {
  if (elements[id]) return elements[id];
  const el = {
    id, innerHTML: '', textContent: '', value: '', hidden: false,
    dataset: {}, style: { setProperty() {} },
    classList: { toggle() {}, add() {}, remove() {} },
    setAttribute() {},
    addEventListener(ev, fn) { (listeners[id + ':' + ev] = listeners[id + ':' + ev] || []).push(fn); },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    select() {}, click() {}, remove() {}
  };
  elements[id] = el;
  return el;
}
elements['forge-data'] = { textContent: dataText };
let copied = '';
let downloaded = '';
const sandbox = {
  window: {},
  location: { protocol: 'file:' },
  navigator: { clipboard: { writeText(t) { copied = t; return Promise.resolve(); } } },
  Blob: class { constructor(parts) { this.parts = parts; } },
  URL: { createObjectURL(b) { downloaded = b.parts.join(''); return 'blob:1'; }, revokeObjectURL() {} },
  setTimeout, clearTimeout,
  document: {
    getElementById: makeEl,
    createElement() { return makeEl('_tmp_' + Math.random()); },
    body: { appendChild() {} }
  }
};
vm.runInNewContext(process.env.DEMO_JS, sandbox);
listeners['logo-style:click'][0]({ target: { closest() { return { dataset: { logo: 'deep' } }; } } });
listeners['support-mode:click'][0]({ target: { closest() { return { dataset: { sup: 'three' } }; } } });
listeners['copy-css:click'][0]();
listeners['download-json:click'][0]();
process.stdout.write(JSON.stringify({ copied, downloaded }));
"""
        env = {**__import__("os").environ, "FORGE_DATA": data_json, "DEMO_JS": demo_js}
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, env=env, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        sel = json.loads(out["downloaded"])
        self.assertEqual(sel["logoOptions"], {"logoStyle": "deep", "supportMode": "three"})
        self.assertEqual(sel["tokens"]["light"]["logo-bg"], sel["tokens"]["light"]["primary-deep"])
        self.assertEqual(sel["tokens"]["light"]["support"], "#FFEF2C")
        self.assertIn(f"--logo-bg: {sel['tokens']['light']['primary-deep']};", out["copied"])
        self.assertIn("--support: #FFEF2C;", out["copied"])


if __name__ == "__main__":
    unittest.main()
