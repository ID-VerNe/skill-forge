"""Tests for OKLCH tweaks and brand re-ramping."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import colour_ops as co  # noqa: E402
import extract_palettes as ep  # noqa: E402

STOPS = ["#090A1E", "#2A1651", "#7B2BBE", "#DF5297", "#FFC2E1"]


class ColourOpsTest(unittest.TestCase):
    def test_tweak_bounds(self):
        with self.assertRaises(ValueError):
            co.apply_tweaks(STOPS, lightness=16)
        with self.assertRaises(ValueError):
            co.apply_tweaks(STOPS, hue=-61)

    def test_no_tweak_is_identity(self):
        out, clamped = co.apply_tweaks(STOPS)
        self.assertEqual(out, STOPS)
        self.assertFalse(clamped)

    def test_lightness_shift_raises_luminance(self):
        out, _ = co.apply_tweaks(STOPS, lightness=10)
        for before, after in zip(STOPS, out):
            self.assertGreater(ep.rel_luminance(ep.hex_to_rgb01(after)),
                               ep.rel_luminance(ep.hex_to_rgb01(before)))

    def test_hue_shift_is_deterministic(self):
        a, _ = co.apply_tweaks(STOPS, hue=30)
        b, _ = co.apply_tweaks(STOPS, hue=30)
        self.assertEqual(a, b)
        self.assertNotEqual(a, STOPS)

    def test_delta_e_zero_for_identical(self):
        self.assertLess(co.delta_e_ok("#7B2BBE", "#7B2BBE"), 1e-6)
        self.assertGreater(co.delta_e_ok("#000000", "#FFFFFF"), 0.99)

    def test_rebrand_keeps_ladder_lightness(self):
        out, deltas, clamped = co.rebrand(STOPS, "#0055FF")
        self.assertEqual(len(out), 5)
        self.assertEqual(len(deltas), 5)
        self.assertIsInstance(clamped, bool)
        for before, after in zip(STOPS, out):
            l0 = ep.oklab(ep.hex_to_rgb01(before))[0]
            l1 = ep.oklab(ep.hex_to_rgb01(after))[0]
            self.assertAlmostEqual(l0, l1, delta=0.02,
                                   msg=f"lightness ladder drifted: {before} -> {after}")
        for d in deltas:
            self.assertGreaterEqual(d, 0)

    def test_rebrand_uses_brand_hue(self):
        out, _, _ = co.rebrand(STOPS, "#00FF00")
        hues = [ep.oklch_hue(ep.hex_to_rgb01(c)) for c in out]
        green = ep.oklch_hue(ep.hex_to_rgb01("#00FF00"))
        for h in hues:
            self.assertLessEqual(ep.hue_distance(h, green), 12,
                                 f"hue drifted too far from brand green: {h:.1f}")

    def test_all_outputs_are_hex(self):
        for out in (co.apply_tweaks(STOPS, lightness=-15, hue=60)[0],
                    co.rebrand(STOPS, "#FF00AA")[0]):
            for value in out:
                self.assertRegex(value, r"^#[0-9A-F]{6}$")


if __name__ == "__main__":
    unittest.main()
