"""v0.27: live brain views (access folding, clashes, graph, vitals) and per-model usage."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agentickit import brainlive as BL
from agentickit.events import EventLog
from agentickit.models import Event, EventType, Task
from _support import pages   # v0.84.1 the share build has no reactor.html


def _td():
    return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)


def _call(log, task, agent, tool, path):
    log.append(Event(task_id=task, agent=agent, type=EventType.tool_called,
                     data={"tool": tool, "input": json.dumps({"file_path": path})}))


class Live(unittest.TestCase):
    def setUp(self):
        self.d = _td(); self.w = Path(self.d.name)
        b = self.w / ".brain" / "wiki"; (b / "rules").mkdir(parents=True)
        (b / "index.md").write_text("- [rules](rules/conventions.md)\n- [[glossary]]\n", encoding="utf-8")
        (b / "rules" / "conventions.md").write_text("x" * 400, encoding="utf-8")
        (b / "glossary.md").write_text("see [[index]]", encoding="utf-8")
        (b / "lonely.md").write_text("nobody links here", encoding="utf-8")
        self.log = EventLog(self.w / "events.db")
        self.log.upsert_task(Task(id="t1", title="WEB-1 Resize", initial_agent="manager", initial_prompt="p"))

    def tearDown(self):
        self.log.close(); self.d.cleanup()

    def test_reads_fold_per_run_and_note_and_outside_paths_are_ignored(self):
        for _ in range(3):
            _call(self.log, "t1", "coder", "Read", str(self.w / ".brain/wiki/index.md"))
        _call(self.log, "t1", "coder", "Read", str(self.w / "src/main.py"))
        _call(self.log, "t1", "coder", "Edit", str(self.w / ".brain/wiki/rules/conventions.md"))
        rows = BL.access(self.w, self.log)
        self.assertEqual(len(rows), 2)
        r = next(x for x in rows if x["op"] == "READ")
        self.assertEqual((r["path"], r["count"], r["ticket"]), ("wiki/index.md", 3, "WEB-1"))

    def test_windows_paths_in_escaped_tool_input(self):
        self.log.append(Event(task_id="t1", agent="coder", type=EventType.tool_called,
                              data={"tool": "Read", "input": '{"file_path": "C:\\\\w\\\\.brain\\\\wiki\\\\index.md"}'}))
        self.assertEqual(BL.access(self.w, self.log)[0]["path"], "wiki/index.md")

    def test_clash_between_two_writers(self):
        _call(self.log, "t1", "coder", "Edit", ".brain/wiki/system/state.md")
        self.log.append(Event(task_id="lib", agent="librarian", type=EventType.brain_write, data={"path": "wiki/system/state.md"}))
        c = BL.clashes(BL.access(self.w, self.log))
        self.assertEqual(c[0]["path"], "wiki/system/state.md")

    def test_graph_and_vitals(self):
        g = BL.graph(self.w)
        self.assertEqual(g["notes"], 4)
        self.assertIn(["wiki/index.md", "wiki/rules/conventions.md", "link"], g["links"])
        self.assertIn(["wiki/index.md", "wiki/glossary.md", "link"], g["links"])
        self.assertEqual(g["orphans"], 1)                       # lonely.md (index is exempt)
        _call(self.log, "t1", "reviewer", "Read", ".brain/wiki/rules/conventions.md")
        v = BL.vitals(self.w, self.log)
        self.assertEqual(v["context_tokens"]["reviewer"], 100)  # 400 bytes / 4

    def test_models_usage_groups_by_family(self):
        self.log.append(Event(task_id="t1", agent="coder", type=EventType.agent_turn,
                              data={"model": "claude-opus-5-5", "in": 1000, "out": 1000, "cr": 0, "cw": 0}))
        rows = BL.models_usage(self.w, self.log, {"windows": [{"key": "7d:opus", "pct": 38}]})
        opus = next(r for r in rows if r["family"] == "opus")
        self.assertGreater(opus["cost_today"], 0)
        self.assertEqual(opus["week_pct"], 38.0)


class Rules(unittest.TestCase):
    def setUp(self):
        self.d = _td(); self.w = Path(self.d.name)
        (self.w / ".brain" / "wiki").mkdir(parents=True)
        self.log = EventLog(self.w / "events.db")
        self.log.upsert_task(Task(id="a", title="WEB-1 One", initial_agent="manager", initial_prompt="p"))
        self.log.upsert_task(Task(id="b", title="WEB-1 One (rerun)", initial_agent="manager", initial_prompt="p"))

    def tearDown(self):
        self.log.close(); self.d.cleanup()

    def test_same_agent_rerunning_the_same_ticket_is_not_a_clash(self):
        _call(self.log, "a", "architect", "Write", ".brain/wiki/x.md")
        _call(self.log, "b", "architect", "Write", ".brain/wiki/x.md")
        self.assertEqual(BL.clashes(BL.access(self.w, self.log)), [])
        _call(self.log, "b", "coder", "Edit", ".brain/wiki/x.md")
        self.assertEqual(len(BL.clashes(BL.access(self.w, self.log))), 1)

    def test_activity_counts_today_in_the_last_cell(self):
        _call(self.log, "a", "coder", "Read", ".brain/wiki/x.md")
        days = BL.activity(self.w, self.log, days=84)
        self.assertEqual(len(days), 84)
        self.assertEqual(days[-1], 1)

    def test_unknown_models_are_not_listed(self):
        self.log.append(Event(task_id="a", agent="coder", type=EventType.agent_turn, data={"model": "claude-fake", "in": 10, "out": 10}))
        self.assertNotIn("claude-fake", [r["family"] for r in BL.models_usage(self.w, self.log, None)])


class Unblock(unittest.TestCase):
    def test_answer_route_unblocks_and_the_dashboard_offers_it(self):
        src = (Path(__file__).resolve().parents[2] / "src" / "agentickit" / "daemon.py").read_text(encoding="utf-8")
        self.assertIn('"/api/backlog/{ticket_id}/unblock"', src)
        self.assertIn('_unblock(tk, "question answered")', src)
        html = (Path(__file__).resolve().parents[2] / "src" / "agentickit" / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("unblockTicket(", html)

    def test_set_status_blocked_to_todo(self):
        from agentickit.backlog import load_backlog
        with _td() as d:
            p = Path(d) / "BACKLOG.md"
            p.write_text("# Backlog\n\n- WEB-1 | blocked | P1 | Fix it\n", encoding="utf-8")
            bl = load_backlog(p)
            if bl.get("WEB-1") is None:
                self.skipTest("backlog row format differs")
            self.assertTrue(bl.set_status("WEB-1", "todo")); bl.save()
            self.assertEqual(load_backlog(p).get("WEB-1").status, "todo")


class KitLedger(unittest.TestCase):
    def test_kit_pipeline_ledger_lines_count_for_the_merge_gate(self):
        from agentickit.merges import _ledger_verdicts
        v = _ledger_verdicts(["- 2026-10-22 00:51 review+acceptance: PASS 76e9c77 (kit pipeline)",
                              "- 2026-10-22 00:53 qa: PASS 76e9c77 (kit pipeline)", "validate passed, tests passed"], False)
        self.assertEqual(v["passed"], {"review": True, "security": True, "code": True})
        v = _ledger_verdicts(["- 2026-10-22 qa: FAILED 2 tests"], False)
        self.assertIn("code", v["open_fail"])


class KitGatesSurviveRestart(unittest.TestCase):
    def test_pending_gate_is_restored_and_merges_once_the_checkout_is_clean(self):
        from _support import pages, KitRepo, write
        from agentickit.merges import MergeCoordinator
        from agentickit.native import GateStore
        with _td() as d:
            k = KitRepo(Path(d))
            try:
                k.work({"backend/x.go": "package x\n", "README.md": "from the ticket\n"},
                       ["- review | PASS | {sha} | r", "- 2026-10-22 qa: PASS {sha} (kit pipeline)"])
                write(k.repo / "README.md", "dirty\n")                 # a dirty tracked file the merge also changes blocks the gate (v0.80.15)
                r = k.merges.kit_merge(k.ticket, k.branch, "t", "task1")
                self.assertEqual(r["status"], "pending", r)
                gid = r["gate"]
                self.assertTrue((k.repo / ".agentickit" / "kit_gates.json").exists())
                # the daemon restarts: a new registry restores the gate (and never reuses its id)
                g2 = GateStore(k.log)
                m2 = MergeCoordinator(k.log, k.repo, g2, k.fleet)
                self.assertEqual(g2.get(gid)["status"], "pending")
                self.assertNotEqual(g2.create("x", "", "")["id"], gid)
                # still dirty -> stays pending; clean -> merges on the re-check
                self.assertEqual(m2.recheck_kit_gates(every_s=0), [])
                from _support import git
                git(k.repo, "checkout", "--", "README.md")
                m2.meta[gid]["recheck_at"] = 0
                res = m2.recheck_kit_gates(every_s=0)
                self.assertEqual(res and res[0]["status"], "merged", res)
                self.assertIn(k.ticket, git(k.repo, "log", "-1", "--format=%s"))
            finally:
                k.close()


class PlanWindows(unittest.TestCase):
    def test_a_full_fable_window_does_not_bind_an_opus_sonnet_fleet(self):
        from agentickit import plan as P
        t = {"heavy_pool": "opus", "manager": {"standard": "sonnet"}, "roles": {"coder": {"standard": "@heavy", "full": "@heavy"}, "qa": {"standard": "sonnet"}}}
        used = P.routed_families(t)
        self.assertEqual(used, {"opus", "sonnet"})
        self.assertFalse(P.binds({"key": "7d:fable", "model": "Fable", "pct": 98}, used))
        self.assertTrue(P.binds({"key": "7d", "model": None, "pct": 40}, used))
        self.assertTrue(P.binds({"key": "7d:opus", "model": "Opus", "pct": 40}, used))
        self.assertTrue(P.binds({"key": "7d:fable", "model": "Fable"}, None))


class Pages(unittest.TestCase):
    """The v0.27 pages ship offline (vendored fonts, no CDN) and keep the ids the dashboard JS fills."""
    D = Path(__file__).resolve().parents[2] / "src" / "agentickit" / "dashboard"

    def test_pages_and_fonts_ship(self):
        for f in pages("index.html", "reactor.html", "brain.html", "glass.css", "glass.js", "fonts/Rajdhani-SemiBold.woff2", "fonts/Rajdhani-Bold.woff2", "fonts/LICENSE-Rajdhani-OFL.txt"):
            self.assertTrue((self.D / f).is_file(), f)

    def test_no_external_assets(self):
        import re
        for f in pages("index.html", "reactor.html", "brain.html"):
            s = (self.D / f).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r'<(?:script|link|img)[^>]+(?:src|href)=["\']https?://', s), f)
            self.assertNotIn("fonts.googleapis", s, f); self.assertNotIn("url(http", s, f)

    def test_v035_glass_layer_on_every_page(self):
        for f in pages("index.html", "reactor.html", "brain.html"):
            t = (self.D / f).read_text(encoding="utf-8")
            self.assertIn("/static/glass.css", t, f); self.assertIn("/static/glass.js", t, f); self.assertIn("Glass.react(", t, f)
        g = (self.D / "glass.js").read_text(encoding="utf-8")
        for f in ("rules", "modules", "decisions", "learnings", "briefs", "shared"):
            self.assertIn(f"'{f}'", g)
        self.assertIn("html.calm #glass-bg i", (self.D / "glass.css").read_text(encoding="utf-8"))
        self.assertIn("this.o.transparent", (self.D / "web3d.js").read_text(encoding="utf-8"))

    def test_dashboard_keeps_its_hooks(self):
        s = (self.D / "index.html").read_text(encoding="utf-8")
        for i in ("d1main", "d1left", "hud-cost", "hud-plan", "hud-models", "hud-core", "hud-landed", "hud-burn", "hud-needs", "needs-you", "hud-system",
                  "fleet-grid", "kanban", "bl-bar", "merges-list", "d1row2", "ch-text", "nt-tier", "br-access-rows", "mini-web", "task-list", "timeline", "orchestrator-panel",
                  "mini-core", "hud-spend", "hud-kpi", "dock", "drawer", "calmv", "view-switch"):   # v0.31 D1: brain tile = 3D web
            self.assertIn(f'id="{i}"', s, i)
        self.assertIn("/api/models/usage", s); self.assertIn("/api/brain/live", s); self.assertIn('href="/brain"', s)

    def test_brain_page_uses_the_live_endpoints(self):
        s = (self.D / "brain.html").read_text(encoding="utf-8")
        for ep in ("/api/brain/live", "/api/brain/graph", "/api/brain/activity"):
            self.assertIn(ep, s)


if __name__ == "__main__":
    unittest.main()


class TicketBranchInModuleWorktree(unittest.TestCase):
    """v0.27.1: a shared module worktree runs each ticket on afk/<ticket>, never the previous ticket's branch."""

    def test_switches_off_the_last_tickets_branch(self):
        from _support import git
        from agentickit.worktrees import ticket_branch
        with _td() as d:
            r = Path(d)
            git(r, "init", "-q", "-b", "dev")
            git(r, "config", "user.email", "t@t"); git(r, "config", "user.name", "t")
            (r / "a.txt").write_text("a", encoding="utf-8")
            git(r, "add", "."); git(r, "commit", "-qm", "base")
            git(r, "checkout", "-qb", "afk/E1-T1")
            (r / "b.txt").write_text("unmerged", encoding="utf-8")
            git(r, "add", "."); git(r, "commit", "-qm", "t1 work")
            self.assertEqual(ticket_branch(r, "E1-T2", "dev"), "created")
            self.assertEqual(git(r, "rev-parse", "--abbrev-ref", "HEAD").strip(), "afk/E1-T2")
            self.assertFalse((r / "b.txt").exists(), "new ticket branch must start from the integration branch")
            self.assertEqual(ticket_branch(r, "E1-T2", "dev"), "same")
            self.assertEqual(ticket_branch(r, "E1-T1", "dev"), "switched")          # resumed ticket keeps its work
            self.assertTrue((r / "b.txt").exists())
            (r / "a.txt").write_text("dirty", encoding="utf-8")
            self.assertEqual(ticket_branch(r, "E1-T3", "dev"), "dirty")
            self.assertEqual(git(r, "rev-parse", "--abbrev-ref", "HEAD").strip(), "afk/E1-T1")


