"""v0.80.8 (audit R6): skills as text for other tools; a rework that can't resume keeps its context; docs say what is true."""
from __future__ import annotations

import inspect
import tempfile
import unittest
from pathlib import Path

from agentickit import cliagents as CA

ROOT = Path(__file__).resolve().parents[2]


class Skills(unittest.TestCase):
    def test_ticket_skills_are_inlined(self):
        w = Path(tempfile.mkdtemp())
        d = w / ".claude" / "skills" / "go-test"; d.mkdir(parents=True)
        (d / "SKILL.md").write_text("---\nname: go-test\n---\nRun go test ./... before you finish.\n", encoding="utf-8")
        p = CA.build_prompt(w, "t", "coder", "coder", "do the ticket", "", w, skills=["go-test", "missing"])
        self.assertIn("## Skill: go-test", p); self.assertIn("Run go test ./...", p); self.assertIn("there is no Skill tool here", p)
        self.assertNotIn("missing", p)
        self.assertLess(p.index("## Skill: go-test"), p.index("do the ticket"))
        self.assertNotIn("# Skills for this ticket", CA.build_prompt(w, "t", "coder", "coder", "do the ticket", "", w))

    def test_capped(self):
        w = Path(tempfile.mkdtemp())
        for n in ("a", "b", "c", "d"):
            d = w / ".claude" / "skills" / n; d.mkdir(parents=True)
            (d / "SKILL.md").write_text("x" * 20000, encoding="utf-8")
        t = CA.skills_text(w, ["a", "b", "c", "d"])
        self.assertLessEqual(len(t), 24000 + 400); self.assertIn("(cut)", t); self.assertNotIn("## Skill: d", t)

    def test_stage_passes_the_roles_skills(self):
        from agentickit import native
        src = inspect.getsource(native.NativeRunner._stage_session)
        self.assertIn("skills=_skn", src); self.assertIn("_skf(_ticket_block(self.workdir, ticket_id)", src)


class Rework(unittest.TestCase):
    def test_a_foreign_session_is_not_resumed(self):
        from agentickit import native
        src = inspect.getsource(native.NativeRunner._stage_session)
        self.assertIn("_made == _mine", src)
        self.assertIn("The earlier session can't be resumed here", src)
        self.assertIn("## Where the last session ended", src)
        self.assertLess(src.index("resume_sid = \"\"\n        if _cli:"), src.index("cmd += [\"--resume\", resume_sid]"))
        self.assertIn("self._sid_tool[sid] = (_cli or {}).get(\"tool\") or \"claude\"", src)


class Docs(unittest.TestCase):
    @unittest.skipIf(__import__("agentickit.edition", fromlist=["NAME"]).NAME == "share", "the shared build has its own README")   # v0.84.1
    def test_docs_match_the_code(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("reads the tool's shell commands as they stream and stops the stage on a firewall hit; review lenses run read-only.", readme)
        self.assertIn("Requests from other websites are refused", readme)
        self.assertIn("the allow-list in hold mode refuse a stage on these tools", readme)
        self.assertNotIn("and the small summary helpers.", (ROOT / "PREVIEW.md").read_text(encoding="utf-8"))
        self.assertIn("starts again after the reset", (ROOT / "GUIDE.html").read_text(encoding="utf-8"))


class ConfigComments(unittest.TestCase):
    def test_a_one_line_edit_keeps_the_comment_after_it(self):
        from agentickit.config_file import load_config, set_values
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir(); p = w / ".agentickit" / "config.yaml"
        p.write_text("# my project\ngit:\n  merge_mode: agent   # agent | kit\n  note: \"a # not a comment\"\n"
                     "worktree:\n  per_ticket: true  # one each\n", encoding="utf-8")
        set_values(w, {"git.merge_mode": "kit", "worktree.per_ticket": False, "git.note": "x"})
        t = p.read_text(encoding="utf-8")
        for c in ("# my project", "# agent | kit", "# one each"):
            self.assertIn(c, t)
        self.assertNotIn("not a comment", t)
        c = load_config(w)
        self.assertEqual((c["git"]["merge_mode"], c["git"]["note"], c["worktree"]["per_ticket"]), ("kit", "x", False))


if __name__ == "__main__":
    unittest.main()
