"""v0.74.2: fixes found by a second machine running the kit — `--model None`, effort on a gateway, unreadable event rows,
the kit merge's target branch — and switches for reports and the kit update."""
import json
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

from agentickit.config_file import effort_ok


def _w(cfg=""):
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


class NoneModel(unittest.TestCase):
    def test_gateway_resolve_never_returns_the_text_none(self):
        from agentickit.model_routing import resolve
        r = resolve(_w(), "standard", None, None, allow_custom=True)
        self.assertNotIn("None", [r["manager"], r.get("heavy"), *r["roles"].values()])
        self.assertNotIn("none", [str(x).lower() for x in r["roles"].values()])

    def test_stage_and_manager_refuse_a_provider_without_model(self):
        import inspect
        from agentickit import native
        src = inspect.getsource(native)
        self.assertIn("which has no model set", src)
        self.assertIn('if str(model or "").strip().lower() in ("none", "null")', src)
        self.assertIn("raise _RouteHold(_route_err)", src)


class Effort(unittest.TestCase):
    def test_rules(self):
        self.assertTrue(effort_ok(_w(), "sonnet"))
        gw = "models:\n  provider: litellm\n  base_url: http://127.0.0.1:4000\n  map: {sonnet: qwen3-coder, opus: anthropic/claude-opus-5-5}\n"
        w = _w(gw)
        self.assertFalse(effort_ok(w, "sonnet")); self.assertTrue(effort_ok(w, "opus")); self.assertTrue(effort_ok(w, "@heavy"))
        self.assertFalse(effort_ok(w, "qwen3-coder"))
        self.assertTrue(effort_ok(_w(gw + "  compat: {effort: pass}\n"), "sonnet"))
        self.assertFalse(effort_ok(_w(gw + "  compat: {effort: drop}\n"), "opus"))
        self.assertTrue(effort_ok(_w("models:\n  provider: bedrock\n"), "sonnet"))


class Events(unittest.TestCase):
    def test_unknown_type_rows_are_skipped(self):
        from agentickit.events import EventLog
        from agentickit.models import Event, EventType
        d = Path(tempfile.mkdtemp()) / "events.db"
        log = EventLog(d)
        log.append(Event(task_id="t1", type=EventType.agent_thought, data={"text": "ok"}))
        c = sqlite3.connect(str(d))
        cols = [r[1] for r in c.execute("PRAGMA table_info(events)")]
        vals = {"ts": "2026-01-01T00:00:00+00:00", "task_id": "t1", "agent": "x", "type": "oldkit.legacy_thing", "data": "{}"}
        c.execute(f"INSERT INTO events ({','.join(k for k in vals if k in cols)}) VALUES ({','.join('?' for k in vals if k in cols)})",
                  [v for k, v in vals.items() if k in cols])
        c.execute(f"INSERT INTO events ({','.join(k for k in vals if k in cols)}) VALUES ({','.join('?' for k in vals if k in cols)})",
                  [("not json" if k == "data" else ("agent.thought" if k == "type" else v)) for k, v in vals.items() if k in cols])
        c.commit(); c.close()
        evs = log.list_events()
        self.assertEqual([e.data.get("text") for e in evs], ["ok"])
        self.assertEqual(len(log.list_events_of_type(["oldkit.legacy_thing", "agent.thought"])), 1)


def _git(d, *a):
    return subprocess.run(["git", *a], cwd=d, capture_output=True, text=True)


class MergeTarget(unittest.TestCase):
    def _repo(self, branches=("main",)):
        d = tempfile.mkdtemp()
        _git(d, "init", "-q", "-b", branches[0]); _git(d, "config", "user.email", "t@t"); _git(d, "config", "user.name", "t")
        Path(d, "a.txt").write_text("a"); _git(d, "add", "."); _git(d, "commit", "-qm", "a")
        for b in branches[1:]:
            _git(d, "branch", b)
        return d

    def test_default_branch(self):
        from agentickit.merges import default_branch, integration_of
        self.assertEqual(default_branch(self._repo(("main", "dev"))), "main")
        self.assertEqual(default_branch(self._repo(("master",))), "master")
        self.assertEqual(default_branch(self._repo(("trunk",))), "")
        self.assertEqual(default_branch(self._repo(("main", "master"))), "")      # can't tell → nothing assumed
        self.assertEqual(integration_of({"integration_branch": "develop"}, self._repo()), "develop")

    def test_refused_when_checkout_moved(self):
        import inspect
        from agentickit import merges
        src = inspect.getsource(merges.MergeCoordinator)
        self.assertIn("not {into} — nothing was merged", src)


class Switches(unittest.TestCase):
    def test_reports_and_update_are_switchable(self):
        from agentickit.features import FEATURES, route_blocked
        ids = {f.id: f for f in FEATURES}
        self.assertEqual((ids["reports"].tier, ids["kit_update"].tier), ("core", "core"))
        w = _w("features:\n  reports: false\n  kit_update: false\n")
        self.assertEqual(route_blocked(w, "/api/reports/now"), "reports")
        self.assertEqual(route_blocked(w, "/api/kit/update"), "kit_update")
        self.assertEqual(route_blocked(_w(), "/api/reports"), "")

    def test_handoff_label_says_manager_only(self):
        from agentickit.settings_schema import field
        self.assertIn("Manager runs", field("context.handoff_pct")["label"])
        self.assertEqual(field("models.compat.effort")["choices"], ["auto", "pass", "drop"])


if __name__ == "__main__":
    unittest.main()
