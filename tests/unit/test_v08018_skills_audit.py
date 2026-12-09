"""v0.80.18: skills can be read and edited; a model audits skills and learnings into a report you accept or reject;
the kit's own post-run work is on the fleet; a done ticket says how long it took; the empty NEEDS YOU panel says so."""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from _support import write

from agentickit import kitwork, skillaudit as SA
from agentickit.slices import timing

SKILL = "---\nname: {n}\ndescription: {d}\n---\n# {n}\nDo the thing.\n"


def _proj():
    w = Path(tempfile.mkdtemp())
    write(w / ".claude" / "skills" / "py-style" / "SKILL.md", SKILL.format(n="py-style", d="Python style rules"))
    write(w / ".claude" / "skills" / "old-flask" / "SKILL.md", SKILL.format(n="old-flask", d="Flask 1.x patterns"))
    from agentickit import learnstore as _b
    data = {"items": [{"id": "a1", "text": "Run pytest -q before COMPLETE", "state": "verified", "tickets": ["T-1"]},
                      {"id": "a2", "text": "Always run pytest -q before you finish", "state": "verified", "tickets": ["T-2"]},
                      {"id": "a3", "text": "The API lives in api/v1", "state": "verified", "tickets": ["T-3"]}]}
    _b._save(w, data)
    return w


class ReadEdit(unittest.TestCase):
    def test_read_and_edit_a_skill(self):
        w = _proj()
        d = SA.read_skill(w, "py-style")
        self.assertIn("Python style rules", d["text"]); self.assertEqual(d["path"], ".claude/skills/py-style/SKILL.md")
        r = SA.write_skill(w, "py-style", d["text"] + "Use f-strings.\n", d["mtime"])
        self.assertTrue(r["ok"]); self.assertIn("f-strings", (w / ".claude/skills/py-style/SKILL.md").read_text())
        self.assertTrue((w / ".claude/skills/py-style/SKILL.md.bak").exists())
        with self.assertRaises(ValueError):                       # stale: changed since opened
            SA.write_skill(w, "py-style", d["text"], d["mtime"] - 100)
        with self.assertRaises(ValueError):                       # lost its front matter
            SA.write_skill(w, "py-style", "just text", None)
        with self.assertRaises(KeyError):
            SA.read_skill(w, "../../etc")


