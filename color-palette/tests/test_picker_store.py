"""Store tests - temp DB, no side effects."""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from picker_store import Store  # noqa: E402


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "nested" / "picker.db"
        self.store = Store(self.db)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _save(self, name, palette_id="07"):
        return self.store.save(
            name=name, palette_id=palette_id, mode="pair",
            tweaks={"hue": 3}, brand_hex="#0055FF",
            payload={"tokens": {"light": {}}}, out_dir="/tmp/tok",
            contrast={"light": {"fgOnBg": 16.2}}, override=False)

    def test_db_file_created_with_parents(self):
        self.assertTrue(self.db.exists())

    def test_save_is_atomic_and_returns_id(self):
        first = self._save("first")
        second = self._save("second", "01")
        self.assertEqual([first, second], [1, 2])
        self.assertEqual(len(self.store.runs_for(first)), 1)
        self.assertEqual(len(self.store.runs_for(second)), 1)

    def test_history_is_newest_first(self):
        self._save("older")
        self._save("newer")
        names = [row["name"] for row in self.store.list_schemes()]
        self.assertEqual(names, ["newer", "older"])

    def test_history_limit(self):
        for i in range(5):
            self._save(f"s{i}")
        self.assertEqual(len(self.store.list_schemes(limit=3)), 3)

    def test_get_scheme_roundtrip(self):
        sid = self._save("roundtrip")
        got = self.store.get_scheme(sid)
        self.assertEqual(got["tweaks"], {"hue": 3})
        self.assertEqual(got["payload"], {"tokens": {"light": {}}})
        self.assertEqual(got["brand_hex"], "#0055FF")
        self.assertIsNone(self.store.get_scheme(9999))

    def test_run_records_override_flag(self):
        sid = self._save("override")
        run = self.store.runs_for(sid)[0]
        self.assertEqual(run["override"], 0)
        self.assertEqual(run["out_dir"], "/tmp/tok")


if __name__ == "__main__":
    unittest.main()
