"""Slot swapping must reach tokens, contrast, gate and exports.

Before this suite the browser preview honoured ``slotSources`` but the server
ignored it: selection.json kept the original palette and the gate never saw the
swapped roles, so what you saw was not what you exported.
"""

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import palette_export as px  # noqa: E402
import palette_picker as pp  # noqa: E402
from picker_store import Store  # noqa: E402

PALETTES = pp.load_palettes()
LOOKUP = {p["id"]: p for p in PALETTES}
BASE = LOOKUP["01"]


class ApplySlotSourcesTest(unittest.TestCase):
    def test_only_named_role_is_replaced(self):
        base = {"light": dict(LOOKUP["01"]["tokens"]["light"]["roles"]),
                "dark": dict(LOOKUP["01"]["tokens"]["dark"]["roles"])}
        out = pp.apply_slot_sources(base, {"fg": "17"}, LOOKUP)
        for mode in ("light", "dark"):
            self.assertEqual(out[mode]["fg"],
                             LOOKUP["17"]["tokens"][mode]["roles"]["fg"])
            self.assertEqual(out[mode]["bg"], base[mode]["bg"])
            self.assertEqual(out[mode]["primary"], base[mode]["primary"])

    def test_multiple_roles_from_different_sources(self):
        out = pp.apply_slot_sources(
            {"light": dict(LOOKUP["01"]["tokens"]["light"]["roles"])},
            {"fg": "17", "primary": "12"}, LOOKUP)
        self.assertEqual(out["light"]["fg"],
                         LOOKUP["17"]["tokens"]["light"]["roles"]["fg"])
        self.assertEqual(out["light"]["primary"],
                         LOOKUP["12"]["tokens"]["light"]["roles"]["primary"])

    def test_unknown_source_or_role_is_ignored(self):
        base = {"light": dict(LOOKUP["01"]["tokens"]["light"]["roles"])}
        out = pp.apply_slot_sources(base, {"fg": "nope", "nope": "17"}, LOOKUP)
        self.assertEqual(out["light"]["fg"], base["light"]["fg"])

    def test_empty_mapping_is_a_noop(self):
        base = {"light": dict(LOOKUP["01"]["tokens"]["light"]["roles"])}
        self.assertEqual(pp.apply_slot_sources(base, {}, LOOKUP), base)

    def test_input_is_not_mutated(self):
        base = {"light": dict(LOOKUP["01"]["tokens"]["light"]["roles"])}
        before = base["light"]["fg"]
        pp.apply_slot_sources(base, {"fg": "17"}, LOOKUP)
        self.assertEqual(base["light"]["fg"], before)


class MakeSelectionSlotTest(unittest.TestCase):
    def test_tokens_and_contrast_reflect_slots(self):
        sel = pp.make_selection(BASE, "pair", "slot", "docs",
                                slot_sources={"fg": "17"}, palettes=PALETTES)
        self.assertEqual(sel["slotSources"], {"fg": "17"})
        self.assertEqual(sel["tokens"]["light"]["fg"],
                         LOOKUP["17"]["tokens"]["light"]["roles"]["fg"])
        # contrast must be measured on the swapped tokens, not the original ramp
        self.assertEqual(
            sel["contrast"]["light"]["fgOnBg"],
            round(px.ep.contrast(
                px.ep.hex_to_rgb01(sel["tokens"]["light"]["fg"]),
                px.ep.hex_to_rgb01(sel["tokens"]["light"]["bg"])), 2))

    def test_without_palettes_overlay_is_skipped(self):
        sel = pp.make_selection(BASE, "pair", "slot", "docs",
                                slot_sources={"fg": "17"})
        self.assertEqual(sel["tokens"]["light"]["fg"],
                         BASE["tokens"]["light"]["roles"]["fg"])

    def test_gate_sees_swapped_role(self):
        # fg from 17 on 01's light canvas measures 6.83:1, under the 7.0 gate.
        sel = pp.make_selection(BASE, "pair", "slot", "docs",
                                slot_sources={"fg": "17"}, palettes=PALETTES)
        gate = px.evaluate_gate(sel)
        self.assertFalse(gate["ok"])
        failing = [f for f in gate["failures"]
                   if f["mode"] == "light" and f["metric"] == "fgOnBg"]
        self.assertEqual(len(failing), 1)
        self.assertLess(failing[0]["actual"], 7.0)

    def test_clean_swap_still_passes_gate(self):
        # Swapping in an equally dark ink keeps the gate green.
        sel = pp.make_selection(BASE, "pair", "slot", "docs",
                                slot_sources={"fg": "20"}, palettes=PALETTES)
        self.assertTrue(px.evaluate_gate(sel)["ok"],
                        px.evaluate_gate(sel)["failures"])


