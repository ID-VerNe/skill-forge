"""Data-layer tests. Stdlib only: python -m unittest discover tests"""

import json
import sys
import tempfile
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
    def test_band_card_has_five_bands(self):
        # yahyavision cards are the 5-band layout; the other sources use their
        # own samplers (see SamplerDispatchTest).
        img = Image.open(ROOT / "references" /
                         "yahyavision-2127408073782284443-01.jpg").convert("RGB")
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

    def test_fifty_palettes(self):
        self.assertEqual(len(self.palettes), 50)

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
                prim = ep.hex_to_rgb01(r["primary"])
                acc = ep.hex_to_rgb01(r["accent"])
                # A grey has no meaningful hue (its OKLCH hue is sampling
                # noise), so only chromatic primaries are held to the hue split;
                # everything must still be perceptually distinct.
                if ep.oklch_chroma(prim) >= ep.ACHROMATIC_ACCENT_CHROMA:
                    d = ep.hue_distance(ep.oklch_hue(acc), ep.oklch_hue(prim))
                    self.assertGreaterEqual(d, 20, f"{p['id']} {mode} accent hue too close")
                a, b = ep.oklab(acc), ep.oklab(prim)
                delta = sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5
                self.assertGreaterEqual(delta, 0.035,
                                        f"{p['id']} {mode} accent reads as the primary")

    def test_neutral_cards_still_get_a_chromatic_accent(self):
        for p in self.palettes:
            for mode in ("light", "dark"):
                accent = p["tokens"][mode]["roles"]["accent"]
                self.assertGreaterEqual(
                    ep.oklch_chroma(ep.hex_to_rgb01(accent)), 0.04,
                    f"{p['id']} {mode} accent has no chroma to speak of")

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


class SamplerDispatchTest(unittest.TestCase):
    """Each source layout must be sampled by its own sampler, loudly."""

    def setUp(self):
        self.ref = ROOT / "references"

    def test_every_source_prefix_has_a_layout(self):
        for card in sorted(self.ref.glob("*.jpg")):
            with self.subTest(card=card.name):
                self.assertTrue(any(card.name.startswith(p)
                                    for p in ep.SAMPLE_LAYOUTS))

    def test_unknown_source_is_fatal(self):
        fake = self.ref / "not-a-known-source-01.jpg"
        with self.assertRaises(SystemExit):
            ep.stops_for(fake)

    def test_all_samplers_yield_five_distinct_stops(self):
        seen = set()
        for card in sorted(self.ref.glob("*.jpg")):
            with self.subTest(card=card.name):
                stops = ep.stops_for(card)
                self.assertEqual(len(stops), 5)
                self.assertEqual(len(set(stops)), 5, f"duplicate stop in {stops}")
                seen.add(card.name.split("-")[0])
        self.assertEqual(seen, set(ep.SAMPLE_LAYOUTS),
                         "a layout is declared but no card uses it")

    def test_gradient_layout_is_monotonic(self):
        stops = ep.stops_for(
            self.ref / "aecyydesign-2127416232051613829-01.jpg")
        lums = [ep.rel_luminance(ep.hex_to_rgb01(s)) for s in stops]
        self.assertEqual(lums, sorted(lums, reverse=True), stops)

    def test_scale_table_layout_matches_printed_hexes(self):
        # heyyashd cards print their 10 steps; we sample 5 of them.
        stops = ep.stops_for(
            self.ref / "heyyashd-2127352084496589015-01.jpg")
        printed = ["#E2F5FF", "#8AD6FF", "#50AEE1", "#266689", "#0B374E"]
        self._assert_close(stops, printed)

    def test_scale_table_survives_jpeg_fragments_in_the_rows(self):
        """Card 05's rows arrive as 12 runs instead of 10. Sampling the raw runs
        picked 50/300/600/700/900 - three of five stops off by a whole row."""
        card = self.ref / "heyyashd-2127352084496589015-05.jpg"
        img = Image.open(card).convert("RGB")
        raw = ep._runs(img, "y", 0.74, 0.995, 0.5, tol=10, min_run=6)
        self.assertGreater(len(raw), 10, "this card is meant to be fragmented")
        self.assertEqual(len(ep._compact(img, "y", raw, 0.5)), 10)

        printed = ["#E6FBF8", "#97F0E3", "#49E5CE", "#189582", "#0F4A41"]
        self._assert_close(ep.stops_for(card), printed)

    def test_swatch_strip_picks_every_other_block(self):
        """Nine blocks, five stops: 1/3/5/7/9. Run-detection split one block in
        two and shifted the picks, so the middle stop landed on block 4."""
        stops = ep.stops_for(
            self.ref / "seanaiux-2127383643807240392-01.jpg")
        blocks = ["#EEF7FF", "#DEE4F0", "#C3D0E3", "#A6B3C6", "#8893A5",
                  "#6A7587", "#4E5A6A", "#353E4D", "#20242D"]
        self._assert_close(stops, blocks[::2])
        # the darkest block sits only 34/255 from the panel colour; it must
        # survive the mask rather than be mistaken for a gap
        self._assert_close(stops[-1:], blocks[-1:])

    def test_strip_block_count_mismatch_is_fatal(self):
        card = self.ref / "seanaiux-2127383643807240392-01.jpg"
        img = Image.open(card).convert("RGB")
        with self.assertRaises(SystemExit) as ctx:
            ep.strip_stops(img, 0.930, 0.05, 0.96, (11, 11, 11),
                           blocks=12, name=card.name)
        self.assertIn("found 9 blocks", str(ctx.exception))
        self.assertIn(card.name, str(ctx.exception))

    def test_rows_block_count_mismatch_is_fatal(self):
        card = self.ref / "heyyashd-2127352084496589015-01.jpg"
        img = Image.open(card).convert("RGB")
        with self.assertRaises(SystemExit) as ctx:
            ep.rows_stops(img, 0.74, 0.995, blocks=8, name=card.name)
        self.assertIn("found 10 blocks", str(ctx.exception))

    def _assert_close(self, got, want):
        self.assertEqual(len(got), len(want), got)
        for g, w in zip(got, want):
            for gc, wc in zip(ep.hex_to_rgb01(g), ep.hex_to_rgb01(w)):
                self.assertLessEqual(abs(gc - wc) * 255, 3, f"{g} vs {w}")


