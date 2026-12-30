"""Unit tests for the ui-walkthrough plugin validator, renderer, and CLI."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "plugins/ui-walkthrough/skills/ui-walkthrough"
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))

import render_walkthrough  # noqa: E402
from ui_walkthrough import WalkthroughError, render_walkthrough as render_html, validate  # noqa: E402


def minimal_spec(**overrides):
    spec = {
        "version": 1,
        "title": "Sample Walkthrough",
        "boxes": [
            {"id": "pane", "layer": "container"},
            {"id": "card", "layer": "card", "surface": "surface-2"},
        ],
        "states": [
            {
                "label": "Before",
                "caption": "Initial state.",
                "boxes": {
                    "pane": {"x": 16, "y": 40, "w": 320, "h": 160, "title": "Pane"},
                    "card": {
                        "x": 28, "y": 80, "w": 296, "h": 80, "title": "Card",
                        "actions": [{"id": "go", "label": "Continue", "primary": True}],
                    },
                },
            },
            {
                "label": "After",
                "caption": "Morphed state.",
                "boxes": {
                    "pane": {"x": 16, "y": 40, "w": 320, "h": 120, "title": "Pane"},
                    "card": {"x": 28, "y": 72, "w": 296, "h": 48, "title": "Card", "badge": "DONE", "badge_tone": "green"},
                },
            },
        ],
        "intents": [
            {
                "caption": "**Intent:** tighten card before morphing.",
                "dim": [],
                "spot_action": "go",
                "spotlights": {"pane": "green", "card": "amber"},
                "ghosts": [{"x": 28, "y": 72, "w": 296, "h": 48, "label": "TARGET", "tone": "green"}],
                "move_arrows": [{"path": "M 324 110 L 350 110", "tone": "green", "style": "dashed"}],
                "notes": [{"kicker": "TIGHTEN", "body": "Shrink card to **48px**.", "tone": "amber", "x": 360, "y": 60, "w": 180}],
                "paint_arrows": [{"path": "M 358 80 Q 340 80, 326 92", "head": "M 336 92 L 325 93 L 329 82", "tone": "amber"}],
            }
        ],
    }
    spec.update(overrides)
    return spec


class SchemaTests(unittest.TestCase):
    def test_minimal_and_example_specs_are_valid(self):
        self.assertEqual(validate(minimal_spec()), [])
        example = json.loads((SKILL / "reference/example-walkthrough.json").read_text(encoding="utf-8"))
        self.assertEqual(validate(example), [])

    def test_rejects_bad_version_bool_unknown_ids_and_missing_annotations(self):
        for bad_ver in (2, True, False, "1"):
            with self.subTest(version=bad_ver):
                self.assertTrue(any("version:" in e for e in validate(minimal_spec(version=bad_ver))))

        bad = minimal_spec(version=2)
        bad["states"][0]["boxes"]["ghost"] = {"x": 0, "y": 0, "w": 10, "h": 10}
        bad["intents"][0]["dim"] = ["missing"]
        bad["intents"][0]["notes"] = []
        bad["intents"][0]["paint_arrows"] = []
        errors = validate(bad)
        joined = "\n".join(errors)
        self.assertIn("version:", joined)
        self.assertIn("states[0].boxes.ghost:", joined)
        self.assertIn("intents[0].dim[0]:", joined)
        self.assertIn("intents[0].notes:", joined)
        self.assertIn("intents[0].paint_arrows:", joined)

    def test_rejects_unhashable_box_id_list_elements_without_crashing(self):
        bad = minimal_spec()
        bad["intents"][0]["dim"] = [{}]
        bad["intents"][0]["dim_upper"] = [["nested"]]
        bad["intents"][0]["mark_cut"] = [123]
        bad["intents"][0]["hide_placeholder"] = [None]
        bad["intents"][0]["hide_body"] = [{"a": 1}]
        errors = validate(bad)
        self.assertEqual(len(errors), 5)

    def test_rejects_nan_and_infinity_numbers(self):
        bad = minimal_spec()
        bad["states"][0]["boxes"]["card"]["x"] = float("nan")
        bad["states"][0]["boxes"]["card"]["w"] = float("inf")
        bad["intents"][0]["notes"][0]["tilt"] = float("nan")
        bad["intents"][0]["dwell_ms"] = float("inf")
        errors = validate(bad)
        joined = "\n".join(errors)
        self.assertIn("card.x:", joined)
        self.assertIn("card.w:", joined)
        self.assertIn("tilt:", joined)
        self.assertIn("dwell_ms:", joined)

    def test_rejects_mismatched_intent_count(self):
        bad = minimal_spec(intents=[])
        errors = validate(bad)
        self.assertTrue(any("intents:" in err for err in errors))

    def test_rejects_unsafe_theme_colors_including_protocol_relative_urls(self):
        for unsafe in (
            "url(//evil.example/track)",
            "image-set(url(a.png) 1x)",
            "red; background:url(https://evil.example)",
            "expression(alert(1))",
            "var(--foo)",
        ):
            with self.subTest(color=unsafe):
                bad = minimal_spec(theme={"dark": {"bg": unsafe}})
                errors = validate(bad)
                self.assertTrue(any("theme.dark.bg:" in e for e in errors), errors)

        for safe in ("#0b0b0b", "#fff", "rgba(255, 255, 255, 0.11)", "oklch(0.65 0.14 150)", "white"):
            with self.subTest(safe_color=safe):
                self.assertEqual(validate(minimal_spec(theme={"dark": {"bg": safe}})), [])

    def test_rejects_non_moveto_svg_path_null_spotlight_bad_spot_action_note_w_and_divider(self):
        bad = minimal_spec(stage={"width": 688, "height": 424, "divider_x": 700})
        bad["intents"][0]["paint_arrows"][0]["path"] = "123 456"
        bad["intents"][0]["spotlights"]["card"] = None
        bad["intents"][0]["spot_action"] = "missing-btn"
        bad["intents"][0]["notes"][0]["w"] = 0
        bad["intents"][0]["notes"][0]["tilt"] = 25
        errors = validate(bad)
        joined = "\n".join(errors)
        self.assertIn("stage.divider_x:", joined)
        self.assertIn("paint_arrows[0].path:", joined)
        self.assertIn("spotlights.card:", joined)
        self.assertIn("spot_action:", joined)
        self.assertIn("notes[0].w:", joined)
        self.assertIn("notes[0].tilt:", joined)


class RenderTests(unittest.TestCase):
    def test_renders_self_contained_deterministic_html(self):
        spec = minimal_spec()
        first = render_html(spec)
        second = render_html(spec)
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("<!doctype html>"))
        self.assertNotIn("<link", first)
        self.assertNotIn("@import", first)
        self.assertIsNone(re.search(r"""(?:src|href)\s*=\s*["']?https?:|url\(\s*["']?https?:""", first))
        self.assertIn("background: transparent;", first)
        self.assertIn("prefers-reduced-motion: reduce", first)
        self.assertIn('filter id="painterly" filterUnits="userSpaceOnUse"', first)

    def test_single_pass_substitution_prevents_double_interpolation(self):
        spec = minimal_spec(title="Literal {{JS}} and {{CONFIG_JSON}} in title")
        spec["states"][0]["caption"] = "Body mentions {{JS}} and {{CSS}} placeholders."
        html_doc = render_html(spec)
        self.assertIn("Literal {{JS}} and {{CONFIG_JSON}} in title", html_doc)
        self.assertIn("Body mentions {{JS}} and {{CSS}} placeholders.", html_doc)
        # Extract embedded spec JSON and verify it parses cleanly without JS injected into it
        m = re.search(r'<script id="walkthrough-spec" type="application/json">(.*?)</script>', html_doc, re.S)
        self.assertIsNotNone(m)
        parsed = json.loads(m.group(1))
        self.assertEqual(parsed["title"], "Literal {{JS}} and {{CONFIG_JSON}} in title")

    def test_escapes_title_and_script_breakout_in_json(self):
        spec = minimal_spec(title='</title><script>alert(1)</script>')
        spec["states"][0]["caption"] = "</script><img src=x onerror=1>"
        html_doc = render_html(spec)
        self.assertIn("&lt;/title&gt;&lt;script&gt;alert(1)&lt;/script&gt;", html_doc)
        self.assertNotIn("</script><img", html_doc)
        self.assertIn("\\u003c/script\\u003e", html_doc)

    def test_container_spotlights_never_override_z_index(self):
        css = (SKILL / "templates/walkthrough.css").read_text(encoding="utf-8")
        for spot in (".box.spot-green", ".box.spot-amber", ".box.spot-red"):
            block = css.split(spot, 1)[1].split("}", 1)[0]
            self.assertNotIn("z-index", block)

    def test_theme_overrides_and_micro_components(self):
        spec = minimal_spec(
            theme={"default": "light", "light": {"bg": "#f5f4f0", "green": "#1b6b46"}},
            micro_components=[{"title": "Badge", "badge": "NEW", "badge_tone": "green"}],
        )
        html_doc = render_html(spec)
        self.assertIn('--bg: #f5f4f0;', html_doc)
        self.assertIn('--green: #1b6b46;', html_doc)
        self.assertIn('data-theme="light"', html_doc)
        self.assertIn('"micro_components"', html_doc)

    def test_out_of_range_or_bool_beat_raises(self):
        for bad_beat in (9, -1, True):
            with self.subTest(beat=bad_beat):
                with self.assertRaises(WalkthroughError):
                    render_html(minimal_spec(), initial_beat=bad_beat)


class CliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def run_cli(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = render_walkthrough.main([str(a) for a in args])
        return code, stdout.getvalue(), stderr.getvalue()

    def test_cli_renders_default_and_preview_dir(self):
        src = self.tmp / "walkthrough.json"
        src.write_text(json.dumps(minimal_spec()), encoding="utf-8")
        code, stdout, stderr = self.run_cli(src)
        self.assertEqual(code, 0, stderr)
        out = self.tmp / "walkthrough.html"
        self.assertEqual(stdout.strip(), str(out))
        self.assertTrue(out.is_file())

        pdir = self.tmp / "beats"
        code, stdout, stderr = self.run_cli(src, "--preview-dir", pdir, "--theme", "light")
        self.assertEqual(code, 0, stderr)
        lines = stdout.strip().splitlines()
        self.assertEqual(len(lines), 3)
        for i in range(3):
            p = pdir / f"beat-{i}.html"
            self.assertTrue(p.is_file())
            doc = p.read_text(encoding="utf-8")
            self.assertIn(f'"initialBeat":{i}', doc)
            self.assertIn('"autoplay":false', doc)
            self.assertIn('"theme":"light"', doc)

    def test_cli_preview_dir_not_created_on_invalid_spec_and_rejects_conflicting_flags(self):
        bad = self.tmp / "bad.json"
        bad.write_text('{"version": 99}', encoding="utf-8")
        pdir = self.tmp / "should-not-exist"
        code, _, stderr = self.run_cli(bad, "--preview-dir", pdir)
        self.assertEqual(code, 1)
        self.assertIn("version:", stderr)
        self.assertFalse(pdir.exists())

        src = self.tmp / "ok.json"
        src.write_text(json.dumps(minimal_spec()), encoding="utf-8")
        code, _, stderr = self.run_cli(src, "--preview-dir", pdir, "--beat", "1")
        self.assertEqual(code, 1)
        self.assertIn("cannot be combined", stderr)

    def test_cli_beat_override_and_error_exit(self):
        src = self.tmp / "spec.json"
        src.write_text(json.dumps(minimal_spec()), encoding="utf-8")
        out = self.tmp / "b1.html"
        code, _, stderr = self.run_cli(src, "--beat", "1", "-o", out)
        self.assertEqual(code, 0, stderr)
        doc = out.read_text(encoding="utf-8")
        self.assertIn('"initialBeat":1', doc)
        self.assertIn('"autoplay":false', doc)

    def test_example_walkthrough_renders_all_seven_beats(self):
        example = SKILL / "reference/example-walkthrough.json"
        pdir = self.tmp / "example-beats"
        code, stdout, stderr = self.run_cli(example, "--preview-dir", pdir)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(len(stdout.strip().splitlines()), 7)


if __name__ == "__main__":
    unittest.main()
