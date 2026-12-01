"""S6 export tests: five formats + contrast gate + end-to-end write."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import extract_palettes as ep  # noqa: E402
import palette_export as px  # noqa: E402
import palette_picker as pp  # noqa: E402


def sample_selection(mode="pair"):
    p = pp.load_palettes()[0]
    return pp.make_selection(p, mode, "export-test", "dashboard")


class GateTest(unittest.TestCase):
    def test_clean_selection_passes(self):
        gate = px.evaluate_gate(sample_selection())
        self.assertTrue(gate["ok"], gate["failures"])
        self.assertEqual(gate["failures"], [])
        self.assertIn("light", gate["measurements"])
        self.assertIn("dark", gate["measurements"])

    def test_low_contrast_fails_with_detail(self):
        sel = sample_selection("pair")
        # Force fg == bg so fgOnBg -> 1, well below the threshold.
        sel["tokens"]["light"]["fg"] = sel["tokens"]["light"]["bg"]
        gate = px.evaluate_gate(sel)
        self.assertFalse(gate["ok"])
        fail = [f for f in gate["failures"]
                if f["mode"] == "light" and f["metric"] == "fgOnBg"]
        self.assertEqual(len(fail), 1)
        self.assertEqual(fail[0]["min"], ep.MIN_FG_CONTRAST)
        self.assertLess(fail[0]["actual"], ep.MIN_FG_CONTRAST)
        self.assertIn("light fgOnBg", fail[0]["detail"])

    def test_all_thresholds_are_measured(self):
        gate = px.evaluate_gate(sample_selection())
        self.assertEqual(set(gate["measurements"]["light"]), set(ep.THRESHOLDS))

    def test_missing_mode_is_skipped(self):
        sel = sample_selection("light")
        gate = px.evaluate_gate(sel)
        self.assertEqual(set(gate["measurements"]), {"light"})


class ExportFormatTest(unittest.TestCase):
    def setUp(self):
        self.selection = sample_selection()
        self.gate = px.evaluate_gate(self.selection)
        self.exports = px.build_exports(self.selection, self.gate)

    def test_all_five_files_present(self):
        self.assertEqual(set(self.exports), set(px.OUTPUT_FILES))
        for name, content in self.exports.items():
            self.assertTrue(content.strip(), f"{name} empty")

    def test_selection_json_is_valid_and_lists_outputs(self):
        doc = json.loads(self.exports["selection.json"])
        self.assertEqual(doc["outputs"], list(px.OUTPUT_FILES))
        self.assertTrue(doc["gate"]["ok"])
        self.assertIn("tokens", doc)
        self.assertIn("deltaEMethod", doc)

    def test_tokens_css_has_semantic_and_status(self):
        css = self.exports["tokens.css"]
        for role in ep.ROLE_ORDER:
            self.assertIn(f"--{role}:", css)
        for status in px.STATUS_ROLES:
            self.assertIn(f"--{status}:", css)
        self.assertIn("--gradient-brand:", css)
        self.assertIn('[data-palette=', css)
        self.assertIn('[data-mode="light"]', css)
        self.assertIn('[data-mode="dark"]', css)
        # primitive ramp is comment-only
        self.assertIn("/* --c-", css)

    def test_tokens_json_dtc_shape(self):
        doc = json.loads(self.exports["tokens.json"])
        self.assertIn("light", doc)
        self.assertIn("dark", doc)
        self.assertIn("status", doc)
        leaf = doc["light"]["primary"]
        self.assertEqual(leaf["$type"], "color")
        self.assertTrue(leaf["$value"].startswith("#"))
        self.assertEqual(doc["status"]["success"]["$type"], "color")

    def test_theme_css_tailwind_v4(self):
        css = self.exports["theme.css"]
        self.assertIn("@theme {", css)
        self.assertIn("--color-bg:", css)
        self.assertIn('--color-primary:', css)
        self.assertIn('[data-mode="dark"]', css)

    def test_tailwind_config_is_valid_js(self):
        js = self.exports["tailwind.config.js"]
        self.assertIn("module.exports", js)
        self.assertIn("theme", js)
        self.assertIn("extend", js)
        self.assertIn("colors", js)
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "tailwind.config.js"
            f.write_text(js, encoding="utf-8")
            import subprocess
            r = subprocess.run(["node", "--check", str(f)],
                               capture_output=True, text=True, timeout=15)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_exposed_tokens_only_semantic_status(self):
        doc = json.loads(self.exports["tokens.json"])
        for mode in ("light", "dark"):
            for key in doc[mode]:
                self.assertIn(key, ep.ROLE_ORDER)


class WriteExportTest(unittest.TestCase):
    def test_write_exports_creates_all_files(self):
        sel = sample_selection()
        gate = px.evaluate_gate(sel)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "tokens"
            paths = px.write_exports(out, sel, gate)
            self.assertEqual(paths, list(px.OUTPUT_FILES))
            for name in px.OUTPUT_FILES:
                self.assertTrue((out / name).is_file(), name)
            self.assertEqual(
                json.loads((out / "selection.json").read_text(encoding="utf-8"))["outputs"],
                list(px.OUTPUT_FILES))


class HeadlessExportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "tokens"
        self.db = Path(self.tmp.name) / "picker.db"
        self.script = ROOT / "scripts" / "palette_picker.py"

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *extra):
        import subprocess
        return subprocess.run(
            [sys.executable, str(self.script), "--no-ui", "--palette", "steel-sky",
             "--out", str(self.out), "--db", str(self.db), *extra],
            capture_output=True, text=True, timeout=30)

    def test_headless_writes_five_formats(self):
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in px.OUTPUT_FILES:
            self.assertTrue((self.out / name).is_file(), name)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["outputs"], list(px.OUTPUT_FILES))
        self.assertTrue(payload["gate"]["ok"])

    def test_allow_weak_contrast_records_override(self):
        # Use a brand colour dark enough to push some token below a threshold.
        result = self.run_cli("--allow-weak-contrast", "--brand", "#000000")
        self.assertEqual(result.returncode, 0, result.stderr)
        from picker_store import Store
        store = Store(self.db)
        try:
            runs = store.runs_for(1)
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0]["override"], 1)
        finally:
            store.close()


class GateHttpTest(unittest.TestCase):
    def _post(self, url, payload):
        import urllib.error
        import urllib.request
        req = urllib.request.Request(
            url, data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_select_success_emits_five_outputs(self):
        import threading
        from picker_store import Store
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "picker.db")
            state = {"palettes": pp.load_palettes(),
                     "args": {"use": "docs", "mode": "auto", "name": "t", "brand": None}}
            out = Path(tmp) / "out"
            server = pp.PickerServer(("127.0.0.1", 0), pp.Handler, state, store, out)
            server.timeout = 0.5
            url = f"http://127.0.0.1:{server.server_port}"
            payload = {"paletteId": "01", "mode": "pair", "name": "weak"}
            thread = threading.Thread(target=lambda: server.handle_request(), daemon=True)
            thread.start()
            try:
                status, data = self._post(url + "/api/select", payload)
                self.assertEqual(status, 200, data)
                self.assertEqual(data["outputs"], list(px.OUTPUT_FILES))
                self.assertTrue(data["gate"]["ok"])
            finally:
                thread.join(timeout=5)
                server.server_close()
                store.close()

    def test_select_409_without_override_and_200_with(self):
        """Force the gate to fail via monkeypatch; verify 409 guard + override."""
        import threading
        from picker_store import Store
        fail_gate = {"ok": False, "measurements": {}, "failures": [
            {"mode": "light", "metric": "fgOnBg", "actual": 2.0,
             "min": 7.0, "detail": "light fgOnBg 2.0:1 < 7.0:1"}]}
        orig = px.evaluate_gate
        px.evaluate_gate = lambda _sel: dict(fail_gate)
        try:
            for override, expect in ((False, 409), (True, 200)):
                with tempfile.TemporaryDirectory() as tmp:
                    store = Store(Path(tmp) / "picker.db")
                    state = {"palettes": pp.load_palettes(),
                             "args": {"use": "docs", "mode": "auto",
                                      "name": "t", "brand": None}}
                    out = Path(tmp) / "out"
                    server = pp.PickerServer(("127.0.0.1", 0), pp.Handler,
                                             state, store, out)
                    server.timeout = 0.5
                    url = f"http://127.0.0.1:{server.server_port}"
                    payload = {"paletteId": "01", "mode": "pair",
                               "name": "weak", "override": override}
                    thread = threading.Thread(
                        target=lambda: server.handle_request(), daemon=True)
                    thread.start()
                    try:
                        status, data = self._post(url + "/api/select", payload)
                        self.assertEqual(status, expect, data)
                        if expect == 409:
                            self.assertIn("gate", data)
                            self.assertFalse(data["gate"]["ok"])
                            self.assertFalse((out / "selection.json").exists())
                        else:
                            self.assertEqual(data["outputs"], list(px.OUTPUT_FILES))
                            runs = store.runs_for(data["schemeId"])
                            self.assertEqual(runs[0]["override"], 1)
                    finally:
                        thread.join(timeout=5)
                        server.server_close()
                        store.close()
        finally:
            px.evaluate_gate = orig

    def test_preview_reports_gate(self):
        import threading
        from picker_store import Store
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "picker.db")
            state = {"palettes": pp.load_palettes(),
                     "args": {"use": "docs", "mode": "auto", "name": "t", "brand": None}}
            server = pp.PickerServer(("127.0.0.1", 0), pp.Handler, state,
                                     store, Path(tmp) / "out")
            server.timeout = 0.5
            url = f"http://127.0.0.1:{server.server_port}"
            thread = threading.Thread(target=lambda: server.handle_request(), daemon=True)
            thread.start()
            try:
                status, data = self._post(url + "/api/preview", {"paletteId": "01"})
                self.assertEqual(status, 200, data)
                self.assertIn("gate", data)
                self.assertIn("ok", data["gate"])
                self.assertIn("failures", data["gate"])
            finally:
                thread.join(timeout=5)
                server.server_close()
                store.close()


if __name__ == "__main__":
    unittest.main()
