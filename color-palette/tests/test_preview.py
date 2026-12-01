"""S4 preview tests: static contract + node smoke render."""

import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
NODE = shutil.which("node")


class PreviewTest(unittest.TestCase):
    def test_four_templates_and_switch_hook(self):
        js = (ROOT / "web" / "preview.js").read_text(encoding="utf-8")
        for name in ("landing", "dashboard", "docs", "mobile"):
            self.assertIn(f"'{name}'", js)
        self.assertIn("pv-stress", js)
        self.assertIn("pv-metrics", js)
        self.assertIn("onSwitch", js)
        self.assertIn("window.Preview", js)
        for css_class in ("pv-landing", "pv-dash", "pv-docs", "pv-phone"):
            self.assertIn(css_class, js)

    def test_index_wires_all_scripts(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        for name in ("preview.js", "app.js", "style.css", "preview-root"):
            self.assertIn(name, html)

    def test_gate_banner_and_override_wired(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="gate-banner"', html)
        self.assertIn('id="gate-override"', html)
        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function currentGate()", app)
        self.assertIn("function renderGateBanner()", app)
        self.assertIn("gate-banner", app)
        confirm = app.split("$('confirm').addEventListener", 1)[1].split("const locks", 1)[0]
        self.assertIn("gate && !gate.ok && !override", confirm)
        self.assertIn("override: override", app)

    def test_app_delegates_preview_rendering(self):
        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("window.Preview.render", app)
        self.assertIn("window.Preview.bind", app)

    def test_narrow_screen_fallback(self):
        css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
        self.assertIn("@media (max-width:1100px)", css)

    def test_preview_response_is_token_checked(self):
        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("stale response", app)
        self.assertIn("previewMeta", app)

    def test_brand_clear_rerenders_color_input(self):
        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        clear = app.split("closest('#brand-clear')", 1)[1].split("});", 1)[0]
        self.assertIn("delete state.brands", clear)
        self.assertIn("delete state.previewMeta", clear)
        self.assertIn("delete state.previewRoles", clear)
        self.assertIn("renderAll()", clear)

    def test_preview_response_syncs_role_table(self):
        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function refreshRoleTable()", app)
        self.assertIn("refreshRoleTable(); renderPreview();", app)
        self.assertIn('id="role-rows"', app)
        # response path must NOT rebuild the whole panel (would kill slider DOM)
        resp = app.split("standard: state.standard, data", 1)[1]
        self.assertNotIn("renderCandidates()", resp.split("const note", 1)[0])

    def test_409_gate_writeback_is_identity_safe(self):
        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        confirm = app.split("$('confirm').addEventListener", 1)[1]
        # capture identity before await, and never assume the cached meta had data
        self.assertIn("const pid = state.active;", confirm)
        self.assertIn("const md = state.mode;", confirm)
        self.assertIn("const std = state.standard;", confirm)
        # reuse cached payload only when it belongs to the same mode + standard
        self.assertIn("(prev && prev.mode === md && prev.standard === std", confirm)
        self.assertIn("if (pid === state.active) renderGateBanner();", confirm)
        # tweakNote must tolerate a gate-only payload (no deltaE)
        self.assertIn("(d.deltaE || []).length", app)

    def test_tweak_note_checks_state_mode(self):
        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        note = app.split("function tweakNote()", 1)[1].split("}", 1)[0]
        self.assertIn("meta.mode !== state.mode", note)

    def test_preview_js_http_route(self):
        source = (ROOT / "scripts" / "palette_picker.py").read_text(encoding="utf-8")
        self.assertIn('"/preview.js"', source)

    @unittest.skipUnless(NODE, "node not installed")
    def test_node_smoke_render(self):
        proc = subprocess.run([NODE, str(ROOT / "tests" / "preview_smoke.js")],
                              capture_output=True, text=True, timeout=20, cwd=ROOT / "tests")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("preview smoke OK", proc.stdout)

    def test_palette_cards_are_keyboard_accessible_buttons(self):
        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        render_cards = app.split("function renderCards()", 1)[1].split("function roleRowsHtml", 1)[0]
        self.assertIn('<button type="button" class="pal-card', render_cards)
        self.assertNotIn('<div', render_cards)
        self.assertIn('aria-pressed="${selected ? \'true\' : \'false\'}"', render_cards)
        self.assertIn('aria-label=', render_cards)
        self.assertIn("next.focus({ preventScroll: true })", render_cards)
        css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
        self.assertIn(".pal-card:focus-visible", css)
        self.assertIn("margin:0", css.split(".pal-card{", 1)[1].split("}", 1)[0])

    def test_gate_failures_use_human_readable_chinese_copy(self):
        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        for metric in ("fgOnBg", "mutedOnBg", "onPrimary", "onAccent", "primaryOnBg"):
            self.assertIn(f"{metric}:", app)
        self.assertIn("function formatGateFailure(f)", app)
        self.assertIn("gate-tech", app)
        self.assertIn("gate-focus-roles", app)
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="gate-focus-roles"', html)

    def test_terminology_localized_to_chinese(self):
        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        for hue in ("aurora", "blue", "coral", "earth", "green", "lime",
                    "multi", "neutral", "orange", "pink", "red", "teal",
                    "violet", "yellow"):
            self.assertIn(f"{hue}:", app)
        for tone in ("dark", "light", "mid"):
            self.assertIn(f"{tone}:", app)
        self.assertIn("MODE_LABELS", app)
        self.assertIn("USE_LABELS", app)
        self.assertIn("借用其他配色角色", app)
        self.assertIn("微调亮度与色相（保持饱和度）", app)
        self.assertIn("品牌主色", app)
        self.assertIn("< 2 肉眼几乎无差", app)
        pv = (ROOT / "web" / "preview.js").read_text(encoding="utf-8")
        self.assertIn("可读性检查", pv)
        self.assertNotIn("Stress test", pv)

    def test_p1_guidance_live_regions_and_focus_visible(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="status" aria-live="polite"', html)
        self.assertIn('id="gate-banner" class="gate-banner" role="alert"', html)
        for step in ("① 筛选", "② 比较", "③ 预览与导出"):
            self.assertIn(step, html)
        self.assertIn('id="confirm" class="primary" disabled>先选配色', html)
        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function updateConfirmButton()", app)
        self.assertIn("updateConfirmButton();", app)
        css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
        self.assertIn("\n:focus-visible{", css)
        self.assertIn("button.primary:disabled", css)

    def test_p2_polish_memory_touch_banner_active_and_reset(self):
        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("lastSwapRole", app)
        self.assertIn("if (!state.active) {\n        state.active = id;", app)
        self.assertIn("reset-all", app)
        self.assertIn("historySel.value = ''", app)
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="reset-all"', html)
        preview_section = html.split('id="preview-pane"', 1)[1]
        self.assertIn('id="gate-banner"', preview_section)
        css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
        self.assertIn("min-height:32px", css)
        self.assertIn("min-height:44px", css)
        self.assertIn("min-width:min(260px, 100%)", css)
        self.assertIn(".pal-tags{display:block;font-size:var(--text-md)", css)

    def test_motion_base_and_reduced_motion(self):
        css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
        self.assertIn("transition:border-color 120ms ease", css)
        self.assertIn(".swap button", css)
        self.assertIn(".pv-btn", css)
        self.assertIn("button:not(:disabled):not(.pv-disabled):active", css)
        self.assertIn("@keyframes pvFadeIn", css)
        self.assertIn("transform:scale(.985)", css)
        self.assertIn("@media (prefers-reduced-motion:reduce)", css)

    def test_gate_action_meets_desktop_touch_target(self):
        css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
        rule = css.split(".gate-action{border:1px solid #C9A93B", 1)[1].split("}", 1)[0]
        self.assertIn("min-height:32px", rule)
        self.assertIn("display:inline-flex", rule)
        self.assertIn("align-items:center", rule)
        chip = css.split(".std-chip{border:1px solid var(--line)", 1)[1].split("}", 1)[0]
        self.assertIn("min-height:32px", chip)
        # Equal specificity + a media query adds none: an earlier 44px block
        # would lose to the 32px base rules, so the touch override must be the
        # last thing in the file.
        tail = css[css.index(".std-chip.aa"):]
        self.assertIn("@media (max-width:1100px){", tail)
        self.assertIn(".gate-action,.std-chip{min-height:44px", tail)

    def test_contrast_standard_switch_is_explicit(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="gate-standard"', html)
        preview_section = html.split('id="preview-pane"', 1)[1]
        self.assertIn('id="gate-standard"', preview_section)

        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("standard: 'AAA',", app)
        self.assertIn("const AA_BODY_MIN = 4.5;", app)
        self.assertIn("function aaWouldPass(gate)", app)
        self.assertIn("function renderStandardChip()", app)
        # both write paths carry the contract, and reset restores the default
        self.assertIn("standard: state.standard,",
                      app.split("const body = {", 1)[1].split("};", 1)[0])
        self.assertIn("standard: state.standard,",
                      app.split("const payload = {", 1)[1].split("};", 1)[0])
        self.assertIn("state.standard = 'AAA';", app)
        self.assertIn("meta.standard === state.standard", app)

        # The AA switch may only be offered for the one metric AA relaxes, and
        # only when *every* failure clears it -- `some` would offer a no-op.
        guard = app.split("function aaWouldPass(gate)", 1)[1].split("\n  }", 1)[0]
        self.assertIn("gate.failures.length > 0", guard)
        self.assertIn("gate.failures.every(", guard)
        self.assertNotIn(".some(", guard)
        self.assertIn("f.metric === 'fgOnBg'", guard)
        self.assertIn("f.actual >= AA_BODY_MIN", guard)

    @unittest.skipUnless(NODE, "node not installed")
    def test_aa_guard_behaviour_not_just_source(self):
        """Execute the real aaWouldPass: string asserts cannot catch `some`."""
        app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        chunk = app[app.index("const AA_BODY_MIN"):
                    app.index("function renderStandardChip")]
        script = chunk + """
const cases = [
  [{ok:false, failures:[{metric:'fgOnBg', actual:6.83}]}, true],
  [{ok:false, failures:[{metric:'fgOnBg', actual:6.83},
                        {metric:'onPrimary', actual:4.4}]}, false],
  [{ok:false, failures:[{metric:'fgOnBg', actual:4.4}]}, false],
  [{ok:false, failures:[{metric:'fgOnBg', actual:null}]}, false],
  [{ok:false, failures:[]}, false],
  [{ok:true, failures:[]}, false],
  [null, false],
];
let bad = 0;
for (const [gate, want] of cases) {
  const got = aaWouldPass(gate);
  if (got !== want) { bad++; console.log('MISMATCH', JSON.stringify(gate), got, want); }
}
console.log(bad === 0 ? 'aaWouldPass OK' : 'aaWouldPass FAILED ' + bad);
process.exit(bad === 0 ? 0 : 1);
"""
        proc = subprocess.run([NODE, "-e", script], capture_output=True,
                              text=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("aaWouldPass OK", proc.stdout)
        chip = app.split("function renderStandardChip()", 1)[1].split(
            "function renderGateBanner()", 1)[0]
        self.assertIn("4.5:1", chip)
        self.assertIn("7:1", chip)

    def test_radius_tokens_and_concentric_mini(self):
        css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
        for token in ("--r-sm:4px", "--r-md:8px", "--r-lg:12px", "--r-pill:999px"):
            self.assertIn(token, css)
        self.assertIn("border-radius:calc(var(--r-md) - 8px)", css)
        self.assertNotIn("calc(var(--r-md) - 7px)", css)
        for scattered in ("border-radius:5px", "border-radius:6px", "border-radius:7px",
                          "border-radius:9px", "border-radius:10px"):
            self.assertNotIn(scattered, css)

    def test_pane_elevation_and_typography_scale(self):
        css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
        self.assertIn("box-shadow:0 1px 2px rgba(20,20,15,.03)", css)
        for token in ("--text-xs:10px", "--text-sm:11px", "--text-md:12px",
                      "--text-lg:15px", "--text-xl:23px", "--fw-medium:500"):
            self.assertIn(token, css)
        for sub_10 in ("font-size:8.5px", "font-size:9px", "font-size:9.5px", "font-size:10.5px"):
            self.assertNotIn(sub_10, css)
        self.assertNotIn("letter-spacing:-.01em", css)
        self.assertNotIn("font-weight:700", css)
        self.assertIn("minmax(0,1fr)", css)

    def test_tab_indicator_and_textbox_trim(self):
        css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
        self.assertIn(".pv-tab-indicator", css)
        self.assertIn("text-box:trim-both cap alphabetic", css)
        self.assertNotIn("margin:3px 0", css)
        self.assertNotIn("margin-top:1px", css)
        pv = (ROOT / "web" / "preview.js").read_text(encoding="utf-8")
        self.assertIn("pv-tab-indicator", pv)
        self.assertIn("function positionTabIndicator(", pv)


if __name__ == "__main__":
    unittest.main()
