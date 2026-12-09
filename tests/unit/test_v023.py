"""v0.23 features: pricing from models.json, Haiku fallback, digest cap, package trim, agents sync,
merge-toast verdict, standing-rules pointer."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agentickit import agents_sync as AS
from agentickit import librarian as L
from agentickit import model_routing as MR
from agentickit import slices as S
from agentickit import summaries as SM


def _td():
    return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)


class Pricing(unittest.TestCase):
    def tearDown(self):
        MR.set_pricing_source(None)

    def test_rows_are_right_for_current_models(self):
        self.assertEqual(MR.price_row("claude-sonnet-5-5")["cache_read"], 0.10)
        self.assertEqual(MR.price_row("claude-haiku-5-5")["in"], 0.10)
        self.assertEqual(MR.price_row("claude-fable-5-1")["cache_read"], 0.25)
        self.assertEqual(MR.price_row("claude-opus-4-8")["in"], 5.0)
        self.assertEqual(MR.price_row("claude-opus-5-5")["in"], 4.0)
        self.assertEqual(MR.price_row("some-local-model")["in"], 2.0)   # fallback

    def test_1h_writes_cost_more_and_haiku_tier(self):
        five = MR.turn_cost("claude-sonnet-5-5", cw=1_000_000, c5m=1_000_000)
        hour = MR.turn_cost("claude-sonnet-5-5", cw=1_000_000, c1h=1_000_000)
        self.assertAlmostEqual(five, 2.50); self.assertAlmostEqual(hour, 4.0)
        small = MR.turn_cost("claude-haiku-5-5", inp=50_000, out=1000)
        big = MR.turn_cost("claude-haiku-5-5", inp=150_000, out=1000)
        self.assertAlmostEqual(small, (50_000 * 0.10 + 1000 * 0.50) / 1e6)
        self.assertAlmostEqual(big, (150_000 * 0.10 + 1000 * 0.50) * 5 / 1e6)   # whole request ×5 over 100k

    def test_project_models_json_overrides_live(self):
        with _td() as d:
            w = Path(d); p = MR.table_path(w); p.parent.mkdir(parents=True)
            t = json.loads(json.dumps(MR.DEFAULT_TABLE))
            t["pricing"].insert(0, {"match": "my-local", "in": 0.0, "out": 0.0, "cache_read": 0.0,
                                    "cache_write_5m": 0.0, "cache_write_1h": 0.0, "window": 32000})
            p.write_text(json.dumps(t))
            MR.set_pricing_source(w)
            from agentickit.native import _price_for
            self.assertEqual(_price_for("my-local-7b"), ((0.0, 0.0, 0.0, 0.0), 32000))
            self.assertEqual(MR.turn_cost("my-local-7b", inp=10_000, out=10_000), 0.0)


class HaikuFallback(unittest.TestCase):
    def test_pick_model_falls_back_only_when_asked(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGENTICKIT_FAKE_OLLAMA", None)
            with mock.patch.object(SM, "models", return_value=[]), \
                 mock.patch.object(SM.shutil, "which", return_value="/usr/bin/claude"):
                self.assertEqual(SM.pick_model("", "haiku"), SM.HAIKU)
                self.assertEqual(SM.pick_model("", "off"), "")
                self.assertEqual(SM.pick_model("", ""), "")
            with mock.patch.object(SM, "models", return_value=[{"name": "llama3.2:3b", "size": 1}]):
                self.assertEqual(SM.pick_model("", "haiku"), "llama3.2:3b")   # Ollama wins

    def test_haiku_call_is_toolless_and_outside_the_project(self):
        seen = {}
        class CP: stdout = json.dumps({"result": "editing app.py, tests next", "total_cost_usd": 0.001})
        def fake_run(argv, **kw):
            seen["argv"] = argv; seen["cwd"] = kw.get("cwd"); seen["env"] = kw.get("env"); return CP()
        with mock.patch.object(SM.shutil, "which", return_value="claude"), \
             mock.patch.object(SM.subprocess, "run", side_effect=fake_run), \
             mock.patch.dict(os.environ, {"CLAUDE_CODE_EFFORT_LEVEL": "max"}):
            out = SM.generate(SM.HAIKU, "x")
        self.assertEqual(out, "editing app.py, tests next")
        a = seen["argv"]
        self.assertIn("haiku", a); self.assertIn("--strict-mcp-config", a)
        self.assertEqual(a[a.index("--tools") + 1], "")
        self.assertEqual(a[a.index("--effort") + 1], "low")
        self.assertNotIn("CLAUDE_CODE_EFFORT_LEVEL", seen["env"])
        self.assertEqual(seen["cwd"], tempfile.gettempdir())


class LibrarianDigests(unittest.TestCase):
    def test_only_open_tickets_and_closed_ones_drop_off(self):
        with _td() as d:
            w = Path(d); runs = w / ".brain" / "runs"; runs.mkdir(parents=True)
            for t in ("E1-T1", "E1-T2", "E2-T1"):
                (runs / f"{t}.md").write_text(f"ledger {t}\nline\n")
            wiki = w / ".brain" / "wiki" / "system"; wiki.mkdir(parents=True)
            (wiki / "digests.md").write_text("# Run digests\n\n## OLD-T9\nold digest\n")
            log = mock.Mock(); log.max_event_id.return_value = 0; log.list_events.return_value = []
            with mock.patch.dict(os.environ, {"AGENTICKIT_FAKE_OLLAMA": "1"}), \
                 mock.patch.object(L, "recent_runs_page", return_value="x"), \
                 mock.patch.object(L, "decisions_page", return_value="x"):
                res = L.pass_once(w, log, 0, 0, open_ids={"E1-T2", "E2-T1"})
            page = (wiki / "digests.md").read_text()
            self.assertEqual(res["digests"], 2)
            self.assertIn("## E1-T2", page); self.assertIn("## E2-T1", page)
            self.assertNotIn("## E1-T1", page); self.assertNotIn("OLD-T9", page)

    def test_open_ticket_ids_keeps_slices_of_open_epics(self):
        with _td() as d:
            b = Path(d) / "BACKLOG.md"
            b.write_text("# Backlog\n\n## E1 — epic\n- E1-T1 | done | P1 | a | deps: -\n"
                         "- E1-T2 | todo | P1 | b | deps: -\n- E1-T3 | done | P1 | c | deps: -\n", encoding="utf-8")
            ids = L.open_ticket_ids(b)
            self.assertIsNotNone(ids)
            self.assertIn("E1-T2", ids)
            self.assertNotIn("E1-T1", ids) if "E1" not in ids else None


class PackageTrim(unittest.TestCase):
    def test_tail_survives_a_huge_head(self):
        head = ["## Your ticket", "T1 | todo"] + [f"  - E1-T{i} | todo | slice {i} " + "x" * 200 for i in range(80)]
        head[5] = head[5] + " <- you"
        tsum = len(head); head.append("task summary " + "y" * 9000)
        tail = ["## Resume (handoff 1/3): ran out", "NEXT: finish x", "## Decisions", "- Q: a\n  A: b",
                "## Merge mode: kit", "## Security: REQUIRED"]
        text = S._fit_package(head + tail, len(head), (2, 82), tsum)
        self.assertLessEqual(len(text), S.TICKET_PACKAGE_CAP + 200)
        for ln in tail:
            self.assertIn(ln, text)
        self.assertIn("<- you", text)
        self.assertIn("sibling slices omitted", text)

    def test_small_package_untouched(self):
        out = ["a", "b", "c"]
        self.assertEqual(S._fit_package(out, 2, None, None), "a\nb\nc")


class AgentsSync(unittest.TestCase):
    def _tpl(self, root: Path) -> Path:
        (root / "agents").mkdir(parents=True)
        (root / "agents" / "coder.md").write_text("NEW CODER\n")
        (root / "agents" / "qa.md").write_text("NEW QA\n")
        (root / "agents" / "researcher.md").write_text("NEW RESEARCHER\n")
        return root

    def test_replaces_unedited_keeps_edited_adds_missing(self):
        with _td() as d:
            w = Path(d) / "proj"; tpl = self._tpl(Path(d) / "tpl")
            ag = w / ".claude" / "agents"; ag.mkdir(parents=True)
            (ag / "coder.md").write_text("OLD")
            (ag / "qa.md").write_text("MY EDITS")
            with mock.patch.dict(AS.KNOWN, {"coder.md": {AS.digest(b"OLD")}, "qa.md": {"0" * 16}}):
                rows = {r["name"]: r["action"] for r in AS.sync(w, templates=tpl)}
            self.assertEqual(rows, {"coder.md": "update", "qa.md": "customized", "researcher.md": "add"})
            self.assertEqual((ag / "coder.md").read_text(), "NEW CODER\n")
            self.assertEqual((ag / "qa.md").read_text(), "MY EDITS")
            self.assertEqual((ag / "qa.md.agentickit-new").read_text(), "NEW QA\n")
            self.assertEqual((ag / "researcher.md").read_text(), "NEW RESEARCHER\n")
            again = {r["name"]: r["action"] for r in AS.plan(w, templates=tpl)}
            self.assertEqual(again["coder.md"], "current")

    def test_dry_run_writes_nothing(self):
        with _td() as d:
            w = Path(d) / "proj"; tpl = self._tpl(Path(d) / "tpl")
            AS.sync(w, dry_run=True, templates=tpl)
            self.assertFalse((w / ".claude").exists())

    def test_crlf_copy_of_a_known_template_counts_as_unedited(self):
        self.assertEqual(AS.digest(b"a\r\nb\r\n"), AS.digest(b"a\nb"))


class StandingRulesPointer(unittest.TestCase):
    def test_rules_are_pointed_to_not_pasted(self):
        from agentickit.autocontinue import AutoContinue
        with _td() as d:
            w = Path(d); (w / ".brain").mkdir()
            (w / ".brain" / "auto-brief.md").write_text("RULE " * 5000, encoding="utf-8")
            (w / ".brain" / "briefs").mkdir(); (w / ".brain" / "briefs" / "E1-T1.md").write_text("NOTE")
            ac = AutoContinue.__new__(AutoContinue); ac.workdir = w
            out = ac._briefs("E1-T1", {"brief_rules": ".brain/auto-brief.md", "brief_dir": ".brain/briefs"})
            self.assertIn(".brain/auto-brief.md", out)
            self.assertNotIn("RULE RULE", out)
            self.assertNotIn("NOTE", out)   # the ticket package carries the brief, once


if __name__ == "__main__":
    unittest.main()


class MissingAgents(unittest.TestCase):
    def test_old_project_keeps_web_on_the_coder(self):
        with _td() as d, mock.patch.object(Path, "home", return_value=Path(d) / "home"):
            w = Path(d) / "p"; (w / ".claude" / "agents").mkdir(parents=True)
            r = MR.resolve(w, "standard")
            self.assertIn("researcher", r["roles"])
            MR.drop_missing_agents(w, r)
            self.assertNotIn("researcher", r["roles"])
            self.assertIn("agents sync", " ".join(r["warnings"]))
            self.assertNotIn("NO web tools", MR.prompt_block(r))
            (w / ".claude" / "agents" / "researcher.md").write_text("x")
            r2 = MR.drop_missing_agents(w, MR.resolve(w, "standard"))
            self.assertIn("researcher", r2["roles"])
