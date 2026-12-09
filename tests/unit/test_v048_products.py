"""v0.48: the product suite (5-ticket products, per-ticket hidden tests) and the plain Claude Code arm."""
import json
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path

from agentickit import evalsuite as ev


class Suite(unittest.TestCase):
    def test_products_listed_apart_from_golden(self):
        ps = {c["name"]: c for c in ev.cases(None, "products")}
        self.assertEqual(set(ps), {"gst-invoice", "split-bill", "habit-tracker"})
        self.assertEqual(ps["habit-tracker"]["ui_ticket"], "E1-T5")
        self.assertTrue(all(c["suite"] == "products" for c in ps.values()))
        self.assertNotIn("split-bill", {c["name"] for c in ev.cases(None)})
        with self.assertRaises(ValueError):
            ev.cases(None, "nope")
        for c in ps.values():   # five tickets, one hidden file per ticket
            from agentickit.backlog import load_backlog
            ids = [t.id for t in load_backlog(Path(c["dir"]) / "BACKLOG.md").tickets]
            self.assertEqual(ids, [f"E1-T{i}" for i in range(1, 6)])
            files = sorted(p.name for p in Path(c["dir"], "hidden").glob("*.hidden.test.mjs"))
            self.assertEqual([f[:2] for f in files], ["t1", "t2", "t3", "t4", "t5"])

    def test_ticket_scores(self):
        h = {"files": {"t1-a.hidden.test.mjs": [3, 3], "t2-b.hidden.test.mjs": [1, 4], "zz.hidden.test.mjs": [1, 1],
                       "t9-x.hidden.test.mjs": [1, 1]}, "ui_passed": 2, "ui_total": 3}
        s = ev.ticket_scores({"ui_ticket": "E1-T2"}, h, ["E1-T1", "E1-T2"])
        self.assertEqual(s, {"E1-T1": [3, 3], "E1-T2": [3, 7]})

    @unittest.skipUnless(shutil.which("node"), "node needed")
    def test_hidden_tests_graded_per_file_against_nothing(self):
        c = next(c for c in ev.cases(None, "products") if c["name"] == "gst-invoice")
        h = ev.hidden_tests(c, Path(tempfile.mkdtemp()))
        self.assertEqual(h["passed"], 0)
        self.assertEqual(len(h["files"]), 5)
        self.assertEqual(h["total"], sum(t for _, t in h["files"].values()))
        self.assertGreater(h["total"], 30)