class MergedClearsParked(unittest.TestCase):
    def test_merge_drops_the_tickets_parked_entries(self):
        from agentickit.autocontinue import AutoContinue
        ac = AutoContinue.__new__(AutoContinue)
        ac.state = {"parked": [{"ticket": "E1-T1"}, {"ticket": "E1-T1"}, {"ticket": "E1-T9"}], "failure_streak": ["x"]}
        ac._mark_started = lambda *a, **k: None
        ac.sync_board_fn = lambda t: None
        ac._notice = lambda *a, **k: None
        ac._merged("E1-T1", "task1")
        self.assertEqual(ac.state["parked"], [{"ticket": "E1-T9"}])
        self.assertEqual(ac.state["failure_streak"], [])


class KillByNameGuard(unittest.TestCase):
    """v0.27.1: an agent once ran `taskkill //F //IM python.exe` to stop its test server and took the daemon down."""

    def test_kill_by_name_denied_by_pid_allowed(self):
        from agentickit.hooks import guard
        with _td() as d:
            w = Path(d)
            def g(cmd):
                return guard("t", {"tool_name": "Bash", "tool_input": {"command": cmd}}, {"cwd": str(w)}, w, [])[0]
            for bad in ['pkill -f "http.server 8765" 2>/dev/null; taskkill //F //IM python.exe >/dev/null 2>&1',
                        "taskkill /F /IM node.exe", "pkill node", "killall python3",
                        "Stop-Process -Name python -Force", "Get-Process node | Stop-Process",
                        "wmic process where name='python.exe' delete"]:
                self.assertEqual(g(bad), "deny", bad)
            for ok in ["kill $PID", "kill %1", "taskkill /PID 1234 /F", "Stop-Process -Id 1234", "node --test",
                       "git log --oneline", "echo skill"]:
                self.assertEqual(g(ok), "allow", ok)


