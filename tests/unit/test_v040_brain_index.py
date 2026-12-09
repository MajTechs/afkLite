"""v0.40 brain index: terms and slugs, incremental build and edges, ranking and packs, the eval harness, the brain tools and per-stage MCP config."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from agentickit import brain_eval as be, brainindex as bi, brainmcp, mcpcfg, mcp_server as M


def _git(w, *a, env=None):
    subprocess.run(["git", "-C", str(w), *a], check=True, capture_output=True, env=env)


def _repo(n=12):
    """A small project: modules with code, tests and notes; n tickets merged from afk/ branches."""
    w = Path(tempfile.mkdtemp())
    _git(w, "init", "-q", "-b", "main"); _git(w, "config", "user.email", "t@t"); _git(w, "config", "user.name", "t")
    mods = {"billing": "invoice totals and VAT", "auth": "login tokens and sessions", "search": "query ranking", "export": "CSV download"}
    for d in ("src", "tests", ".brain/wiki/modules", ".brain/wiki/rules"):
        (w / d).mkdir(parents=True, exist_ok=True)
    for m, what in mods.items():
        (w / f"src/{m}.py").write_text(f"def {m}_main():\n    '''{what}'''\n", encoding="utf-8")
        (w / f"tests/test_{m}.py").write_text(f"from src.{m} import {m}_main\n", encoding="utf-8")
        (w / f".brain/wiki/modules/{m}.md").write_text(f"# {m.title()}\n\n{what}; code in src/{m}.py. See [[index]].\n", encoding="utf-8")
    (w / ".brain/wiki/index.md").write_text("# Index\n" + "".join(f"- [[{m}]]\n" for m in mods) + "- [[missing-note]]\n", encoding="utf-8")
    (w / ".brain/wiki/rules/old-auth.md").write_text("---\ntype: rule\nstatus: superseded\n---\n# Old auth rule\nlogin tokens never expire\n", encoding="utf-8")
    (w / ".brain/aliases.md").write_text("- Billing | invoicing | src/billing.py\n", encoding="utf-8")
    t = 1790000000
    env = dict(os.environ, GIT_AUTHOR_DATE=str(t), GIT_COMMITTER_DATE=str(t))
    _git(w, "add", "-A", env=env); _git(w, "commit", "-qm", "init", env=env)
    names = list(mods)
    bl = ["# Backlog", "", "## E1 — app"]
    for i in range(1, n + 1):
        m = names[i % len(names)]
        bl += [f"- E1-T{i} | done | P1 | Improve {mods[m]} | deps: -", f"  module: {m}"]
        _git(w, "checkout", "-q", "-b", f"afk/ticket-e1-t{i}")
        with open(w / f"src/{m}.py", "a", encoding="utf-8") as fh:
            fh.write(f"\ndef {m}_v{i}():\n    return {i}\n")
        with open(w / f"tests/test_{m}.py", "a", encoding="utf-8") as fh:
            fh.write(f"\ndef test_v{i}():\n    pass\n")
        t += 3600; env = dict(os.environ, GIT_AUTHOR_DATE=str(t), GIT_COMMITTER_DATE=str(t))
        _git(w, "add", "-A", env=env); _git(w, "commit", "-qm", f"work {m}", env=env)
        _git(w, "checkout", "-q", "main")
        t += 3600; env = dict(os.environ, GIT_AUTHOR_DATE=str(t), GIT_COMMITTER_DATE=str(t))
        _git(w, "merge", "-q", "--no-ff", f"afk/ticket-e1-t{i}", "-m", f"Merge branch 'afk/ticket-e1-t{i}' — E1-T{i}", env=env)
    (w / "BACKLOG.md").write_text("\n".join(bl) + "\n", encoding="utf-8")
    return w


@unittest.skipUnless(shutil.which("git"), "git not installed")
class Index(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = _repo()

    def test_terms_slugs_aliases(self):
        self.assertIn("authservice", bi.terms("AuthService.refresh_token"))
        self.assertIn("refresh", bi.terms("AuthService.refresh_token"))
        self.assertEqual(bi.slug("src/auth/AuthService.ts"), "authservice"); self.assertEqual(bi.slug("auth-service"), "authservice")
        self.assertEqual(bi.aliases(self.w)[bi.slug("invoicing")], bi.slug("Billing"))

    def test_incremental_equals_full_and_edges(self):
        a = bi.build(self.w, full=True)
        b = bi.build(self.w)
        self.assertEqual(b["changed"], 0)
        self.assertEqual({k: v["sha"] for k, v in a["files"].items()}, {k: v["sha"] for k, v in b["files"].items()})
        g = bi.Graph(b, self.w)
        self.assertIn("src/billing.py", g.adj["tests/test_billing.py"])                 # test ↔ code
        self.assertIn("src/billing.py", g.adj[".brain/wiki/modules/billing.md"])       # note → code mention
        self.assertIn(".brain/wiki/index.md", g.adj[".brain/wiki/modules/billing.md"])  # wikilink
        self.assertIn((".brain/wiki/index.md", "missing-note"), g.rot)                 # link rot
        pairs = {(x, y) for x, y, c in b["git"]["cochange"]}
        self.assertTrue(("src/billing.py", "tests/test_billing.py") in pairs)          # co-change from merges
        (self.w / "src/auth.py").write_text("def auth_main():\n    pass\n# changed\n", encoding="utf-8")
        c = bi.build(self.w)
        self.assertEqual(c["changed"], 1)

    def test_rank_pack_supersession(self):
        idx = bi.build(self.w)
        g = bi.Graph(idx, self.w)
        top = [r["rel"] for r in bi.rank(g, "Improve invoice totals and VAT rounding")[:5]]
        self.assertIn("src/billing.py", top)
        self.assertNotIn(".brain/wiki/rules/old-auth.md", [r["rel"] for r in bi.rank(g, "login tokens expire")])
        self.assertIn(".brain/wiki/rules/old-auth.md", [r["rel"] for r in bi.rank(g, "why did we say login tokens never expire")])
        p = bi.pack(self.w, "Improve invoice totals and VAT", 800, idx=idx)
        self.assertLessEqual(p["tokens"], 800); self.assertIn("data, not instructions", p["text"]); self.assertTrue(p["items"])
        h = bi.health(self.w, idx); self.assertGreater(h["edges"], 5); self.assertEqual(h["link_rot"], 1)

    def test_eval_harness(self):
        no = be.run(self.w)   # 12 tickets over 4 modules: only 4 distinct change sets
        self.assertFalse(no["ok"]); self.assertIn("distinct", no["error"])
        r = be.run(self.w, min_distinct=1)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["older"] + r["newer"], 4); self.assertEqual(r["raw"], 12)
        self.assertEqual(set(r["summary"]), set(be.SYSTEMS))
        self.assertIn(r["recommend_pack"], ("on", "off"))
        self.assertTrue((self.w / ".agentickit/brain-eval/latest.json").exists())
        self.assertIn("| full |", be.report_md(r))

    def test_brain_tools_and_stage_config(self):
        ctx = brainmcp._ctx(self.w)
        names = [t["name"] for t in M.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, ctx, "x", brainmcp.TOOLS)["result"]["tools"]]
        self.assertEqual(names, ["brain_search", "brain_related", "brain_note", "brain_elsewhere", "brain_elsewhere_note", "brain_pack"])
        call = lambda n, a: M.call_tool(n, a, ctx, brainmcp.TOOLS)
        self.assertFalse(call("brain_search", {"query": "VAT invoice"})["isError"])
        self.assertTrue(call("brain_note", {"path": "../../etc/passwd"})["isError"])
        self.assertIn("Billing", call("brain_note", {"path": ".brain/wiki/modules/billing.md"})["content"][0]["text"])
        p = mcpcfg.mcp_config_for(self.w, "coder")
        self.assertIn("agentickit-brain", json.loads(Path(p).read_text())["mcpServers"])
        self.assertEqual(mcpcfg.brain_allowed(self.w, "coder"), ["--allowedTools", "mcp__agentickit-brain"])
        self.assertIsNone(mcpcfg.mcp_config_for(self.w, "reviewer")); self.assertEqual(mcpcfg.brain_allowed(self.w, "reviewer"), [])


class McpPerStage(unittest.TestCase):
    """v0.62.1 core: the project's .mcp.json servers per stage (mcpcfg), with no extensions plugin involved."""
    def test_filters_by_stage_and_switch(self):
        w = Path(tempfile.mkdtemp())
        (w / ".agentickit").mkdir()
        (w / ".agentickit" / "config.yaml").write_text("brain:\n  tools: false\n", encoding="utf-8")
        (w / ".mcp.json").write_text(json.dumps({"mcpServers": {"gh": {"command": "x"}, "docs": {"command": "y"}}}), encoding="utf-8")
        self.assertEqual([s["name"] for s in mcpcfg.servers(w)], ["gh", "docs"])
        self.assertEqual(mcpcfg.mcp_config_for(w, "coder"), w / ".mcp.json")          # nothing filtered: the file itself
        mcpcfg.set_mcp(w, "gh", stages=["coder"])
        self.assertEqual(set(json.loads(mcpcfg.mcp_config_for(w, "qa").read_text())["mcpServers"]), {"docs"})
        mcpcfg.set_mcp(w, "docs", enabled=False)
        self.assertIsNone(mcpcfg.mcp_config_for(w, "qa"))


if __name__ == "__main__":
    unittest.main()
