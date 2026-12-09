"""v0.80.47 (BUGS-T12–T16): what the 18 Nov scan of four projects found — the same tool mistakes in every project,
lessons that never reach a brief (stuck at proposed, scoped to one module, near-duplicates) and "lessons" that are
really kit bugs — fixed: kit-wide tool rules, kit issues kept out of briefs, tool lessons everywhere, 2+ ticket lessons
filed at once, the brief's lessons logged, tool lessons shared across a PC's projects."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agentickit import learnstore as LS, lessons as L, toolrules

ROOT = Path(__file__).resolve().parents[2]
BACKLOG = ("# b\n\n## E1 — x\n- E1-T1 | todo | P1 | front | deps: -\n  module: frontend\n"
           "- E1-T2 | todo | P1 | back | deps: -\n  module: backend\n- E1-T3 | todo | P1 | back2 | deps: -\n  module: backend\n")


def _proj(name="proj", cfg="") -> Path:
    w = Path(tempfile.mkdtemp()) / name
    (w / ".agentickit").mkdir(parents=True)
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    (w / "BACKLOG.md").write_text(BACKLOG, encoding="utf-8")
    return w


class Home(unittest.TestCase):
    def setUp(self):
        self._old = os.environ.get("AGENTICKIT_HOME")
        os.environ["AGENTICKIT_HOME"] = tempfile.mkdtemp()

    def tearDown(self):
        if self._old is None:
            os.environ.pop("AGENTICKIT_HOME", None)
        else:
            os.environ["AGENTICKIT_HOME"] = self._old


class ToolRules(unittest.TestCase):
    def test_rules_text_and_wiring(self):
        t = toolrules.text()
        for want in ("Write / Edit", "heredoc", "PID", "Never by name", "agentickit wait", ".agentickit-scratch/"):   # v0.80.57 afk wait
            self.assertIn(want, t)
        self.assertLess(len(t.split()), 120)
        n = (ROOT / "src/agentickit/native.py").read_text(encoding="utf-8")
        self.assertIn('secs = [("tool rules", _tool_rules())] + list(secs)', n)       # manager + kit pipeline (start notes)
        for f in ("coder", "qa", "test-writer"):
            self.assertIn("## Tool rules", (ROOT / f"claude_templates/agents/{f}.md").read_text(encoding="utf-8"))
        self.assertIn(".agentickit-scratch/qa/", (ROOT / "claude_templates/agents/qa.md").read_text(encoding="utf-8"))

    def _hyg(self, cmd: str) -> int:
        env = dict(os.environ, AGENTICKIT_TASK_ID="t1")
        r = subprocess.run([sys.executable, str(ROOT / "claude_templates/hooks/afk_hygiene.py")],
                           input=json.dumps({"tool_input": {"command": cmd}}), text=True, capture_output=True, env=env)
        return r.returncode

    def test_sleep_loop_over_the_limit_is_refused(self):
        self.assertEqual(self._hyg("for i in $(seq 1 20); do sleep 30; done; grep x log"), 2)
        self.assertEqual(self._hyg("for i in {1..12}; do sleep 30; tail -1 x.log; done"), 2)
        self.assertEqual(self._hyg("for i in $(seq 1 10); do sleep 20; done"), 0)          # 200 s: fine
        self.assertEqual(self._hyg("until curl -s localhost:3000; do sleep 2; done"), 0)   # exits when ready


class KitIssues(unittest.TestCase):
    def test_classify(self):
        self.assertTrue(L.about_kit("When the done-gate says no review PASS, check the ledger line's SHA"))
        self.assertTrue(L.about_kit("A ledger-only commit moves HEAD past the commit a review PASS names"))
        self.assertTrue(L.about_kit("The AgenticKit guard blocks any command that mentions `.claude/hooks/`"))
        self.assertFalse(L.about_kit("Post each invoice to the general ledger before closing the month"))
        self.assertFalse(L.about_kit("Use `useMemo` for the chart data in `Dashboard.tsx`"))
        self.assertTrue(L.is_tool("The Git Bash tool turns `\\\\` into `\\` inside quoted heredocs; use the Write tool"))
        self.assertFalse(L.is_tool("Use `useMemo` for the chart data in `Dashboard.tsx`"))

    def test_kit_lesson_goes_to_kit_issues_not_briefs(self):
        w = _proj()
        LS.propose(w, "E1-T2", ["When the done-gate says no review PASS, check the ledger line's SHA length"])
        it = LS.load_proposals(w)["items"][0]
        self.assertEqual(it["state"], "kit")
        self.assertEqual([x["text"][:13] for x in L.kit_issues(w)], ["When the done"])
        self.assertEqual(L.brief_ids(w, "E1-T2"), [])

    def test_verified_kit_lesson_is_kept_out_and_offered_for_archive(self):
        w = _proj()
        LS.propose(w, "E1-T2", ["Run `go vet ./...` before the build in `backend/`"])
        d = LS.load_proposals(w)
        d["items"].append({"id": "k1", "text": "The done-gate wants the review PASS to name the branch HEAD",
                           "tickets": ["E1-T2"], "state": "verified", "how": "auto · routine", "first": "x", "last": "x"})
        LS._save(w, d)
        ids = L.brief_ids(w, "E1-T2")
        self.assertNotIn("k1", ids)
        self.assertTrue(any(c["id"] == "k1" and c["kind"] == "kit" for c in L.check_items(w)))


class Delivery(Home):
    def test_tool_lesson_from_a_frontend_ticket_reaches_a_backend_brief(self):
        w = _proj()
        LS.propose(w, "E1-T1", ["The Bash tool's shell rejects a heredoc with apostrophes; use the Write tool for files"])
        it = LS.load_proposals(w)["items"][0]
        self.assertEqual(it["state"], "verified")
        self.assertIn(it["id"], L.brief_ids(w, "E1-T2"))
        self.assertIn("heredoc", L.for_brief(w, "E1-T2"))

    def test_paraphrases_with_the_same_symbol_merge(self):
        w = _proj()
        LS.propose(w, "E1-T2", ["Call `migrate.Up()` before the server starts or the tables are missing"])
        LS.propose(w, "E1-T3", ["The tables are missing unless `migrate.Up()` runs first at server start"])
        items = LS.load_proposals(w)["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["tickets"], ["E1-T2", "E1-T3"])

    def test_two_tickets_beat_the_weekly_cap(self):
        w = _proj(cfg="brain:\n  auto_accept_per_week: 1\n")
        LS.propose(w, "E1-T2", ["Run `make gen` after editing `api/schema.graphql`"])
        LS.propose(w, "E1-T2", ["Seed `testdata/users.json` before running `go test ./internal/users`"])
        items = {i["text"][:8]: i for i in LS.load_proposals(w)["items"]}
        self.assertEqual(items["Seed `te"]["state"], "proposed")                 # cap reached, one ticket: waits
        LS.propose(w, "E1-T3", ["Seed `testdata/users.json` before running `go test ./internal/users`"])
        self.assertEqual({i["text"][:8]: i for i in LS.load_proposals(w)["items"]}["Seed `te"]["state"], "verified")

    def test_unclog_clears_the_stuck_queue(self):
        w = _proj()
        LS._save(w, {"items": [
            {"id": "a", "text": "Hand-written ledger PASS lines are not a review", "tickets": ["E1-T1"], "state": "proposed",
             "class": "critical", "how": "needs you: merges and gates", "first": "x", "last": "x"},
            {"id": "b", "text": "Run `npm ci` in `frontend/` before the type-check", "tickets": ["E1-T1", "E1-T2"],
             "state": "proposed", "class": "routine", "how": "waiting: weekly auto-accept cap", "first": "x", "last": "x"},
            {"id": "c", "text": "Write C# files with the Write tool, a heredoc mangles backslashes", "tickets": ["E1-T1"],
             "state": "verified", "class": "routine", "how": "auto · routine", "area": {"modules": ["frontend"], "paths": []},
             "first": "x", "last": "x"}]})
        u = L.unclog(w)
        self.assertEqual(u, {"kit": 1, "filed": 1, "tool": 1})
        st = {i["id"]: i["state"] for i in LS.load_proposals(w)["items"]}
        self.assertEqual(st, {"a": "kit", "b": "verified", "c": "verified"})
        self.assertIn("c", L.brief_ids(w, "E1-T2"))
        self.assertEqual(L.unclog(w), {"kit": 0, "filed": 0, "tool": 0})       # idempotent

    def test_brief_ids_are_logged_by_the_runner(self):
        n = (ROOT / "src/agentickit/native.py").read_text(encoding="utf-8")
        self.assertIn('"brain.lessons_in_brief"', n)
        self.assertIn('"kind": "lessons", "ids": _lids', n)


class Share(Home):
    def test_tool_lessons_cross_projects_as_proposals(self):
        a, b = _proj("alpha"), _proj("beta")
        LS.propose(a, "E1-T1", ["On Windows, stop the dev server by the PID `Start-Process -PassThru` gave you"])
        LS.propose(a, "E1-T2", ["Run `make gen` after editing `api/schema.graphql`"])        # project code: stays home
        self.assertEqual(LS.share_tools(a), {"out": 1, "in": 0})
        self.assertEqual(LS.share_tools(b), {"out": 0, "in": 1})
        got = LS.load_proposals(b)["items"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["state"], "proposed")                              # never verified on arrival
        self.assertIn("alpha", got[0]["how"])
        self.assertEqual(L.brief_ids(b, "E1-T2"), [])
        self.assertEqual(LS.share_tools(b), {"out": 0, "in": 0})
        LS.propose(b, "E1-T3", ["On Windows, stop the dev server by the PID `Start-Process -PassThru` gave you"])
        self.assertEqual(LS.load_proposals(b)["items"][0]["state"], "verified")   # its own ticket confirmed it

    def test_off_switch(self):
        a = _proj("alpha", cfg="brain:\n  share_tool_lessons: false\n")
        LS.propose(a, "E1-T1", ["On Windows, stop the dev server by the PID `Start-Process -PassThru` gave you"])
        self.assertEqual(LS.share_tools(a), {"out": 0, "in": 0})


if __name__ == "__main__":
    unittest.main()
