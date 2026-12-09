"""v0.73.13: your automations after a build (afterhooks.py), bug tickets from the terminal, a ticket's `skills:` line,
and dropdowns that follow the theme."""
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import yaml

from agentickit import afterhooks as A
from agentickit.backlog import Ticket, load_backlog, skills_for, ticket_skills, ticket_warnings
from _support import pages   # v0.84.1 the share build has no reactor.html


def _w(after=None, backlog="# Backlog\n"):
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text(yaml.safe_dump({"automations": {"after": after or []}}), encoding="utf-8")
    (w / "BACKLOG.md").write_text(backlog, encoding="utf-8")
    return w


PY = f'"{sys.executable}"'


class Automations(unittest.TestCase):
    def test_settings_parse_and_defaults(self):
        w = _w([{"name": "e2e", "cmd": "npm test"}, {"name": "x y", "on": "schedule", "cron": "0 3 * * *", "cmd": "make", "on_fail": "bug"},
                {"name": "nocmd"}, {"name": "e2e", "cmd": "dup"}, {"on": "bogus", "cmd": "z", "on_fail": "nope"}])
        s = A.settings(w)
        self.assertEqual([e["name"] for e in s], ["e2e", "x-y", "automation-3"])
        self.assertEqual((s[0]["on"], s[0]["on_fail"], s[0]["enabled"]), ("merge", "warn", True))
        self.assertEqual((s[1]["on"], s[1]["on_fail"]), ("schedule", "bug"))
        self.assertEqual((s[2]["on"], s[2]["on_fail"]), ("merge", "warn"))

    def test_run_ok_and_fail_with_log(self):
        w = _w()
        ok = A.run_one(w, {"name": "ok", "cmd": f"{PY} -c \"print('hi')\"", "cwd": "", "timeout_minutes": 1, "on_fail": "warn"})
        self.assertTrue(ok["ok"]); self.assertIn("hi", Path(ok["log"]).read_text(encoding="utf-8"))
        bad = A.run_one(w, {"name": "bad", "cmd": f"{PY} -c \"import sys; print('boom'); sys.exit(3)\"", "cwd": "", "timeout_minutes": 1, "on_fail": "bug"},
                        "E1-T1 merged", "E1-T1")
        self.assertFalse(bad["ok"]); self.assertEqual(bad["rc"], 3); self.assertIn("boom", bad["tail"])
        self.assertEqual([r["name"] for r in A.runs(w)], ["bad", "ok"])
        d = A.bug_draft(bad)
        self.assertLessEqual(len(d["title"]), 80)
        self.assertTrue(any("exits 0" in x for x in d["detail"]))
        self.assertIn("kind: bug", d["detail"])

    def test_negative_exit_code_is_signed(self):
        w = _w()
        r = A.run_one(w, {"name": "neg", "cmd": f"{PY} -c \"import sys; sys.exit(-3 % 256 if sys.platform != 'win32' else -3)\"", "cwd": "",
                          "timeout_minutes": 1, "on_fail": "warn"})
        self.assertLess(r["rc"] if sys.platform == "win32" else -1, 0x7FFFFFFF)

    def test_card_answer_not_in_brief(self):
        import inspect
        from agentickit import needs_human
        self.assertIn('"autobug-", "seo-audit-"', inspect.getsource(needs_human))

    def test_cwd_stays_inside(self):
        w = _w()
        (w / "web").mkdir()
        r = A.run_one(w, {"name": "c", "cmd": f"{PY} -c \"import os; print(os.getcwd())\"", "cwd": "web", "timeout_minutes": 1, "on_fail": "warn"})
        self.assertIn("web", r["tail"])
        r = A.run_one(w, {"name": "c2", "cmd": f"{PY} -c \"import os; print(os.getcwd())\"", "cwd": "../..", "timeout_minutes": 1, "on_fail": "warn"})
        self.assertIn(str(w.resolve().name), r["tail"])

    def test_one_bug_a_day(self):
        w = _w()
        self.assertTrue(A.bug_allowed(w, "e2e"))
        A.note_bug(w, "e2e")
        self.assertFalse(A.bug_allowed(w, "e2e"))
        self.assertTrue(A.bug_allowed(w, "e2e", now=time.time() + 86401))
        self.assertTrue(A.bug_allowed(w, "other"))

    def test_epic_done(self):
        w = _w(backlog="## E1 — A\n- E1-T1 | done | P1 | a | deps: -\n- E1-T2 | todo | P1 | b | deps: -\n## E2 — B\n- E2-T1 | todo | P1 | c | deps: -\n")
        self.assertEqual(A.epic_done(w, "E1-T2"), "E1")     # the board isn't updated yet when the merge event arrives
        self.assertEqual(A.epic_done(w, "E1-T1"), "")
        self.assertEqual(A.epic_done(w, "E2-T1"), "E2")

    def test_schedule_due(self):
        w = _w([{"name": "nightly", "on": "schedule", "cron": "* * * * *", "cmd": "x"}, {"name": "m", "cmd": "y"}])
        self.assertEqual([e["name"] for e in A.due_schedules(w, now=time.time() + 120)], ["nightly"])

    def test_unquoted_on_key_in_yaml(self):
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        (w / ".agentickit" / "config.yaml").write_text("automations:\n  after:\n    - name: n\n      on: schedule\n      cron: '0 3 * * *'\n      cmd: x\n", encoding="utf-8")
        self.assertEqual(A.settings(w)[0]["on"], "schedule")   # YAML 1.1: `on` is the boolean true

    def test_save_round_trip(self):
        w = _w()
        out = A.save(w, [{"name": "e2e", "on": "epic", "cmd": "npm run e2e", "on_fail": "pause"}, {"name": "empty", "cmd": ""}])
        self.assertEqual([(e["name"], e["on"], e["on_fail"]) for e in out], [("e2e", "epic", "pause")])