class SlotHttpTest(unittest.TestCase):
    def _server(self, tmp):
        store = Store(Path(tmp) / "picker.db")
        state = {"palettes": PALETTES,
                 "args": {"use": "docs", "mode": "auto", "name": "t", "brand": None}}
        out = Path(tmp) / "out"
        server = pp.PickerServer(("127.0.0.1", 0), pp.Handler, state, store, out)
        server.timeout = 0.5
        return server, store, out

    def _post(self, url, payload):
        req = urllib.request.Request(
            url, data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_preview_honours_slot_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            server, store, _ = self._server(tmp)
            url = f"http://127.0.0.1:{server.server_port}"
            thread = threading.Thread(target=lambda: server.handle_request(), daemon=True)
            thread.start()
            try:
                status, data = self._post(url + "/api/preview", {
                    "paletteId": "01", "mode": "pair", "slotSources": {"fg": "17"}})
                self.assertEqual(status, 200, data)
                self.assertEqual(data["roles"]["light"]["fg"],
                                 LOOKUP["17"]["tokens"]["light"]["roles"]["fg"])
                # gate must evaluate the swapped ink -> fails
                self.assertFalse(data["gate"]["ok"])
            finally:
                thread.join(timeout=5)
                server.server_close()
                store.close()

    def test_select_writes_swapped_tokens_and_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            server, store, out = self._server(tmp)
            url = f"http://127.0.0.1:{server.server_port}"
            thread = threading.Thread(target=lambda: server.handle_request(), daemon=True)
            thread.start()
            try:
                status, data = self._post(url + "/api/select", {
                    "paletteId": "01", "mode": "pair", "name": "slot",
                    "slotSources": {"fg": "20"}, "override": False})
                self.assertEqual(status, 200, data)
                self.assertTrue(data["gate"]["ok"], data["gate"]["failures"])
                sel = json.loads((out / "selection.json").read_text(encoding="utf-8"))
                self.assertEqual(sel["tokens"]["light"]["fg"],
                                 LOOKUP["20"]["tokens"]["light"]["roles"]["fg"])
                css = (out / "tokens.css").read_text(encoding="utf-8")
                self.assertIn(f"--fg: {sel['tokens']['light']['fg']};", css)
            finally:
                thread.join(timeout=5)
                server.server_close()
                store.close()

    def test_preview_rejects_unknown_slot_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            server, store, _ = self._server(tmp)
            url = f"http://127.0.0.1:{server.server_port}"
            thread = threading.Thread(target=lambda: server.handle_request(), daemon=True)
            thread.start()
            try:
                status, data = self._post(url + "/api/preview", {
                    "paletteId": "01", "slotSources": {"fg": "99"}})
                self.assertEqual(status, 400, data)
            finally:
                thread.join(timeout=5)
                server.server_close()
                store.close()

    def test_select_409_when_swap_breaks_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            server, store, out = self._server(tmp)
            url = f"http://127.0.0.1:{server.server_port}"
            thread = threading.Thread(target=lambda: server.handle_request(), daemon=True)
            thread.start()
            try:
                status, data = self._post(url + "/api/select", {
                    "paletteId": "01", "mode": "pair", "name": "bad-slot",
                    "slotSources": {"fg": "17"}, "override": False})
                self.assertEqual(status, 409, data)
                self.assertFalse(data["gate"]["ok"])
                self.assertFalse((out / "selection.json").exists())
            finally:
                thread.join(timeout=5)
                server.server_close()
                store.close()


if __name__ == "__main__":
    unittest.main()
