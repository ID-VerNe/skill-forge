"""CLI tests - headless mode + port fallback."""

import json
import socket
import subprocess
import sys
import tempfile
import threading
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

    def test_rejects_non_finite_tweaks(self):
        with self.assertRaises(pp.BadRequest):
            self.normalise(tweaks={"lightness": float("nan")})
        with self.assertRaises(pp.BadRequest):
            self.normalise(tweaks={"hue": float("inf")})

    def test_rejects_bool_tweaks(self):
        # bool subclasses int in Python; True must not be treated as +1.
        with self.assertRaises(pp.BadRequest):
            self.normalise(tweaks={"lightness": True})
        with self.assertRaises(pp.BadRequest):
            self.normalise(tweaks={"hue": False})

    def test_rejects_falsy_non_dict_tweaks(self):
        for bad in (0, [], "x"):
            with self.assertRaises(pp.BadRequest):
                self.normalise(tweaks=bad)

    def test_absent_tweaks_defaults_to_empty(self):
        self.assertEqual(self.normalise()["tweaks"], {})

    def test_rejects_role_keyed_and_chroma_tweaks(self):
        with self.assertRaises(pp.BadRequest):
            self.normalise(tweaks={"bg": 3})
        with self.assertRaises(pp.BadRequest):
            self.normalise(tweaks={"chroma": 3})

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
                with urllib.request.urlopen(url + "/api/health", timeout=10) as r:
                    self.assertEqual(r.status, 200)
                # Raw socket: send only the oversized Content-Length header.
                # urllib would stream the whole body and can be reset by the
                # server's early 413 response on Windows.
                with socket.create_connection(server.server_address, timeout=10) as raw:
                    raw.sendall(
                        f"POST /api/select HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                        f"Content-Length: {pp.MAX_BODY + 1}\r\nConnection: close\r\n\r\n"
                        .encode())
                    line = raw.makefile("rb").readline().decode(errors="replace")
                self.assertIn("413", line)

                req = urllib.request.Request(
                    url + "/api/select", data=b"{",
                    headers={"Content-Type": "application/json"})
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    with urllib.request.urlopen(req, timeout=10):
                        pass
                self.assertEqual(ctx.exception.code, 400)

                req = urllib.request.Request(
                    url + "/api/select", data=b'{"paletteId":"07","mode":"pair"}',
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as response:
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
        sockets, start = [], None
        for candidate in range(20000, 60000, 7):
            trial = []
            try:
                for port in (candidate, candidate + 1):
                    sock = socket.socket()
                    sock.bind(("127.0.0.1", port))
                    sock.listen(1)
                    trial.append(sock)
                sockets, start = trial, candidate
                break
            except OSError:
                for sock in trial:
                    sock.close()
        if start is None:
            self.skipTest("no free consecutive port pair")
        try:
            with self.assertRaises(SystemExit):
                pp.find_port(start, 2)
        finally:
            for sock in sockets:
                sock.close()



class SlotSourceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.palette = pp.load_palettes()[0]
        cls.args = {"mode": "auto", "name": "t", "brand": None}

    def test_slot_sources_are_accepted(self):
        got = pp.normalize_body(
            {"paletteId": "01", "locks": ["bg"], "slotSources": {"primary": "07"}},
            self.palette, self.args)
        self.assertEqual(got["slotSources"], {"primary": "07"})
        self.assertEqual(got["locks"], ["bg"])

    def test_slot_sources_reject_bad_role(self):
        with self.assertRaises(pp.BadRequest):
            pp.normalize_body({"slotSources": {"nope": "07"}}, self.palette, self.args)

    def test_locks_reject_unknown_role(self):
        with self.assertRaises(pp.BadRequest):
            pp.normalize_body({"locks": ["nope"]}, self.palette, self.args)

    def test_tweaks_reject_unknown_role(self):
        with self.assertRaises(pp.BadRequest):
            pp.normalize_body({"tweaks": {"nope": 3}}, self.palette, self.args)

    def test_selection_carries_slot_sources(self):
        sel = pp.make_selection(self.palette, "pair", "x", "dashboard",
                                slot_sources={"primary": "07"}, locks=["bg"])
        self.assertEqual(sel["slotSources"], {"primary": "07"})
        self.assertEqual(sel["locks"], ["bg"])


class StaticAssetTest(unittest.TestCase):
    def test_assets_exist_and_state_marker_present(self):
        for name in ("index.html", "app.js", "style.css"):
            self.assertTrue((ROOT / "web" / name).exists(), name)
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("/*__STATE__*/", html)
        self.assertIn("/app.js", html)
        self.assertIn("/style.css", html)


class TweakApiTest(unittest.TestCase):
    def test_preview_and_selection_share_recalculation(self):
        import threading
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            store = Store(Path(tmp) / "picker.db")
            state = {
                "palettes": pp.load_palettes(),
                "args": {"use": "docs", "mode": "auto", "name": "tweak",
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
                payload = {"paletteId": "07", "mode": "pair",
                           "tweaks": {"lightness": 8, "hue": 12},
                           "brandHex": "#0055FF"}
                req = urllib.request.Request(
                    url + "/api/preview", data=json.dumps(payload).encode(),
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    preview = json.loads(r.read())
                self.assertEqual(set(preview["roles"]), {"light", "dark"})
                self.assertEqual(len(preview["deltaE"]), 5)
                self.assertEqual(preview["deltaEMethod"], "oklab-euclidean")
                self.assertIsInstance(preview["gamutClamped"], bool)
                base = by_id = next(p for p in state["palettes"] if p["id"] == "07")
                self.assertNotEqual(preview["roles"]["light"]["primary"],
                                    base["tokens"]["light"]["roles"]["primary"])
                self.assertFalse(server.pending_shutdown, "preview must not end the session")

                payload["name"] = "tweak-test"
                req = urllib.request.Request(
                    url + "/api/select", data=json.dumps(payload).encode(),
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    self.assertEqual(r.status, 200)
                thread.join(timeout=5)
                self.assertFalse(thread.is_alive())
                selection = json.loads((out / "selection.json").read_text(encoding="utf-8"))
                self.assertEqual(selection["tweaks"], {"lightness": 8, "hue": 12})
                self.assertEqual(selection["brand"]["hex"], "#0055FF")
                self.assertEqual(selection["deltaE"], preview["deltaE"])
                self.assertEqual(selection["deltaEMethod"], "oklab-euclidean")
                self.assertEqual(selection["tokens"], preview["roles"])
            finally:
                server.server_close()
                store.close()

    def test_invalid_tweak_is_400(self):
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
                req = urllib.request.Request(
                    url + "/api/preview",
                    data=b'{"paletteId":"07","mode":"pair","tweaks":{"lightness":99}}',
                    headers={"Content-Type": "application/json"})
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req, timeout=10)
                self.assertEqual(ctx.exception.code, 400)
            finally:
                thread.join(timeout=5)
                server.server_close()
                store.close()


if __name__ == "__main__":
    unittest.main()