class Audit(unittest.TestCase):
    def test_a_report_keeps_only_findings_about_real_items_and_applies_only_what_you_accept(self):
        w = _proj()
        raw = json.dumps({"summary": "one stale skill, one repeated lesson", "findings": [
            {"kind": "skill", "target": "old-flask", "action": "remove", "category": "deprecated", "reason": "the project uses FastAPI"},
            {"kind": "learning", "target": "a2", "action": "merge", "merge_with": "a1", "category": "redundant", "reason": "same lesson as a1"},
            {"kind": "skill", "target": "not-there", "action": "remove", "reason": "made up"},
            {"kind": "learning", "target": "a3", "action": "rewrite", "reason": "not an action we do"},
            {"kind": "skill", "target": "py-style", "action": "keep", "reason": "fine"}]})
        rep = SA.run(w, "you", caller=lambda p: (raw, 0.04))
        self.assertEqual([(f["kind"], f["target"], f["action"]) for f in rep["findings"]],
                         [("skill", "old-flask", "remove"), ("learning", "a2", "merge")])
        self.assertEqual(rep["cost_usd"], 0.04); self.assertIn("Flask 1.x", rep["findings"][0]["what"])
        self.assertTrue((w / ".claude/skills/old-flask").exists())          # nothing changed yet
        r = SA.decide(w, rep["id"], 0, True)
        self.assertTrue(r["ok"]); self.assertFalse((w / ".claude/skills/old-flask").exists())
        self.assertTrue((w / ".agentickit/skills-removed/old-flask/SKILL.md").exists())
        self.assertEqual(SA.decide(w, rep["id"], 1, False)["state"], "rejected")
        from agentickit import learnstore as _b
        self.assertIn("a2", {i["id"] for i in _b.load_proposals(w)["items"] if i.get("state") == "verified"})   # rejected: kept
        self.assertFalse(SA.decide(w, rep["id"], 0, True)["ok"])            # decided once
        ls = SA.listing(w)
        self.assertEqual((ls[0]["findings"], ls[0]["pending"]), (2, 0))

    def test_the_prompt_carries_the_skills_and_learnings(self):
        w = _proj()
        p = SA.prompt(w, SA._skills(w), SA._learnings(w))
        for x in ("old-flask", "Flask 1.x patterns", "a2", "Always run pytest"):
            self.assertIn(x, p)

    def test_tickets_that_name_a_skill_are_in_the_audit_input(self):
        # v0.80.19 (seen live): the audit called a skill "unused" that an open ticket names in its skills: line
        w = _proj()
        from _support import backlog
        backlog(w, [("T-1", "todo", ""), ("T-2", "done", "")])
        bl = (w / "BACKLOG.md").read_text()
        bl = bl.replace("- T-1 | todo", "- T-1 | todo", 1)
        lines = bl.splitlines()
        i = next(k for k, l in enumerate(lines) if l.startswith("- T-1"))
        lines.insert(i + 1, "  skills: py-style")
        j = next(k for k, l in enumerate(lines) if l.startswith("- T-2"))
        lines.insert(j + 1, "  skills: py-style, old-flask")
        (w / "BACKLOG.md").write_text("\n".join(lines) + "\n")
        sk = {s["folder"]: s for s in SA._skills(w)}
        self.assertEqual(sk["py-style"]["named_by_open_tickets"], ["T-1"]); self.assertEqual(sk["py-style"]["named_by_done_tickets"], 1)
        self.assertEqual(sk["old-flask"]["named_by_open_tickets"], [])
        self.assertIn("named by an OPEN ticket", SA.prompt(w, list(sk.values()), []))

    def test_a_failed_call_is_a_report_with_the_error(self):
        w = _proj()
        def boom(p):
            raise TimeoutError("no answer in 240 s")
        rep = SA.run(w, "schedule", caller=boom)
        self.assertIn("TimeoutError", rep["error"]); self.assertEqual(rep["findings"], [])

    def test_schedule(self):
        w = _proj()
        self.assertFalse(SA.due(w))
        write(w / ".agentickit" / "config.yaml", "skill_audit:\n  schedule: daily\n")
        self.assertTrue(SA.due(w))
        SA.run(w, "x", caller=lambda p: '{"findings": []}')
        self.assertFalse(SA.due(w)); self.assertTrue(SA.due(w, time.time() + 86401))


class KitWorkAndTiming(unittest.TestCase):
    def test_kit_work_is_a_fleet_row_until_it_ends(self):
        kitwork.begin("mt-x", "AB-9", "testing the merged result", "/p")
        rows = kitwork.rows("/p")
        self.assertEqual([(r["current_ticket"], r["phase"], r["kit_work"]) for r in rows], [("AB-9", "testing the merged result", True)])
        self.assertEqual(kitwork.rows("/p", {"AB-9"}), [])                  # a live run shows its own phase
        self.assertEqual(kitwork.rows("/other"), [])
        kitwork.end("mt-x")
        self.assertEqual(kitwork.rows("/p"), [])

    def test_time_taken(self):
        from datetime import datetime, timezone
        t0 = 1_800_000_000.0
        st = {"runs": [{"task_id": "a", "outcome": "handoff", "t": t0 + 600},
                       {"task_id": "b", "outcome": "complete", "t": t0 + 4000},
                       {"task_id": "b", "outcome": "complete", "t": t0 + 4100,
                        "merged": {"at": datetime.fromtimestamp(t0 + 5000, timezone.utc).isoformat()}}]}
        starts = {"a": t0, "b": t0 + 3600}
        r = timing(st, starts.get)
        self.assertEqual((r["runs"], r["working_s"], r["total_s"]), (2, 600 + 400, 5000))
        self.assertIsNone(timing({"runs": []}, starts.get))


class Dashboard(unittest.TestCase):
    def test_the_pieces_are_wired(self):
        root = Path(SA.__file__).parent
        html = (root / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("gate: ['blocked / needs you'", html)
        self.assertIn("nd-clear", html); self.assertIn("All clear", html)
        self.assertIn("r.kit_work", html); self.assertIn("t.timing", html)
        js = (root / "plugins" / "learnings" / "ui" / "all.js").read_text(encoding="utf-8")
        for fn in ("skEdit", "skAuditPanel", "skDecide", "skList"):
            self.assertIn(f"function {fn}(", js)
        self.assertIn("PUT', '/api/settings'", js)


if __name__ == "__main__":
    unittest.main()