class Skills(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(ticket_skills("skills: go-test, seo-audit"), {"*": ["go-test", "seo-audit"]})
        self.assertEqual(ticket_skills("  skills: coder=go-test; reviewer=web-design-guidelines, react-best-practices"),
                         {"coder": ["go-test"], "reviewer": ["web-design-guidelines", "react-best-practices"]})
        self.assertEqual(ticket_skills("why: x\nnothing"), {})
        self.assertEqual(skills_for("skills: a; coder=b", "coder"), ["a", "b"])
        self.assertEqual(skills_for("skills: reviewer=r", "lang-go"), ["r"])

    def test_unknown_skill_flagged_and_not_content(self):
        t = Ticket(id="E1-T1", status="todo", pri="P1", title="Short", deps=[], detail="• one\n• two\nskills: go-test, nope")
        self.assertEqual(ticket_warnings(t, {"go-test"}), ["unknown skill: nope"])
        self.assertEqual(ticket_warnings(t), [])

    def test_brief_says_it(self):
        from agentickit.native import _ticket_block
        w = _w(backlog="## E1 — A\n- E1-T1 | todo | P1 | Fix x | deps: -\n  • one\n  skills: coder=go-test\n")
        b = _ticket_block(w, "E1-T1")
        self.assertIn("Skills this ticket asks for: go-test (coder)", b)

    def test_stage_overrides_keep_requested(self):
        from agentickit.extensions import stage_overrides
        w = _w()
        for n in ("go-test", "other-skill"):
            (w / ".claude" / "skills" / n).mkdir(parents=True)
            (w / ".claude" / "skills" / n / "SKILL.md").write_text(f"---\nname: {n}\ndescription: zzz unrelated words\n---\nx\n", encoding="utf-8")
        o = stage_overrides(w, "coder", "skills: coder=go-test")
        self.assertNotIn("go-test", o)
        self.assertEqual(o.get("other-skill"), "name-only")
        self.assertEqual(stage_overrides(w, "qa", "skills: coder=go-test").get("go-test"), "name-only")


class BugCli(unittest.TestCase):
    def test_afk_bug(self):
        from click.testing import CliRunner
        from agentickit.cli import main
        w = _w()
        lf = w / "e2e.log"; lf.write_text("ok\nFAIL: checkout page\n", encoding="utf-8")
        import os
        cwd = os.getcwd()
        os.chdir(w)
        try:
            r = CliRunner().invoke(main, ["bug", "Discount code is ignored at checkout", "--actual", "20.00", "--expected", "18.00",
                                          "--step", "open /checkout", "--where", "/checkout", "--log", str(lf), "--skills", "go-test"])
        finally:
            os.chdir(cwd)
        self.assertEqual(r.exit_code, 0, r.output)
        t = load_backlog(w / "BACKLOG.md").tickets[0]
        self.assertTrue(t.id.startswith("BUGS-T"))
        self.assertEqual(t.kind, "bug")
        for x in ("actual: 20.00", "step 1: open /checkout", "FAIL: checkout page", "skills: go-test"):
            self.assertIn(x, t.detail)


class Dropdowns(unittest.TestCase):
    def test_select_themed_everywhere(self):
        root = Path(__file__).resolve().parents[2] / "src" / "agentickit" / "dashboard"
        css = (root / "kit.css").read_text(encoding="utf-8")
        self.assertIn("html select option", css)
        self.assertIn("html.light select { color-scheme: light", css)
        for page in pages("index.html", "brain.html", "reactor.html"):
            self.assertIn("kit.css?v=0.73.13", (root / page).read_text(encoding="utf-8"), page)


if __name__ == "__main__":
    unittest.main()
