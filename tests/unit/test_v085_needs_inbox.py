"""v0.85.0 needs-you inbox: one count everywhere, the focus view's right column as an inbox (plugin needs_inbox)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from agentickit import features
from agentickit import plugins as P

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "src" / "agentickit"
UI = PKG / "plugins" / "needs_inbox" / "ui"
INDEX = PKG / "dashboard" / "index.html"


class Feature(unittest.TestCase):
    def test_core_feature_with_a_switch(self):
        f = [x for x in features.FEATURES if x.id == "needs_inbox"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0].tier, "core")   # the share build keeps core features

    def test_scripts_load_only_when_on(self):
        on = P.ui_assets({"needs_inbox": {"on": True}}, "index")
        self.assertTrue(any("/needs_inbox/index.js" in u for u in on["js"]))
        self.assertTrue(any("/needs_inbox/index.css" in u for u in on["css"]))
        off = P.ui_assets({"needs_inbox": {"on": False}}, "index")
        self.assertFalse(any("needs_inbox" in u for u in off["js"] + off["css"]))

    def test_font_sizes_from_the_scale(self):
        sizes = {int(n) for n in re.findall(r"(?<![\w.-])(\d+)px\s+'?(?:Geist|system)", (UI / "index.css").read_text())}
        sizes |= {int(n) for n in re.findall(r"font-size:\s*(\d+)px", (UI / "index.css").read_text())}
        self.assertTrue(sizes)
        self.assertLessEqual(sizes, {11, 12, 13, 14, 16, 20, 24, 32})


class OneCount(unittest.TestCase):
    """Tile, header button, dock badge, focus tile and calm view all count through needsTally()."""

    def setUp(self):
        self.s = INDEX.read_text(encoding="utf-8")

    def test_tally_counts_a_group_once(self):
        self.assertIn("function needsTally()", self.s)
        self.assertIn("new Set(nh.map(c => c.group || c.id)).size", self.s)

    def test_every_count_uses_it(self):
        self.assertNotIn("(state.needsHuman || []).length + (state.gatesList || []).length", self.s)
        self.assertGreaterEqual(self.s.count("needsTally()"), 6)
        self.assertIn("b.textContent = nT", self.s)   # the dock badge

    def test_focus_column_hook(self):
        self.assertIn("AFK.first('focus.needs', document.getElementById('fsd-need'))", self.s)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class Helpers(unittest.TestCase):
    """The plugin's pure helpers, run in node with a stub page."""

    def run_js(self, expr: str):
        js = ("const window = globalThis; globalThis.AFK = { on() {} }; globalThis.document = { addEventListener() {} };"
              "globalThis.sessionStorage = { getItem() { return null; }, setItem() {} };"
              + (UI / "index.js").read_text(encoding="utf-8") + f";\nconsole.log(JSON.stringify((() => {{ const T = window.__finTest; return {expr}; }})()));")
        r = subprocess.run(["node", "-"], input=js, capture_output=True, encoding="utf-8", timeout=30)   # utf-8 both ways (Windows)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_short_choice_labels(self):
        got = self.run_js("['UTC — store UTC, convert on display', 'Local time: what the streamer sees', "
                          "'(a) Keep it for one release', 'A very long answer that goes on and on without any break at all', 'No']"
                          ".map(T.shortOpt)")
        self.assertEqual(got[0], "UTC")
        self.assertEqual(got[1], "Local time")
        self.assertEqual(got[2], "Keep it for one release")
        self.assertTrue(got[3].endswith("…") and len(got[3]) <= 31)
        self.assertEqual(got[4], "No")

    def test_security_first_groups_once_notices_apart(self):
        got = self.run_js("""(() => { const r = T.sortCards([
            {id:'a', ticket:'T1', question:'Pick a colour', unblocks:5, group:'g1', group_tickets:['T1','T2']},
            {id:'b', ticket:'T2', question:'Pick a colour', unblocks:5, group:'g1', group_tickets:['T1','T2']},
            {id:'c', ticket:'T3', question:'Rotate the API key now?', unblocks:1},
            {id:'d', ticket:'T4', question:'Old button?', unblocks:1, asked_at:'2026-01-01'},
            {id:'e', question:'kit updated', kind:'info'},
            {id:'f', ticket:'T5', question:'handed off 3 times', source:'escalation'},
            {id:'g', ticket:'T6', question:'done already', answered:true}]);
          return [r.decisions.map(c => c.id), r.notices.map(c => c.id)]; })()""")
        self.assertEqual(got[0], ["c", "a", "d"])
        self.assertEqual(got[1], ["e", "f"])

    def test_merge_line(self):
        got = self.run_js("[T.gateLine({checks:[{id:'tests',ok:true},{id:'sup',ok:true,warn:true,detail:'type: ignore'}]}),"
                          " T.gateLine({checks:[{id:'build',ok:false}]}), T.gateLine({})]")
        self.assertIn("checks 2 of 2 passed", got[0]["html"])
        self.assertIn("1 amber: sup", got[0]["html"])
        self.assertEqual(got[1]["bad"], 1)
        self.assertEqual(got[2]["html"], "no checks ran")


class Followups(unittest.TestCase):
    """v0.85.2 Agents & models leads with who builds; the role x tier grid is legacy; the guide describes the modes."""

    def test_who_builds_is_on_the_models_tab(self):
        from agentickit import settings_schema as SS
        tabs = {f["path"]: f["tab"] for f in SS.public_schema()["fields"]}
        for p in ("pipeline.mode", "pipeline.standard_effort", "pipeline.strong_effort", "core.strong_model", "core.builder_model"):
            if p in tabs:
                self.assertEqual(tabs[p], "models", p)
        self.assertIn("pipeline.mode", tabs)

    def test_grid_on_the_legacy_tab(self):
        s = INDEX.read_text(encoding="utf-8")
        self.assertIn("(SET.tab === 'legacy' ? _mpBoxHtml() : '')", s)
        self.assertNotIn("(SET.tab === 'models' ? _mpBoxHtml() : '')", s)

    def test_help_names_the_modes_not_old_roles(self):
        from agentickit import settings_schema as SS
        hints = {f["path"]: f.get("hint", "") for f in SS.public_schema()["fields"]}
        self.assertNotIn("manager", hints["models.map.sonnet"])
        self.assertIn("standard", hints["models.map.sonnet"])
        self.assertIn("strong mode", hints["models.map.opus"])

    def test_guide_describes_standard_and_strong(self):
        from agentickit import agentguide as G
        self.assertIn("In **standard** mode", G.GUIDE)
        self.assertNotIn("the manager on every stage", G.GUIDE)


if __name__ == "__main__":
    unittest.main()