class Plain(unittest.TestCase):
    def test_stream_cost_same_pricing_and_dedupe(self):
        p = Path(tempfile.mkdtemp()) / "s.jsonl"
        u = {"input_tokens": 1000, "output_tokens": 2000, "cache_read_input_tokens": 50000, "cache_creation_input_tokens": 4000}
        lines = [{"type": "assistant", "message": {"id": "m1", "model": "claude-opus-5-5", "usage": u}}] * 2 + [
            {"type": "assistant", "parent_tool_use_id": "x", "message": {"id": "m2", "model": "claude-sonnet-5-5", "usage": {"input_tokens": 0, "output_tokens": 0}}},
            {"type": "result", "subtype": "success", "total_cost_usd": 0.5}]
        p.write_text("\n".join(json.dumps(l) for l in lines) + "\nnot json\n", encoding="utf-8")
        from agentickit.ledger import ledger
        want = ledger([{"agent": "plain", "data": {"model": "claude-opus-5-5", "in": 1000, "out": 2000, "cr": 50000, "cw": 4000}}])["pay"]
        s = ev.stream_cost(p)
        self.assertEqual(s["turns"], 2); self.assertAlmostEqual(s["cost"], want, places=4)
        self.assertEqual(s["cost_cc"], 0.5); self.assertEqual(s["result"], "success")

    @unittest.skipIf(os.name == "nt" or not shutil.which("node") or not shutil.which("git"), "posix fake claude")
    def test_plain_run_end_to_end_with_a_fake_claude(self):
        d = Path(tempfile.mkdtemp())
        fake = d / "bin" / "claude"
        fake.parent.mkdir()
        fake.write_text("#!/bin/sh\n"
                        "echo \"$@\" > ../args.txt\n"
                        "sed -i 's/| todo |/| done |/' BACKLOG.md\n"
                        "echo '{\"type\":\"assistant\",\"message\":{\"id\":\"m1\",\"model\":\"claude-opus-5-5\",\"usage\":{\"input_tokens\":10,\"output_tokens\":10}}}'\n"
                        "echo '{\"type\":\"result\",\"subtype\":\"success\",\"total_cost_usd\":0.01}'\n", encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        c = next(c for c in ev.cases(None, "products") if c["name"] == "split-bill")
        old = os.environ["PATH"]
        os.environ["PATH"] = f"{fake.parent}{os.pathsep}{old}"
        try:
            r = ev.run_case_plain(c, 1, "t", d / "out", keep=True, model="opus")
        finally:
            os.environ["PATH"] = old
        self.assertEqual(r["infra"], ""); self.assertEqual(r["arm"], "plain"); self.assertEqual(r["end"], "done")
        self.assertEqual((r["tickets_done"], r["tickets_total"], r["tickets_passed"]), (5, 5, 0))
        self.assertGreater(r["cost"], 0); self.assertEqual(r["turns"], 1)
        args = (Path(r["repo"]).parent / "args.txt").read_text()
        self.assertIn("--model opus", args); self.assertIn("bypassPermissions", args); self.assertIn("stream-json", args)
        self.assertFalse((Path(r["repo"]) / ".agentickit").exists(), "the plain arm never runs afk init")


class Daemon(unittest.TestCase):
    def test_our_daemon_is_matched_by_workdir_not_pid(self):
        d = Path(tempfile.mkdtemp())
        self.assertTrue(ev._same_path(str(d) + os.sep, d))
        self.assertFalse(ev._same_path(str(d.parent), d))
        self.assertFalse(ev._same_path("", d))
        src = Path(ev.__file__).read_text(encoding="utf-8")
        self.assertIn('_same_path(pg.get("workdir")', src)
        self.assertEqual(src.count('"--test-reporter=tap"'), 2)   # Node 23+ defaults to the spec reporter


class Quiet(unittest.TestCase):
    def test_eval_repos_never_notify_and_dashboard_mute(self):
        self.assertIs(ev.EVAL_CONFIG["notify.desktop"], False); self.assertIs(ev.EVAL_CONFIG["notify.browser"], False)
        html = (Path(ev.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("afk.alerts.muted", html)
        self.assertEqual(html.count("n.loud && alertsAllowed()"), 2)    # merge + auto-continue notices
        self.assertIn("alertsAllowed()) { try { gateBeep(); }", html)    # plan alerts
        self.assertIn('<span class="fbtns">', html)
        # v0.48.4: the full question cards live in the side panel's "needs you" tab; the dashboard card is a summary
        self.assertIn('data-tab="needs"', html); self.assertIn('id="needs-mini"', html)
        self.assertEqual(html.count('id="needs-you"'), 1)
        self.assertLess(html.index('class="dpane" data-tab="needs"'), html.index('id="needs-you"'))


class Stats(unittest.TestCase):
    def test_tickets_metric_in_summary_and_compare(self):
        row = lambda case, tp, cost: {"case": case, "ok": tp == 5, "hidden": tp / 5, "cost": cost, "time_s": 100, "infra": "",
                                      "tickets_passed": tp, "tickets_done": 5, "tickets_total": 5}
        a = [row("x", 2, 1.0), row("x", 3, 1.0), row("y", 2, 1.0)]
        b = [row("x", 5, 2.0), row("x", 5, 2.0), row("y", 4, 2.0)]
        self.assertAlmostEqual(ev.summary(b)["tickets_passed"], 4.667, places=3)
        c = ev.compare(a, b, iters=2000)
        self.assertIn("tickets", c["metrics"])
        self.assertIn("tickets passed", ev.format_compare(c, "a", "b"))
        single = [dict(r, tickets_total=1) for r in a]
        self.assertNotIn("tickets", ev.compare(single, single, iters=200)["metrics"])


if __name__ == "__main__":
    unittest.main()
