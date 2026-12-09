"""v0.80.21 (audit: other agent tools — caps, role limits, briefs, reviews get the diff, records; connect panel)."""
from __future__ import annotations

import inspect
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from _support import commit, git, init_repo, write

from agentickit import cliagents as C
from agentickit import native



def _full(p: str) -> str:
    """On Windows a tool started through a .cmd shim gets its brief as a file (to_file); read it back."""
    import re as _re
    m = _re.search(r"are in the file (.+?\.md)\. Read", p)
    return Path(m.group(1)).read_text(encoding="utf-8") if m else p

class Caps(unittest.TestCase):
    def test_a_tool_stage_has_the_turn_cap_a_claude_stage_has(self):
        src = inspect.getsource(native.NativeRunner._stage_session)
        self.assertIn("passed its turn cap", src); self.assertIn("_tturns > int(max_turns)", src)

    def test_daily_stage_cap_marks_the_tool_limited_until_midnight(self):
        w = Path(tempfile.mkdtemp())
        write(w / ".agentickit" / "config.yaml", "cli_agents:\n  daily_stages:\n    cursor: 2\n")
        with mock.patch.dict("os.environ", {"AGENTICKIT_LIMITS_FILE": str(w / "lim.json")}):
            self.assertEqual(C.count_stage(w, "cursor"), (1, 2)); self.assertIsNone(C.limited(w, "cursor"))
            self.assertEqual(C.count_stage(w, "cursor"), (2, 2))
            lim = C.limited(w, "cursor")
            self.assertIn("daily cap of 2", lim["why"]); self.assertLess(lim["until"], time.time() + 24 * 3600 + 5)
            self.assertEqual(C.count_stage(w, "gemini"), (1, 0))      # no cap for gemini


class RoleLimits(unittest.TestCase):
    def test_qa_on_a_tool_cannot_change_the_code_and_the_web_is_the_researchers(self):
        src = inspect.getsource(native.NativeRunner._stage_session)
        self.assertIn('if _cli and role == "qa"', src); self.assertIn('_run_git(cwd, "checkout", "HEAD", "--", *_new[:200])', src)
        self.assertIn('role != "researcher"', src)


class Briefs(unittest.TestCase):
    def test_claude_only_lines_are_dropped_and_role_preloads_inlined(self):
        self.assertEqual(C.strip_claude_only("a\nUse the Skill tool to load it\nb\nsearch with brain_search\nmcp__unity__x ok"),
                         "a\nb\nmcp__unity__x ok")
        w = Path(tempfile.mkdtemp())
        write(w / ".claude" / "agents" / "coder.md", "---\nname: coder\nskills:\n  - build-test\n  - py-style\n---\nWrite code.\nUse the Skill tool for x.\n")
        write(w / ".claude" / "skills" / "build-test" / "SKILL.md", "---\nname: build-test\n---\nRun tools/test.ps1\n")
        self.assertEqual(C.role_preloads(w, "coder"), ["build-test", "py-style"])
        with mock.patch.object(C, "ARGV_PROMPT_MAX", 10 ** 6):
            p = _full(C.build_prompt(w, "t", "coder", "coder", "do T-1", "cursor", w))
        self.assertIn("Run tools/test.ps1", p); self.assertIn("Write code.", p); self.assertNotIn("Skill tool for x", p)


class ReviewsGetTheDiff(unittest.TestCase):
    def test_a_review_on_a_tool_gets_the_range_it_names(self):
        r = init_repo(Path(tempfile.mkdtemp()) / "r", "main")
        a = git(r, "rev-parse", "HEAD")
        b = commit(r, "fix", {"app.py": "print('fixed')\n"})
        with mock.patch.object(C, "ARGV_PROMPT_MAX", 10 ** 6):
            p = _full(C.build_prompt(r, "t", "reviewer", "reviewer", f"RE-REVIEW: check the fix {a[:7]}..{b[:7]} only", "cursor", r))
            q = C.build_prompt(r, "t", "coder", "coder", f"see {a[:7]}..{b[:7]}", "cursor", r)
        self.assertIn("print('fixed')", p); self.assertIn("The diff you review", p)
        self.assertNotIn("The diff you review", q)                      # writers fetch it themselves
        self.assertEqual(C.inline_diff(r, "no range here"), "")


class Records(unittest.TestCase):
    def test_copilot_counts_its_tokens_once(self):
        t = C.Translator("copilot", "")
        t.feed({"type": "assistant.message", "data": {"content": "x" * 400, "outputTokens": 30}})
        self.assertEqual(t.usage()["output_tokens"], 30)

    def test_gemini_keeps_its_last_text_when_the_stream_ends_early(self):
        t = C.Translator("gemini", "")
        t.feed({"type": "message", "role": "assistant", "content": "the answer is ", "delta": True})
        t.feed({"type": "message", "role": "assistant", "content": "42", "delta": True})
        self.assertEqual(t.result()["result"], "the answer is 42")


class ConnectPanel(unittest.TestCase):
    def test_check_again_really_checks_and_the_mac_terminal_opens(self):
        C._WORKS["/x/tool"] = (time.time(), True)
        with mock.patch.object(C, "find_bin", return_value=""):
            C.status(None, fresh=True)
        self.assertNotIn("/x/tool", C._WORKS)
        with mock.patch.object(C._sys, "platform", "darwin"), mock.patch.object(C, "find_bin", return_value="/opt/my tools/gemini"):
            cmd = C.terminal_command("gemini")
        self.assertEqual(cmd[2], 'tell application "Terminal" to do script "\\"/opt/my tools/gemini\\""')

    def test_dashboard_bits(self):
        html = (Path(C.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("+ plan · est.", html); self.assertEqual(html.count("if (!CA.dirty) CA.draft = null"), 2)
        self.assertIn("word-break:break-all", html)


if __name__ == "__main__":
    unittest.main()
