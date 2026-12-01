"""CLI tests - headless mode + port fallback."""

import json
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import palette_picker as pp  # noqa: E402
from picker_store import Store  # noqa: E402

SCRIPT = ROOT / "scripts" / "palette_picker.py"


class HeadlessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "tokens"
        self.db = Path(self.tmp.name) / "picker.db"

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *extra):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--no-ui", "--palette", "steel-sky",
             "--out", str(self.out), "--db", str(self.db), *extra],
            capture_output=True, text=True, timeout=30)

    def test_headless_writes_selection_and_db(self):
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        selection = json.loads((self.out / "selection.json").read_text(encoding="utf-8"))
        self.assertEqual(selection["palette"]["slug"], "steel-sky")
        self.assertEqual(selection["name"], "untitled")
        self.assertEqual(selection["use"], "dashboard")
        self.assertEqual(payload["schemeId"], 1)
        self.assertTrue(selection["tokens"])
        self.assertTrue(selection["contrast"])
        store = Store(self.db)
        try:
            self.assertEqual(len(store.list_schemes()), 1)
            self.assertEqual(len(store.runs_for(1)), 1)
        finally:
            store.close()

    def test_pair_mode_has_both_tokens(self):
        self.assertEqual(self.run_cli("--mode", "pair").returncode, 0)
        selection = json.loads((self.out / "selection.json").read_text(encoding="utf-8"))
        self.assertEqual(set(selection["tokens"]), {"light", "dark"})

    def test_single_mode_has_one_token_set(self):
        self.assertEqual(self.run_cli("--mode", "dark").returncode, 0)
        selection = json.loads((self.out / "selection.json").read_text(encoding="utf-8"))
        self.assertEqual(list(selection["tokens"]), ["dark"])

    def test_unknown_palette_fails(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--no-ui", "--palette", "nope",
             "--out", str(self.out), "--db", str(self.db)],
            capture_output=True, text=True, timeout=30)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("unknown palette", proc.stderr)

    def test_no_ui_requires_palette(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--no-ui", "--out", str(self.out),
             "--db", str(self.db)], capture_output=True, text=True, timeout=30)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--palette", proc.stderr)


class BodyValidationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.palette = pp.load_palettes()[0]
        cls.args = {"mode": "auto", "name": "from-cli", "brand": "#0055FF"}

    def normalise(self, **body):
        return pp.normalize_body(body, self.palette, self.args)

    def test_auto_mode_resolves_to_preferred_mode(self):
        self.assertEqual(self.normalise()["mode"], self.palette["preferredMode"])

    def test_valid_body(self):
        got = self.normalise(mode="pair", name="my scheme", locks=["bg"],
                             tweaks={"hue": 3.5}, brandHex="#ABCDEF", override=True)
        self.assertEqual(got["tweaks"], {"hue": 3.5})
        self.assertTrue(got["override"])

    def test_rejects_bad_mode(self):
        with self.assertRaises(pp.BadRequest):
            self.normalise(mode="solar")

    def test_rejects_bad_name(self):
        with self.assertRaises(pp.BadRequest):
            self.normalise(name=123)
        with self.assertRaises(pp.BadRequest):
            self.normalise(name="x" * 81)

    def test_rejects_bad_locks_and_tweaks(self):
        with self.assertRaises(pp.BadRequest):
            self.normalise(locks="bg")
        with self.assertRaises(pp.BadRequest):
            self.normalise(tweaks={"hue": "up"})

    def test_rejects_bad_brand(self):
        with self.assertRaises(pp.BadRequest):
            self.normalise(brandHex="red")
        with self.assertRaises(pp.BadRequest):
            self.normalise(brandHex=123)


class HttpContractTest(unittest.TestCase):
    def test_body_limits_and_selection_shutdown(self):
        import threading
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            store = Store(Path(tmp) / "picker.db")
            state = {
                "palettes": pp.load_palettes(),
                "args": {"use": "dashboard", "mode": "auto", "name": "t",
                         "brand": None, "out": str(out)},
            }
            server = pp.PickerServer(("127.0.0.1", 0), pp.Handler, state, store, out)
            url = f"http://127.0.0.1:{server.server_port}"
            def serve():
                while not server.pending_shutdown:
                    server.handle_request()

            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            try:
                with urllib.request.urlopen(url + "/api/health", timeout=3) as r:
                    self.assertEqual(r.status, 200)
                req = urllib.request.Request(
                    url + "/api/select", data=b"x" * (pp.MAX_BODY + 1),
                    headers={"Content-Length": str(pp.MAX_BODY + 1)})
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    with urllib.request.urlopen(req, timeout=3):
                        pass
                self.assertEqual(ctx.exception.code, 413)

                req = urllib.request.Request(
                    url + "/api/select", data=b"{",
                    headers={"Content-Type": "application/json"})
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    with urllib.request.urlopen(req, timeout=3):
                        pass
                self.assertEqual(ctx.exception.code, 400)

                req = urllib.request.Request(
                    url + "/api/select", data=b'{"paletteId":"07","mode":"pair"}',
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=3) as response:
                    self.assertEqual(response.status, 200)
                thread.join(timeout=5)
                self.assertFalse(thread.is_alive())
                self.assertTrue((out / "selection.json").exists())
                self.assertEqual(len(store.list_schemes()), 1)
            finally:
                server.server_close()
                store.close()


class PortTest(unittest.TestCase):
    def test_falls_back_to_next_free_port(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            start = sock.getsockname()[1]
            sock.listen(1)
            self.assertEqual(pp.find_port(start, 2), start + 1)

    def test_exhausted_range_fails(self):
        sockets = []
        try:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                start = probe.getsockname()[1]
            for port in range(start, start + 2):
                sock = socket.socket()
                sock.bind(("127.0.0.1", port))
                sock.listen(1)
                sockets.append(sock)
            with self.assertRaises(SystemExit):
                pp.find_port(start, 2)
        finally:
            for sock in sockets:
                sock.close()


if __name__ == "__main__":
    unittest.main()
