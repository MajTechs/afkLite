"""v0.80.5 (audit R7, first part): config that can't vanish, ids that aren't reused, the right daemon, no module needed."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _support import tempdir
from test_autocontinue_park import Fleet

from agentickit import backlog as B
from agentickit.config_file import config_problem, load_config, set_values


def _w(cfg=""):
    w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


class Config(unittest.TestCase):
    def test_a_typo_keeps_the_last_good_version(self):
        w = _w("git:\n  merge_mode: kit\nbudget:\n  enabled: true\n")
        self.assertEqual(load_config(w)["git"]["merge_mode"], "kit"); self.assertEqual(config_problem(w), "")
        (w / ".agentickit" / "config.yaml").write_text("git:\n  merge_mode: kit\n budget: [oops\n", encoding="utf-8")
        c = load_config(w)
        self.assertEqual((c["git"]["merge_mode"], c["budget"]["enabled"]), ("kit", True))     # not back to defaults
        self.assertIn("last good version is in use", config_problem(w))
        (w / ".agentickit" / "config.yaml").write_text("git:\n  merge_mode: agent\n", encoding="utf-8")
        self.assertEqual(load_config(w)["git"]["merge_mode"], "agent"); self.assertEqual(config_problem(w), "")

    def test_no_good_version_says_defaults(self):
        w = _w("- just\n- a list\n")
        load_config(w)
        self.assertIn("defaults are in use", config_problem(w))

    def test_writes_are_atomic(self):
        import inspect
        from agentickit import config_file
        src = inspect.getsource(config_file)
        self.assertNotIn('p.write_text(new_text, encoding="utf-8")', src); self.assertGreaterEqual(src.count("_atomic_write(p, "), 5)
        w = _w("# my comment\ngit:\n  merge_mode: kit\n")
        set_values(w, {"git.merge_mode": "agent"})
        t = (w / ".agentickit" / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("# my comment", t); self.assertEqual(load_config(w)["git"]["merge_mode"], "agent")
        self.assertEqual([p.name for p in (w / ".agentickit").glob("*.tmp")], [])


class TicketIds(unittest.TestCase):
    def test_a_deleted_tickets_id_is_not_given_again(self):
        w = Path(tempfile.mkdtemp()); p = w / "BACKLOG.md"
        p.write_text("## E1 — x\n- E1-T1 | todo | P1 | a\n", encoding="utf-8")
        bl = B.load_backlog(p); t2 = bl.add_ticket("second", epic="E1"); bl.save()
        self.assertEqual(t2, "E1-T2")
        p.write_text("## E1 — x\n- E1-T1 | todo | P1 | a\n", encoding="utf-8")       # E1-T2 deleted by hand
        bl = B.load_backlog(p); t3 = bl.add_ticket("third", epic="E1"); bl.save()
        self.assertEqual(t3, "E1-T3")
        bl = B.load_backlog(p); self.assertEqual(bl.add_ticket("other epic", epic="E2"), "E2-T1")


class ProjectDaemon(unittest.TestCase):
    def test_afk_talks_to_this_projects_daemon(self):
        from agentickit import cli, registry
        d = Path(tempfile.mkdtemp()).resolve(); sub = d / "src"; sub.mkdir()
        live = [{"port": 7777, "workdir": str(Path(tempfile.mkdtemp()).resolve())}, {"port": 7790, "workdir": str(d)}]
        old = os.getcwd()
        try:
            os.chdir(sub)
            with mock.patch.object(registry, "list_live", return_value=live), mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("AGENTICKIT_URL", None)
                self.assertEqual(cli._project_url(), "http://127.0.0.1:7790")
                os.environ["AGENTICKIT_URL"] = "http://127.0.0.1:7999/"
                self.assertEqual(cli._project_url(), "http://127.0.0.1:7999")
                os.environ.pop("AGENTICKIT_URL")
            with mock.patch.object(registry, "list_live", return_value=live[:1]):
                self.assertEqual(cli._project_url(), "http://127.0.0.1:7777")
        finally:
            os.chdir(old)


class NoModule(unittest.TestCase):
    def test_a_ticket_without_a_module_starts_when_it_has_its_own_folder(self):
        with tempdir() as d:
            f = Fleet(Path(d), ["A-1", "A-2"], {"A-1": "", "A-2": ""})
            f.tick()
            self.assertEqual(f.started, ["A-1"])
            with mock.patch.object(f.ac, "_own_folder", return_value=False):
                ok, why, _ = f.ac._eligible("A-2", f.cfg, f.ac.backlog_fn(), {"main": [], "small": []}, {})
            self.assertFalse(ok); self.assertIn("module", why)


if __name__ == "__main__":
    unittest.main()
