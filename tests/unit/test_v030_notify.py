"""v0.30 notifications: event → message, settings, dedupe, per-platform commands."""
import tempfile
import unittest
from pathlib import Path

from agentickit import notify as NT


def _wd(cfg: str = ""):
    d = tempfile.mkdtemp()
    w = Path(d)
    (w / ".agentickit").mkdir()
    if cfg:
        (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


class Messages(unittest.TestCase):
    def test_question_gate_stuck_failed(self):
        self.assertEqual(NT.message("needs_human.raised", {"ticket": "E2-T2", "question": "retry on 5xx?"})[:3], ("question", "E2-T2", "E2-T2 needs you"))
        self.assertEqual(NT.message("handoff.requested", {"mode": "gate", "ticket": "E3-T2"})[0], "gate")
        self.assertIsNone(NT.message("handoff.requested", {"mode": "subagent"}))
        self.assertEqual(NT.message("run.stuck", {"reason": "same edit 5x"}, "t1", lambda t: "E3-T4: bulk edit")[2], "E3-T4: bulk edit is stuck")
        self.assertIsNone(NT.message("run.stuck", {"mode": "warn"}))
        self.assertEqual(NT.message("task.failed", {"error": "boom"})[3], "boom")

    def test_noise_is_skipped(self):
        self.assertIsNone(NT.message("plan.alert", {"level": "resumed"}))
        self.assertEqual(NT.message("plan.alert", {"level": "alert", "window": "7 day", "pct": 82})[0], "budget")
        self.assertIsNone(NT.message("agent.turn", {}))


class Settings(unittest.TestCase):
    def test_defaults_and_overrides(self):
        s = NT.settings(_wd())
        self.assertTrue(s["desktop"] and s["browser"])
        self.assertEqual(set(s["events"]), set(NT.EVENTS))
        s = NT.settings(_wd("notify:\n  desktop: false\n  events: question, gate, nonsense\n"))
        self.assertFalse(s["desktop"])
        self.assertEqual(s["events"], ["question", "gate"])


class NotifierRules(unittest.TestCase):
    def test_dedupe_and_filters(self):
        sent, now = [], [0.0]
        n = NT.Notifier(_wd("notify:\n  events: [question]\n  dedupe_s: 60\n"), send=lambda t, b, u: sent.append(t) or True, clock=lambda: now[0])
        self.assertTrue(n.handle("needs_human.raised", {"ticket": "E1", "question": "q"}))
        self.assertFalse(n.handle("needs_human.raised", {"ticket": "E1", "question": "q"}))   # same within 60 s
        self.assertFalse(n.handle("run.stuck", {"ticket": "E1"}))                              # not in events
        now[0] = 61.0
        self.assertTrue(n.handle("needs_human.raised", {"ticket": "E1", "question": "q"}))
        self.assertEqual(len(sent), 2)

    def test_desktop_off_sends_nothing(self):
        n = NT.Notifier(_wd("notify:\n  desktop: false\n"), send=lambda *a: self.fail("sent"))
        self.assertFalse(n.handle("task.failed", {"error": "x"}))


class Commands(unittest.TestCase):
    def test_text_is_data_never_code(self):
        evil = "'; rm -rf / #\" $(x)"
        argv, env = NT.desktop_argv("t", evil, "http://127.0.0.1:7777/", system="Windows", which=lambda x: "C:/ps.exe")
        self.assertNotIn(evil, " ".join(argv)); self.assertEqual(env["AFK_NB"], evil)
        argv, env = NT.desktop_argv("t", evil, system="Darwin", which=lambda x: "/usr/bin/osascript")
        self.assertEqual(argv[-1], evil); self.assertEqual(env, {})
        argv, _ = NT.desktop_argv("t", evil, system="Linux", which=lambda x: "/usr/bin/notify-send")
        self.assertEqual(argv[-1], evil)
        self.assertIsNone(NT.desktop_argv("t", "b", system="Linux", which=lambda x: None))


if __name__ == "__main__":
    unittest.main()
