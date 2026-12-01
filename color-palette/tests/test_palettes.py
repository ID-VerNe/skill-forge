"""Data-layer tests. Stdlib only: python -m unittest discover tests"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import extract_palettes as ep  # noqa: E402

from PIL import Image  # noqa: E402


class ColourMathTest(unittest.TestCase):
    def test_contrast_extremes(self):
        self.assertAlmostEqual(ep.contrast((0, 0, 0), (1, 1, 1)), 21.0, places=2)
        self.assertAlmostEqual(ep.contrast((1, 1, 1), (1, 1, 1)), 1.0, places=2)

    def test_contrast_is_symmetric(self):
        a, b = ep.hex_to_rgb01("#123456"), ep.hex_to_rgb01("#ABCDEF")
        self.assertAlmostEqual(ep.contrast(a, b), ep.contrast(b, a), places=6)

    def test_hex_roundtrip(self):
        for h in ("#000000", "#FFFFFF", "#7B2BBE", "#FFC2E1"):
            self.assertEqual(ep.rgb01_to_hex(ep.hex_to_rgb01(h)), h)

    def test_mix_endpoints(self):
        self.assertEqual(ep.mix("#000000", "#FFFFFF", 0.0), "#000000")
        self.assertEqual(ep.mix("#000000", "#FFFFFF", 1.0), "#FFFFFF")

    def test_hue_distance_wraps(self):
        self.assertAlmostEqual(ep.hue_distance(350, 10), 20.0, places=6)

    def test_chroma_grey_is_zero(self):
        self.assertLess(ep.oklch_chroma(ep.hex_to_rgb01("#808080")), 0.02)


class BandExtractionTest(unittest.TestCase):
    def test_first_card_has_five_bands(self):
        img = Image.open(ROOT / "references" / sorted(
            p.name for p in (ROOT / "references").glob("*.jpg"))[0]).convert("RGB")
        stops = ep.band_colors(img)
        self.assertEqual(len(stops), 5)
        # measured offline; JPEG sampling tolerance is +/-1 per channel
        expected = ["#090A1E", "#2A1651", "#7B2BBE", "#DF5297", "#FFC2E1"]
        for got, want in zip(stops, expected):
            gr, wr = ep.hex_to_rgb01(got), ep.hex_to_rgb01(want)
            for g, w in zip(gr, wr):
                self.assertLessEqual(abs(g - w) * 255, 2, f"{got} vs {want}")


class DerivationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.palettes = ep.build()

    def test_twenty_palettes(self):
        self.assertEqual(len(self.palettes), 20)

    def test_every_palette_has_meta(self):
        for p in self.palettes:
            self.assertTrue(p["tags"]["hueFamily"])
            self.assertTrue(p["tags"]["mood"])
            self.assertTrue(p["tags"]["scenes"])
            self.assertIn(p["preferredMode"], ("light", "dark"))

    def test_both_modes_present(self):
        for p in self.palettes:
            self.assertEqual(set(p["tokens"]), {"light", "dark"})

    def test_roles_complete(self):
        for p in self.palettes:
            for mode in ("light", "dark"):
                payload = p["tokens"][mode]
                self.assertEqual(list(payload["roles"]), ep.ROLE_ORDER)
                self.assertEqual(list(payload["sources"]), ep.ROLE_ORDER)

    def test_light_canvas_is_light_and_dark_canvas_is_dark(self):
        for p in self.palettes:
            light = ep.rel_luminance(ep.hex_to_rgb01(p["tokens"]["light"]["roles"]["bg"]))
            dark = ep.rel_luminance(ep.hex_to_rgb01(p["tokens"]["dark"]["roles"]["bg"]))
            self.assertGreater(light, 0.6, f"{p['id']} light bg too dark")
            self.assertLess(dark, 0.06, f"{p['id']} dark bg too light")

    def test_synthetic_list_matches_sources(self):
        for p in self.palettes:
            for mode in ("light", "dark"):
                payload = p["tokens"][mode]
                expected = [r for r in ep.ROLE_ORDER if payload["sources"][r] == "generated"]
                self.assertEqual(payload["synthetic"], expected)

    def test_gradient_is_flagged_reconstructed(self):
        for p in self.palettes:
            g = p["gradient"]
            self.assertTrue(g["reconstructed"])
            self.assertEqual(g["from"], p["stops"][0]["hex"])
            self.assertEqual(g["to"], p["stops"][-1]["hex"])

    def test_elevation_steps_are_distinct_and_directional(self):
        for p in self.palettes:
            for mode in ("light", "dark"):
                r = p["tokens"][mode]["roles"]
                lum = lambda h: ep.rel_luminance(ep.hex_to_rgb01(h))  # noqa: E731
                sign = 1 if mode == "dark" else -1
                bg, s1, s2 = lum(r["bg"]), lum(r["surface"]), lum(r["surface-2"])
                self.assertNotEqual(r["surface"], r["surface-2"], f"{p['id']} {mode}")
                self.assertGreater((s1 - bg) * sign, 0.003,
                                   f"{p['id']} {mode} surface stays on the canvas")
                self.assertGreater((s2 - s1) * sign, 0.003,
                                   f"{p['id']} {mode} surface-2 does not step further")

    def test_muted_ink_sits_below_body_ink(self):
        for p in self.palettes:
            for mode in ("light", "dark"):
                r = p["tokens"][mode]["roles"]
                fg = ep.contrast(ep.hex_to_rgb01(r["fg"]), ep.hex_to_rgb01(r["bg"]))
                muted = ep.contrast(ep.hex_to_rgb01(r["fg-muted"]), ep.hex_to_rgb01(r["bg"]))
                self.assertGreaterEqual(muted, ep.MIN_MUTED_CONTRAST, f"{p['id']} {mode}")
                self.assertLess(muted, fg, f"{p['id']} {mode} muted is as strong as body")

    def test_accent_is_not_a_second_primary(self):
        for p in self.palettes:
            for mode in ("light", "dark"):
                r = p["tokens"][mode]["roles"]
                self.assertNotEqual(r["accent"], r["primary"], f"{p['id']} {mode}")
                d = ep.hue_distance(ep.oklch_hue(ep.hex_to_rgb01(r["accent"])),
                                    ep.oklch_hue(ep.hex_to_rgb01(r["primary"])))
                self.assertGreaterEqual(d, 20, f"{p['id']} {mode} accent hue too close")

    def test_artifacts_match_fresh_render(self):
        self.assertEqual(ep.drift(self.palettes), [],
                         "committed artifacts are stale - re-run the script")

    def test_contrast_gate_passes(self):
        self.assertEqual(ep.check(self.palettes), 0)

    def test_gate_fails_when_threshold_impossible(self):
        original = ep.THRESHOLDS["fgOnBg"]
        try:
            ep.THRESHOLDS["fgOnBg"] = 99.0
            self.assertEqual(ep.check(self.palettes), 1)
        finally:
            ep.THRESHOLDS["fgOnBg"] = original


class MetaValidationTest(unittest.TestCase):
    def test_missing_meta_is_fatal(self):
        original = ep.load_meta
        try:
            ep.load_meta = lambda: {"01": {"tags": {}}}
            with self.assertRaises(SystemExit):
                ep.build()
        finally:
            ep.load_meta = original


if __name__ == "__main__":
    unittest.main()
