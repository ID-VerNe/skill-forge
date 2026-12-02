"""Offline tests for scripts/license_ngram_check.py (issue #84)."""

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest

SKILL_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPT_PATH = os.path.join(SKILL_ROOT, "scripts", "license_ngram_check.py")

_spec = importlib.util.spec_from_file_location("license_ngram_check", SCRIPT_PATH)
ngram = importlib.util.module_from_spec(_spec)
sys.modules["license_ngram_check"] = ngram
_spec.loader.exec_module(ngram)


def _write(path: str, text: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def _run(args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ngram.main(args)
    return code, out.getvalue(), err.getvalue()


CAMERA_UPSTREAM = """\
def compute_metrics(samples):
    total = 0
    for sample in samples:
        total = total + sample.value
    mean = total / len(samples)
    return {"total": total, "mean": mean}
"""

CAMERA_RENAMED = """\
def sum_costs(rows):
    acc = 0
    for row in rows:
        acc = acc + row.cost
    return acc
"""


class LicenseNgramCheckTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _path(self, name: str) -> str:
        return os.path.join(self.tmp, name)

    def test_identical_files_are_hits(self):
        upstream = _write(self._path("upstream/camera.py"), CAMERA_UPSTREAM)
        new = _write(self._path("new/camera.py"), CAMERA_UPSTREAM)

        code, out, _err = _run(["--new", new, "--upstream", upstream, "--json"])

        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "hit")
        self.assertEqual(len(payload["matches"]), 1)
        match = payload["matches"][0]
        self.assertEqual(match["coverage"], 1.0)
        self.assertGreaterEqual(match["longest_run"], 8)
        self.assertEqual(match["new_start_line"], 1)

    def test_below_threshold_similarity_is_clean(self):
        upstream = _write(self._path("upstream/short.txt"),
                          "alpha beta gamma delta epsilon zeta eta theta")
        new = _write(self._path("new/short.txt"),
                     "alpha beta gamma delta epsilon zeta eta omega")

        code, out, _err = _run(["--new", new, "--upstream", upstream, "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["status"], "clean")

        code, out, _err = _run(["--new", new, "--upstream", upstream, "--n", "7", "--json"])
        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertEqual(payload["matches"][0]["longest_run"], 7)

    def test_renamed_code_does_not_false_positive(self):
        upstream = _write(self._path("upstream/metrics.py"), CAMERA_UPSTREAM)
        new = _write(self._path("new/metrics.py"), CAMERA_RENAMED)

        code, out, _err = _run(["--new", new, "--upstream", upstream, "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["status"], "clean")

    def test_unicode_comment_is_detected(self):
        comment = "// 这是上游项目里的一段中文注释，用于说明相机预览的 letterbox 缩放策略。"
        upstream = _write(self._path("upstream/camera.cpp"), comment + "\nvoid fit();\n")
        new = _write(self._path("new/camera.cpp"),
                     comment + "\nvoid fit_original(int width, int height);\n")

        code, out, _err = _run(["--new", new, "--upstream", upstream, "--json"])
        self.assertEqual(code, 1)
        match = json.loads(out)["matches"][0]
        self.assertIn("letterbox", match["sample"])

    def test_json_contract_and_clean_status(self):
        upstream = _write(self._path("upstream/mod.rs"), CAMERA_UPSTREAM)
        new = _write(self._path("new/mod.rs"), CAMERA_RENAMED)

        code, out, _err = _run(["--new", new, "--upstream", upstream, "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        for key in ("schema_version", "n", "status", "new", "upstream", "matches", "note"):
            self.assertIn(key, payload)
        self.assertEqual(payload["new"]["files"], 1)
        self.assertEqual(payload["upstream"]["files"], 1)

    def test_directory_scan_skips_binary_and_lockfiles(self):
        self._path("upstream")
        _write(self._path("upstream/src/a.cpp"), CAMERA_UPSTREAM)
        _write(self._path("upstream/package-lock.json"), CAMERA_UPSTREAM)
        with open(self._path("upstream/preview.png"), "wb") as handle:
            handle.write(b"\x89PNG\r\n\x1a\n\x00\x00\x00")
        _write(self._path("new/src/a.cpp"), CAMERA_UPSTREAM)
        with open(self._path("new/preview.png"), "wb") as handle:
            handle.write(b"\x89PNG\r\n\x1a\n\x00\x00\x00")

        code, out, _err = _run(["--new", self._path("new"),
                                "--upstream", self._path("upstream"), "--json"])

        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertEqual(payload["new"]["files"], 1)
        self.assertEqual(payload["upstream"]["files"], 1)
        self.assertGreaterEqual(payload["new"]["skipped"], 1)
        self.assertGreaterEqual(payload["upstream"]["skipped"], 1)

    def test_extension_filter_limits_scan(self):
        _write(self._path("upstream/a.py"), CAMERA_UPSTREAM)
        _write(self._path("upstream/a.cpp"), CAMERA_UPSTREAM)
        _write(self._path("new/a.py"), CAMERA_UPSTREAM)
        _write(self._path("new/a.cpp"), CAMERA_UPSTREAM)

        code, out, _err = _run(["--new", self._path("new"),
                                "--upstream", self._path("upstream"),
                                "--ext", ".py", "--json"])

        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertEqual(payload["new"]["files"], 1)
        self.assertEqual(len(payload["matches"]), 1)
        self.assertTrue(payload["matches"][0]["new_file"].endswith("a.py"))

    def test_missing_path_is_exit_2(self):
        new = _write(self._path("new/a.py"), CAMERA_UPSTREAM)

        code, out, err = _run(["--new", new, "--upstream", self._path("missing")])

        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("does not exist", err)

    def test_empty_scan_set_is_exit_2(self):
        os.makedirs(self._path("only_binary"), exist_ok=True)
        with open(self._path("only_binary/a.png"), "wb") as handle:
            handle.write(b"\x89PNG\r\n\x1a\n\x00\x00\x00")

        code, out, err = _run(["--new", self._path("only_binary"),
                               "--upstream", self._path("only_binary")])

        self.assertEqual(code, 2)
        self.assertIn("no scannable files", err)


if __name__ == "__main__":
    unittest.main()
