"""v0.21 router + model routing: pure functions over temp dirs, no daemon."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agentickit import model_routing as MR
from agentickit import router as R
from agentickit.backlog import load_backlog

BACKLOG = """# Backlog

## E1 — demo epic
- E1-T1 | todo | P1 | Rename legacy namespaces | deps: -
  module: core
  tier: light
- E1-T2 | todo | P0 | Migrate auth schema to new token store | deps: E1-T1, E1-T3
  module: core
  - old sessions keep working
  - tokens rotate on refresh
  - rbac rules preserved
  - audit log row per rotation
  - migration reversible
  - no downtime
- E1-T3 | todo | P2 | Fix typo in README | deps: -
- E1-T4 | handoff | P1 | Add /healthz endpoint | deps: -
  tier: standard
"""


class RoutingTable(unittest.TestCase):
    NOPLAN = {"windows": []}

    def test_v23_table_light_standard_full(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            lt = MR.resolve(w, "light", plan_snapshot=self.NOPLAN)
            self.assertEqual((lt["roles"]["coder"], lt["efforts"]["coder"]), ("sonnet", "medium"))
            self.assertEqual((lt["roles"]["researcher"], lt["efforts"]["researcher"]), ("haiku", "high"))
            self.assertEqual((lt["roles"]["reviewer"], lt["efforts"]["reviewer"]), ("sonnet", "high"))
            self.assertIn("architect", lt["skip"])
            self.assertEqual(lt["manager_effort"], "low")
            st = MR.resolve(w, "standard", plan_snapshot=self.NOPLAN)
            self.assertEqual((st["roles"]["coder"], st["efforts"]["coder"]), ("sonnet", "medium"))   # v24
            self.assertEqual((st["roles"]["reviewer"], st["efforts"]["reviewer"]), ("sonnet", "medium"))   # v25
            fu = MR.resolve(w, "full", plan_snapshot=self.NOPLAN)
            self.assertEqual((fu["roles"]["coder"], fu["efforts"]["coder"]), ("opus", "high"))
            self.assertEqual((fu["roles"]["reviewer"], fu["efforts"]["reviewer"]), ("opus", "high"))
            self.assertEqual(fu["roles"]["security-auditor"], "opus")
            self.assertEqual((fu["roles"]["researcher"], fu["efforts"]["researcher"]), ("sonnet", "medium"))
            for r in ("planner", "epic-reviewer", "librarian", "ux-reviewer"):
                self.assertNotIn(r, fu["roles"])           # kit-run roles / profile-only lens
            self.assertEqual(json.loads((w / ".agentickit" / "models.json").read_text())["v"], MR.TABLE_VERSION)

    def test_effort_shift_caps_at_xhigh_and_skips_clerical_roles(self):
        with tempfile.TemporaryDirectory() as d:
            r = MR.resolve(Path(d), "full", effort_shift=3, plan_snapshot=self.NOPLAN)
            self.assertEqual(r["efforts"]["coder"], "xhigh")
            self.assertEqual(r["efforts"]["reviewer"], "xhigh")
            self.assertEqual(r["efforts"]["git-agent"], "low")
            self.assertEqual(r["efforts"]["researcher"], "medium")

    def test_v21_table_migrates_keeping_edits(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".agentickit" / "models.json"
            p.parent.mkdir(parents=True)
            v21 = json.loads(json.dumps({"heavy_pool": "fable", "manager": {"full": "sonnet", "standard": "sonnet", "light": "sonnet"},
                                         "roles": {k: dict(v) for k, v in MR._V21_ROLES.items()},
                                         "asymmetric_review": True, "effort": {k: dict(v) for k, v in MR._V21_EFFORT.items()}}))
            v21["roles"]["qa"]["full"] = "opus"                 # a human edit (review role: applied to standard tickets)
            p.write_text(json.dumps(v21))
            r = MR.resolve(Path(d), "standard", plan_snapshot=self.NOPLAN)
            t = json.loads(p.read_text())
            self.assertEqual(t["v"], MR.TABLE_VERSION)
            self.assertEqual(t["heavy_pool"], "fable")
            self.assertEqual(r["roles"]["coder"], "sonnet")       # untouched default cell → new default (v24: sonnet on standard)
            self.assertEqual(r["roles"]["qa"], "opus")            # the edit moved to the tier it applied to
            self.assertTrue((Path(d) / ".agentickit" / "models.v21.json").exists())

    def test_prompt_block_lists_model_effort_and_policies(self):
        with tempfile.TemporaryDirectory() as d:
            b = MR.prompt_block(MR.resolve(Path(d), "standard", plan_snapshot=self.NOPLAN))
            self.assertIn('- coder: model "sonnet", effort "medium"', b)   # v24
            self.assertIn("NO web tools", b)
            self.assertIn("SendMessage", b)
            self.assertIn("IN PARALLEL", b)

    def test_kind_rules(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            bug = MR.resolve(w, "standard", kind="bug", plan_snapshot=self.NOPLAN)
            self.assertEqual(bug["efforts"]["coder"], "high")
            self.assertTrue(any("reproduce" in n for n in bug["notes"]))
            docs = MR.resolve(w, "light", kind="docs", plan_snapshot=self.NOPLAN)
            self.assertIn("qa", docs["skip"]); self.assertEqual(docs["force_tier"], "light")
            data = MR.resolve(w, "full", kind="data", plan_snapshot=self.NOPLAN)
            self.assertEqual(data["roles"]["coder"], "sonnet")
            mig = MR.resolve(w, "full", kind="migration", plan_snapshot=self.NOPLAN)
            self.assertEqual(mig["efforts"]["reviewer"], "xhigh"); self.assertEqual(mig["suggest_tier"], "full")

    def test_profiles(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            fe = MR.resolve(w, "standard", module="web-ui", plan_snapshot=self.NOPLAN)
            self.assertEqual(fe["profile"], "frontend")
            self.assertEqual(fe["roles"]["ux-reviewer"], "sonnet")
            self.assertEqual(MR.resolve(w, "standard", module="catalog", plan_snapshot=self.NOPLAN)["profile"], "data")
            self.assertEqual(MR.resolve(w, "standard", module="build", plan_snapshot=self.NOPLAN)["profile"], "")
            self.assertEqual(MR.resolve(w, "standard", kind="docs", module="api", plan_snapshot=self.NOPLAN)["profile"], "docs")

    def test_heavy_switch_to_fable(self):
        with tempfile.TemporaryDirectory() as d:
            tight = {"windows": [{"key": "7d", "pct": 85}, {"key": "7d:fable", "pct": 40}]}
            r = MR.resolve(Path(d), "full", plan_snapshot=tight)
            self.assertEqual(r["roles"]["coder"], "fable")
            self.assertEqual(r["roles"]["qa"], "sonnet")
            self.assertTrue(any("fable" in n for n in r["notes"]))
            both = {"windows": [{"key": "7d", "pct": 85}, {"key": "7d:fable", "pct": 95}]}
            self.assertEqual(MR.resolve(Path(d), "full", plan_snapshot=both)["roles"]["coder"], "opus")

    def test_researcher_falls_back_to_sonnet(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            for i in range(6):
                MR.record_researcher(w, f"t{i}", "haiku", spawns=2 if i < 3 else 1, low_conf=0, max_ctx=40000)
            r = MR.resolve(w, "light", plan_snapshot=self.NOPLAN)
            self.assertEqual((r["roles"]["researcher"], r["efforts"]["researcher"]), ("sonnet", "medium"))

    def test_tier_and_effort_ladders(self):
        self.assertEqual(MR.tier_up("light"), "standard")
        self.assertEqual(MR.tier_up("full"), "full")
        self.assertEqual(MR.effort_up("high"), "xhigh")
        self.assertEqual(MR.effort_up("xhigh"), "xhigh")      # cap, never max automatically


class Suggestions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "BACKLOG.md").write_text(BACKLOG, encoding="utf-8")
        self.bl = load_backlog(self.root / "BACKLOG.md")

    def tearDown(self):
        self.tmp.cleanup()

    def test_narrow_ticket_suggests_light(self):
        sg = R.suggest(self.root, self.bl.get("E1-T3"))
        self.assertEqual(sg["tier"], "light")
        self.assertTrue(any(r.startswith("narrow words") and "typo" in r for r in sg["reasons"]))

    def test_risky_ticket_suggests_full(self):
        sg = R.suggest(self.root, self.bl.get("E1-T2"))
        self.assertEqual(sg["tier"], "full")
        self.assertTrue(any(r.startswith("risky words") for r in sg["reasons"]))
        self.assertIn("P0", sg["reasons"])

    def test_manual_tier_wins_in_shadow_and_auto(self):
        d = R.decide(self.root, "E1-T1", mode="shadow", record=False)
        self.assertEqual((d["tier"], d["source"], d["suggested"]), ("light", "manual", "light"))
        d = R.decide(self.root, "E1-T2", mode="auto", record=False)   # no tier: line → auto applies
        self.assertEqual((d["tier"], d["source"]), ("full", "auto"))
        d = R.decide(self.root, "E1-T3", mode="shadow", record=False)  # no tier: line, shadow → the default tier
        self.assertEqual((d["tier"], d["source"], d["suggested"]), ("standard", "default", "light"))   # v0.80.57 was full
        d = R.decide(self.root, "E1-T3", mode="auto", record=False)    # auto applies the suggestion
        self.assertEqual((d["tier"], d["source"]), ("light", "auto"))

    def test_off_mode_never_logs(self):
        R.decide(self.root, "E1-T1", mode="shadow", record=True)
        self.assertTrue((self.root / R.LOG).exists())
        n = len((self.root / R.LOG).read_text().splitlines())
        R.decide(self.root, "E1-T1", mode="shadow", record=False)
        self.assertEqual(len((self.root / R.LOG).read_text().splitlines()), n)

    def test_escalation_ladder_from_slice_state(self):
        from agentickit.slices import SliceState
        st = SliceState(self.root, "E1-T4")
        st.record_run("handoff", reason="ran out", task_id="t1")
        st.bump_handoff()
        self.assertEqual(R.escalation(self.root, "E1-T4")["level"], 0)     # one handoff is normal
        st.record_run("handoff", reason="again", task_id="t2"); st.bump_handoff()
        e = R.escalation(self.root, "E1-T4")
        self.assertEqual(e["level"], 1)
        self.assertEqual(e["effort_shift"], 1)
        st.record_run("blocked", reason="gate", task_id="t3", gate_blocks=1); st.bump_handoff()
        e = R.escalation(self.root, "E1-T4")
        self.assertEqual(e["level"], 3)
        self.assertTrue(e["force_full"])
        d = R.decide(self.root, "E1-T4", mode="shadow", record=False)
        self.assertEqual((d["tier"], d["source"], d["effort_shift"]), ("full", "escalated", 2))

    def test_thumbs_down_never_suggests_below_current(self):
        from agentickit import scores as S
        p = self.root / S.SCORES
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"ticket": "E1-T4", "score": -1, "auto": {}}) + "\n")
        sg = R.suggest(self.root, self.bl.get("E1-T4"))   # manual standard; rules would say light-ish
        self.assertNotEqual(sg["tier"], "light")
        self.assertEqual(sg["floor"], "standard")

    def test_backlog_view_sorted_and_agreement(self):
        rows = R.backlog_view(self.root, "shadow")
        self.assertEqual({r["ticket"] for r in rows}, {"E1-T1", "E1-T2", "E1-T3", "E1-T4"})
        R.decide(self.root, "E1-T1", mode="shadow")     # manual light, suggested light → agree
        R.decide(self.root, "E1-T4", mode="shadow")     # manual standard, suggested standard → agree
        R.decide(self.root, "E1-T2", mode="shadow")     # no manual tier → not counted
        a = R.agreement(self.root)
        self.assertEqual((a["decisions"], a["with_manual"], a["agree"], a["agree_pct"]), (3, 2, 2, 100))


if __name__ == "__main__":
    unittest.main()