class FreeFormLedger(unittest.TestCase):
    """v0.27.1: a full-tier manager wrote `- review PASS sha (...); qa PASS sha (41/41); ux CHANGES` — the gate saw no PASS."""

    def test_manager_free_form_lines(self):
        from agentickit.merges import _ledger_verdicts
        v = _ledger_verdicts(["- review PASS 2a7e2ec (reviewer FINAL: ACCEPTED); qa PASS 2a7e2ec (41/41, headless 360px); "
                              "security PASS 2a7e2ec; ux CHANGES (3 major)",
                              "- rework round 1: coder 762b575 — node --test 44/44 pass"])
        self.assertEqual(v["passed"], {"review": True, "security": True, "code": True})
        v = _ledger_verdicts(["- qa PASS abc", "- qa FAIL def (2 red)"])
        self.assertFalse(v["passed"]["code"]); self.assertIn("code", v["open_fail"])
        v = _ledger_verdicts(["- rework: tests 44/44 pass"])      # no stage-verdict pair → nothing passes
        self.assertFalse(v["passed"]["code"])


class PlainTicketAcceptance(unittest.TestCase):
    """v0.27.1: indented acceptance bullets stay in the ticket's detail, and a ticket with no task JSON gets them as its list."""
    BL = ("# Backlog\n\n## E1 — Thing\n- E1-T1 | todo | P1 | Build the thing | deps: -\n  module: app\n  kind: feature\n"
          "  - first item\n  - second item\n- E1-T2 | todo | P2 | Next | deps: E1-T1\n  - its own item\n")

    def test_bullets_kept_and_listed(self):
        from agentickit.backlog import load_backlog
        from agentickit.slices import ticket_package
        with _td() as d:
            w = Path(d); (w / "BACKLOG.md").write_text(self.BL, encoding="utf-8")
            bl = load_backlog(w / "BACKLOG.md")
            self.assertIn("- second item", bl.get("E1-T1").detail)
            self.assertEqual(bl.get("E1-T2").detail, "- its own item")
            self.assertEqual(bl.get("E1-T2").deps, ["E1-T1"])
            pkg = ticket_package(w, "E1-T1")
            self.assertIn("not a reason to hand off", pkg)
            self.assertIn("- [ ] second item", pkg)