class MetaValidationTest(unittest.TestCase):
    def test_old_schema_version_is_fatal(self):
        """Version 1 aligned cards by array order; loading it here would quietly
        mismatch every id, so the loader must refuse."""
        with tempfile.TemporaryDirectory() as tmp:
            ref = Path(tmp)
            doc = json.loads((ep.REF / "palette-meta.json").read_text(encoding="utf-8"))
            doc["schemaVersion"] = 1
            (ref / "palette-meta.json").write_text(json.dumps(doc), encoding="utf-8")
            original = ep.REF
            try:
                ep.REF = ref
                with self.assertRaises(SystemExit) as ctx:
                    ep.load_meta()
                self.assertIn("schemaVersion 1", str(ctx.exception))
            finally:
                ep.REF = original

    def test_missing_meta_is_fatal(self):
        original = ep.load_meta
        try:
            ep.load_meta = lambda: {"01": {"tags": {}}}
            with self.assertRaises(SystemExit):
                ep.build()
        finally:
            ep.load_meta = original

    def test_meta_must_claim_every_card(self):
        meta = ep.load_meta()
        original = ep.load_meta
        try:
            trimmed = {k: v for k, v in meta.items() if k != "50"}
            ep.load_meta = lambda: trimmed
            with self.assertRaises(SystemExit) as ctx:
                ep.build()
            self.assertIn("no palette-meta entry", str(ctx.exception))
        finally:
            ep.load_meta = original

    def test_dangling_source_is_fatal(self):
        meta = {k: dict(v) for k, v in ep.load_meta().items()}
        meta["01"]["source"] = "does-not-exist-01.jpg"
        original = ep.load_meta
        try:
            ep.load_meta = lambda: meta
            with self.assertRaises(SystemExit) as ctx:
                ep.build()
            self.assertIn("missing cards", str(ctx.exception))
        finally:
            ep.load_meta = original

    def test_duplicate_source_is_fatal(self):
        meta = {k: dict(v) for k, v in ep.load_meta().items()}
        meta["02"]["source"] = meta["01"]["source"]
        original = ep.load_meta
        try:
            ep.load_meta = lambda: meta
            with self.assertRaises(SystemExit) as ctx:
                ep.build()
            self.assertIn("claimed by", str(ctx.exception))
        finally:
            ep.load_meta = original


class StopStepTest(unittest.TestCase):
    def test_steps_span_the_whole_ramp(self):
        for p in ep.build():
            self.assertEqual([s["step"] for s in p["stops"]],
                             [0, 25, 50, 75, 100], p["id"])


if __name__ == "__main__":
    unittest.main()
