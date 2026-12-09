"""v0.83.0 suppression guard: new suppressions and excuse comments in a branch's added lines → a merge-gate row."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentickit import ext, features
from agentickit.plugins.suppression_guard import services as S

from _support import git


def _diff(path, *lines):
    return f"+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{l}\n" for l in lines)


class Scan(unittest.TestCase):
    def test_suppressions_and_excuses_are_found(self):
        d = (_diff("src/a.py", "x = 1  # noqa: E501", "y = f()  # type: ignore", "z = 2  # temporary fix until v2")
             + _diff("web/b.ts", "// @ts-ignore", "const q = v as any;", "// eslint-disable-next-line no-console")
             + _diff("go/c.go", "x := 1 //nolint", "// TODO: handle nil"))
        kinds = [(h["path"], h["kind"]) for h in S.scan_diff(d)]
        self.assertEqual(kinds, [("src/a.py", "lint-off"), ("src/a.py", "type-off"), ("src/a.py", "excuse"),
                                 ("web/b.ts", "type-off"), ("web/b.ts", "type-off"), ("web/b.ts", "lint-off"),
                                 ("go/c.go", "lint-off"), ("go/c.go", "excuse")])
        self.assertEqual(S.scan_diff(_diff("src/a.py", "x = 1", "y = 2  # noqa"))[0]["line"], 2)

    def test_tests_docs_kit_folders_and_plain_code_are_not_flagged(self):
        d = (_diff("tests/test_a.py", "@pytest.mark.skip  # temporary") + _diff("README.md", "TODO: write docs")
             + _diff(".agentickit/x.json", "hack") + _diff("src/a.py", "def hackathon_score(): pass", "todo_list = []",
                                                            "message = 'for now'"))
        self.assertEqual(S.scan_diff(d), [])


class Gate(unittest.TestCase):
    def _repo(self, d, cfg=""):
        w = Path(d)
        git(w, "init", "-q", "-b", "main")
        git(w, "config", "user.email", "t@t"); git(w, "config", "user.name", "t")
        (w / ".agentickit").mkdir()
        (w / ".agentickit" / "config.yaml").write_text(cfg or "git:\n  merge_mode: kit\n", encoding="utf-8")
        (w / "a.py").write_text("x = 1\n", encoding="utf-8")
        git(w, "add", "-A"); git(w, "commit", "-qm", "base")
        git(w, "checkout", "-qb", "ticket/E1-T1")
        (w / "a.py").write_text("x = 1\ny = g()  # type: ignore\n", encoding="utf-8")
        git(w, "commit", "-qam", "change")
        git(w, "checkout", "-q", "main")
        return w

    def test_row_is_amber_by_default_and_red_when_blocking(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = self._repo(d)
            r = S.gate_row(w, w, "ticket/E1-T1")
            self.assertTrue(r["ok"]); self.assertTrue(r["warn"])
            self.assertIn("a.py:2 a type check switched off", r["detail"])
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = self._repo(d, "checks:\n  suppressions: block\n")
            self.assertFalse(S.gate_row(w, w, "ticket/E1-T1")["ok"])
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = self._repo(d, "checks:\n  suppressions: off\n")
            self.assertIsNone(S.gate_row(w, w, "ticket/E1-T1"))

    def test_service_is_registered_and_the_feature_switch_turns_it_off(self):
        self.assertIn("suppression_guard", [f.id for f in features.FEATURES])
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = self._repo(d)
            ext.reset()
            self.assertIsNotNone(ext.call("suppress.gate_row", w, w, "ticket/E1-T1"))
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = self._repo(d, "features:\n  suppression_guard: off\n")
            ext.reset()
            self.assertIsNone(ext.call("suppress.gate_row", w, w, "ticket/E1-T1"))


if __name__ == "__main__":
    unittest.main()