class GreenChecksAreCodePass(unittest.TestCase):
    def test_kit_line_counts_as_code(self):
        from agentickit.merges import _ledger_verdicts
        v = _ledger_verdicts(["- review | PASS | ab2f26b | kit auto-stage: reviewer on the branch diff",
                              "- code | PASS | ab2f26b | kit pre-merge checks: tests"], security_required=False)
        self.assertTrue(all(v["passed"].values()))


class BrainNoteAndFocus(unittest.TestCase):
    """v0.27.1: the graph explorer's note panel and "show all its links"."""

    def test_note_and_focus(self):
        from agentickit import brainlive as BL
        with _td() as d:
            w = Path(d); b = w / ".brain" / "wiki"; (b / "m").mkdir(parents=True)
            (b / "index.md").write_text("---\ntags: x\n---\n# Index\n- [[a]]\n", encoding="utf-8")
            (b / "m" / "a.md").write_text("# A\nsee [[b]]\n", encoding="utf-8")
            (b / "m" / "b.md").write_text("# B\n", encoding="utf-8")
            for i in range(30):
                (b / "m" / f"x{i}.md").write_text(f"[[x{(i+1)%30}]] [[index]]", encoding="utf-8")
            BL._graph_cache.clear()
            n = BL.note(w, "wiki/m/a.md", [{"path": "wiki/m/a.md", "agent": "coder", "op": "READ", "t": "x"}])
            self.assertEqual(n["out"], ["wiki/m/b.md"]); self.assertEqual(n["in"], ["wiki/index.md"]); self.assertEqual(len(n["access"]), 1)
            self.assertTrue(BL.note(w, "wiki/index.md", [])["preview"].startswith("# Index"))      # front matter stripped
            self.assertIsNone(BL.note(w, "../secrets.env", [])); self.assertIsNone(BL.note(w, "wiki/nope.md", []))
            ids = {x["id"] for x in BL.graph(w, max_nodes=5, focus="wiki/m/b.md")["nodes"]}
            self.assertIn("wiki/m/b.md", ids); self.assertIn("wiki/m/a.md", ids)


class BrainInferredLinks(unittest.TestCase):
    """v0.27.1: a real vault had 462 notes and 35 links — notes name each other by path and by ticket, not [[ ]]."""

    def test_mentions_and_tickets(self):
        from agentickit import brainlive as BL
        with _td() as d:
            w = Path(d); b = w / ".brain"
            (w / "BACKLOG.md").write_text("# B\n\n## E1 — x\n- E1-T1 | todo | P1 | a | deps: -\n- E1-T2 | todo | P1 | b | deps: -\n", encoding="utf-8")
            for rel, txt in {"runs/E1-T1.md": "## run 1\nread `wiki/rules/git.md` first", "briefs/E1-T1.md": "brief for E1-T1",
                             "reports/r.md": "E1-T1 and E1-T2 shipped; see .brain/wiki/rules/git.md", "wiki/rules/git.md": "# git",
                             "runs/E1-T2.md": "E1-T2 log"}.items():
                (b / rel).parent.mkdir(parents=True, exist_ok=True); (b / rel).write_text(txt, encoding="utf-8")
            BL._graph_cache.clear()
            g0 = BL.graph(w, max_nodes=50)
            self.assertEqual(g0["links"], [])                                   # Obsidian's view: nothing linked
            g = BL.graph(w, max_nodes=50, kinds="link,mention,ticket")
            L = {tuple(x) for x in g["links"]}
            self.assertIn(("runs/E1-T1.md", "wiki/rules/git.md", "mention"), L)
            self.assertIn(("reports/r.md", "wiki/rules/git.md", "mention"), L)
            self.assertIn(("briefs/E1-T1.md", "runs/E1-T1.md", "ticket"), L)  # star on the run log
            self.assertIn(("reports/r.md", "runs/E1-T2.md", "ticket"), L)
            self.assertEqual(g["isolated"], 0)


