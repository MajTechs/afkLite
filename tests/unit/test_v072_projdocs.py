"""v0.72 docs → plan: intake (in place / committed / private, docx text copy), drafts that write only their own
folder, apply (renumbering, unticked tickets, question waits, files kept), answers free the tickets, API, CLI."""
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from agentickit import projdocs as PD
from agentickit.backlog import load_backlog


def _repo(backlog=""):
    r = Path(tempfile.mkdtemp())
    g = lambda *a: subprocess.run(["git", "-C", str(r), *a], capture_output=True, text=True)  # noqa: E731
    g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
    (r / ".agentickit").mkdir()
    (r / "README.md").write_text("x\n", encoding="utf-8")
    if backlog:
        (r / "BACKLOG.md").write_text(backlog, encoding="utf-8")
    g("add", "-A"); g("commit", "-qm", "base")
    return r, g


def _docx(path: Path, paras):
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paras)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f'<w:document xmlns:w="x"><w:body>{body}</w:body></w:document>')


PLAN = {
    "project": "shop", "stack": "", "test_command": "pytest -q", "built": [], "assumptions": [], "conflicts": [],
    "questions": [{"id": "Q1", "text": "Refunds: 7 or 14 days?", "options": ["7", "14"], "tickets": ["E1-T2"], "source": "BRD 4.2"}],
    "epics": [{"id": "E1", "name": "Checkout", "source": "BRD 3"}, {"id": "E2", "name": "Accounts", "source": "BRD 5"}],
    "tickets": [
        {"id": "E1-T1", "epic": "E1", "title": "Cart", "pri": "P0", "status": "todo", "deps": [], "criteria": ["c1"], "source": "BRD 3.1"},
        {"id": "E1-T2", "epic": "E1", "title": "Refunds | partial", "pri": "P1", "status": "todo", "deps": ["E1-T1"], "source": "BRD 4.2"},
        {"id": "E1-T3", "epic": "E1", "title": "Apple Pay", "pri": "P0", "status": "todo", "deps": [], "source": "BRD 3.6"},
        {"id": "E2-T1", "epic": "E2", "title": "Search", "pri": "P1", "status": "done", "deps": [], "source": "src/search"}],
    "files": [{"path": ".brain/CONVENTIONS.md", "why": "c"}]}


def _runner(plan=PLAN, outside=None):
    def run(w, line):
        d = Path(w) / ".agentickit" / "bootstrap"
        line("read BRD.md")
        (d / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        (d / "report.md").write_text("# report\n", encoding="utf-8")
        (d / "files" / ".brain" / "adr").mkdir(parents=True, exist_ok=True)
        (d / "files" / ".brain" / "CONVENTIONS.md").write_text("conv\n", encoding="utf-8")
        (d / "files" / ".brain" / "adr" / "0001.md").write_text("adr\n", encoding="utf-8")
        (d / "files" / "src").mkdir(parents=True, exist_ok=True)
        (d / "files" / "src" / "evil.py").write_text("x", encoding="utf-8")
        if outside:
            (Path(w) / outside).write_text("oops", encoding="utf-8")
        return {"cost": 0.42}
    return run


class Intake(unittest.TestCase):
    def test_in_place_committed_private_and_docx_text(self):
        r, g = _repo()
        (r / "docs").mkdir(); (r / "docs" / "BRD.md").write_text("# BRD\n", encoding="utf-8")
        out = Path(tempfile.mkdtemp())
        (out / "TRD.pdf").write_bytes(b"%PDF-1.4 fake")
        _docx(out / "pricing.docx", ["Refunds in 14 days", "VAT 5 %"])
        (out / "node_modules").mkdir(); (out / "node_modules" / "x.md").write_text("no", encoding="utf-8")
        (out / "image.png").write_bytes(b"x")
        self.assertEqual([x["path"] for x in PD.found(r)], ["docs/BRD.md"])
        a = PD.add_file(r, r / "docs" / "BRD.md")
        self.assertEqual((a["where"], a["path"]), ("repo", "docs/BRD.md"))
        files, bad = PD.expand([str(out)])
        self.assertEqual(sorted(f.name for f in files), ["TRD.pdf", "pricing.docx"])   # vendor dirs and images skipped
        b = PD.add_file(r, out / "TRD.pdf", "docs")
        self.assertEqual(b["path"], "docs/TRD.pdf"); self.assertTrue((r / "docs" / "TRD.pdf").is_file())
        c = PD.add_file(r, out / "pricing.docx", "private")
        self.assertEqual(c["path"], ".agentickit/docs/pricing.docx")
        self.assertIn("Refunds in 14 days", (r / c["text"]).read_text(encoding="utf-8"))
        self.assertEqual(len(PD.listing(r)["docs"]), 3)
        self.assertEqual(PD.found(r), [])
        m = PD.move(r, c["path"], "docs")
        self.assertEqual(m["path"], "docs/pricing.docx"); self.assertFalse((r / ".agentickit/docs/pricing.docx").exists())
        self.assertTrue(PD.remove(r, "docs/TRD.pdf")); self.assertTrue((r / "docs" / "TRD.pdf").exists())   # files in the repo stay
        with self.assertRaises(ValueError):
            PD.add_bytes(r, "x.exe", b"MZ")
        u = PD.add_bytes(r, "../../spec.md", b"# spec", "private")
        self.assertEqual(u["path"], ".agentickit/docs/spec.md")
        u2 = PD.add_bytes(r, "spec.md", b"# other", "private")
        self.assertEqual(u2["path"], ".agentickit/docs/spec-2.md")

    def test_kit_gitignore_covers_private_docs(self):
        from agentickit.cli import _GITIGNORE
        for x in ("docs/", "docs.json", "bootstrap/", "setup-questions.json"):
            self.assertIn(x, _GITIGNORE)


class DraftApply(unittest.TestCase):
    def _ready(self, backlog="", plan=PLAN, outside=None):
        r, g = _repo(backlog)
        (r / "CLAUDE.md").write_text("# mine\n", encoding="utf-8")
        g("add", "-A"); g("commit", "-qm", "c")
        PD.add_file(r, r / "CLAUDE.md")
        st = PD.draft(r, runner=_runner(plan, outside))
        return r, g, st

    def test_draft_ready_and_backlog_untouched(self):
        r, g, st = self._ready()
        self.assertEqual(st["state"], "ready", st)
        self.assertEqual(st["tickets"], 4); self.assertEqual(st["cost"], 0.42); self.assertEqual(st["outside_changes"], [])
        self.assertFalse((r / "BACKLOG.md").exists())
        full = PD.state(r)
        self.assertIn("plan", full); self.assertEqual(full["report"], "# report\n")
        self.assertIn("CLAUDE.md", PD.prompt(r))

    def test_writes_outside_are_reported(self):
        r, g, st = self._ready(outside="README.md")
        self.assertIn("README.md", st["outside_changes"])

    def test_bad_plan_fails(self):
        r, g, st = self._ready(plan={"epics": [], "tickets": [{"id": "X1", "title": ""}]})
        self.assertEqual(st["state"], "failed"); self.assertIn("not usable", st["error"])
        with self.assertRaises(RuntimeError):
            PD.apply(r)

    def test_apply_fresh_exclude_questions_files_commit(self):
        r, g, st = self._ready()
        res = PD.apply(r, exclude=["E1-T3"])
        self.assertEqual((res["added"], res["todo"], res["done"], res["excluded"]), (3, 2, 1, 1))
        bl = load_backlog(r / "BACKLOG.md")
        self.assertEqual(sorted(t.id for t in bl.tickets), ["E1-T1", "E1-T2", "E2-T1"])
        t2 = bl.get("E1-T2")
        self.assertEqual(t2.title, "Refunds / partial")
        self.assertIn("E1-T1", t2.deps)
        tok = [d for d in t2.deps if d.startswith("ask-")]
        self.assertEqual(len(tok), 1)
        self.assertFalse(bl.deps_met(t2))                       # waits on the question
        self.assertEqual(bl.get("E2-T1").status, "done")
        self.assertIn(".brain/CONVENTIONS.md", res["files"]); self.assertTrue((r / ".brain/adr/0001.md").is_file())
        self.assertFalse((r / "src" / "evil.py").exists()); self.assertTrue(any("evil" in s for s in res["skipped"]))
        self.assertIn("## AgenticKit", (r / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertTrue(res["commit"])
        self.assertEqual(g("status", "--porcelain", "--", "BACKLOG.md", ".brain", "CLAUDE.md").stdout.strip(), "")
        self.assertEqual(PD.state(r)["state"], "applied")
        # the question → a pending card; its answer frees the ticket and is written into it
        cards = PD.pending_cards(r)
        self.assertEqual(len(cards), 1); self.assertEqual(cards[0]["tickets"], ["E1-T2"])
        self.assertIn("E1-T2 waits on your answer", PD.card_text(cards[0]))
        out = PD.answer(r, cards[0]["id"], "14 days", "maj")
        self.assertEqual(out["setup_freed"], ["E1-T2"])
        bl = load_backlog(r / "BACKLOG.md"); t2 = bl.get("E1-T2")
        self.assertEqual(t2.deps, ["E1-T1"])
        self.assertIn("decided by maj: Refunds: 7 or 14 days? → 14 days", t2.detail)
        self.assertIsNone(PD.answer(r, cards[0]["id"], "7", ""))      # once
        self.assertIsNone(PD.answer(r, "allow-x", "yes", ""))

    def test_apply_append_renumbers_and_keeps_existing(self):
        old = "# Backlog\n\n## E1 — Old\n- E1-T1 | done | P1 | Old thing | deps: -\n\n## E4 — Later\n- E4-T1 | todo | P2 | Later | deps: -\n"
        r, g, st = self._ready(backlog=old)
        self.assertEqual(st["mode"], "append")
        (r / ".brain").mkdir(exist_ok=True); (r / ".brain" / "CONVENTIONS.md").write_text("mine\n", encoding="utf-8")
        res = PD.apply(r)
        bl = load_backlog(r / "BACKLOG.md")
        self.assertEqual(bl.get("E1-T1").title, "Old thing")
        self.assertEqual(sorted(t.id for t in bl.tickets if t.id.startswith(("E5", "E6"))), ["E5-T1", "E5-T2", "E5-T3", "E6-T1"])
        self.assertIn("E5-T1", bl.get("E5-T2").deps)
        self.assertEqual((r / ".brain" / "CONVENTIONS.md").read_text(encoding="utf-8"), "mine\n")
        self.assertTrue(any("CONVENTIONS" in s and "kept yours" in s for s in res["skipped"]))

    def test_a_question_on_a_whole_epic_holds_its_tickets(self):
        import copy
        p = copy.deepcopy(PLAN)
        p["questions"] = [{"id": "Q1", "text": "Which payment provider?", "tickets": ["E1"]}]
        r, g, st = self._ready(plan=p)
        PD.apply(r)
        bl = load_backlog(r / "BACKLOG.md")
        for tid in ("E1-T1", "E1-T2", "E1-T3"):
            self.assertTrue(any(d.startswith("ask-") for d in bl.get(tid).deps), tid)
        self.assertFalse(any(d.startswith("ask-") for d in bl.get("E2-T1").deps))
        self.assertEqual(PD.pending_cards(r)[0]["tickets"], ["E1-T1", "E1-T2", "E1-T3"])

    def test_unticking_everything_refuses(self):
        r, g, st = self._ready()
        with self.assertRaises(ValueError):
            PD.apply(r, exclude=[t["id"] for t in PLAN["tickets"]])

    def test_fake_runner_draft(self):
        r, g = _repo()
        (r / "CLAUDE.md").write_text("# x\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"AGENTICKIT_FAKE_RUNNER": "1"}):
            st = PD.draft(r)
        self.assertEqual(st["state"], "ready", st)

    def test_claude_is_confined_to_its_folder(self):
        r, g = _repo()
        cmd = PD._claude_cmd(r, "x")
        self.assertIn("acceptEdits", cmd); self.assertIn("--strict-mcp-config", cmd); self.assertNotIn("Write", cmd); self.assertNotIn("Edit", cmd)   # edits only in its own working folder
        self.assertNotIn("Write", [c for c in cmd if c == "Write"])
        i = cmd.index("--disallowedTools")
        self.assertIn("Bash", cmd[i:])


class Api(unittest.TestCase):
    def test_routes(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from agentickit.plugins import projdocs as P
        import base64
        r, g = _repo()

        class O:
            workdir = r

        class C:
            orch = O(); log = mock.MagicMock(); needs_human = mock.MagicMock(); extra = {}
            me = staticmethod(lambda req: None)
        app = FastAPI(); P.register(app, C())
        c = TestClient(app)
        self.assertEqual(c.get("/api/setup").json()["docs"], [])
        x = c.post("/api/setup/docs/upload", json={"name": "BRD.md", "data": base64.b64encode(b"# brd").decode(), "where": "private"})
        self.assertEqual(x.status_code, 200, x.text)
        self.assertEqual(x.json()["docs"][0]["path"], ".agentickit/docs/BRD.md")
        self.assertEqual(c.post("/api/setup/docs/upload", json={"name": "a.exe", "data": ""}).status_code, 400)
        d = Path(tempfile.mkdtemp()); (d / "TRD.md").write_text("t", encoding="utf-8")
        y = c.post("/api/setup/docs/path", json={"path": str(d), "where": "docs"})
        self.assertEqual(y.status_code, 200, y.text); self.assertTrue((r / "docs" / "TRD.md").is_file())
        self.assertEqual(c.post("/api/setup/apply", json={}).status_code, 409)
        with mock.patch.dict(os.environ, {"AGENTICKIT_FAKE_RUNNER": "1"}):
            z = c.post("/api/setup/draft", json={})
            self.assertEqual(z.status_code, 200, z.text)
            for _ in range(600):   # a slow CI runner: up to 30 s
                if c.get("/api/setup").json()["draft"]["state"] != "drafting":
                    break
                time.sleep(0.05)
        dr = c.get("/api/setup").json()["draft"]
        self.assertEqual(dr["state"], "ready", dr)
        a = c.post("/api/setup/apply", json={"exclude": ["E2-T1"]})
        self.assertEqual(a.status_code, 200, a.text); self.assertEqual(a.json()["added"], 2)


class Wiring(unittest.TestCase):
    def test_feature_core_and_init_asks(self):
        from agentickit import features as F
        f = next(x for x in F.FEATURES if x.id == "projdocs")
        self.assertEqual(f.tier, "core")
        src = (Path(PD.__file__).parent / "cli.py").read_text(encoding="utf-8")
        self.assertIn('_ext.call("setup.after_init"', src)
        self.assertNotIn("def bootstrap(", src)
        tpl = (Path(PD.__file__).parents[2] / "claude_templates" / "BOOTSTRAP.md").read_text(encoding="utf-8")
        self.assertIn("write ONLY in your working folder", tpl); self.assertIn("{{ROOT}}", tpl)

    def test_cli_bootstrap_noninteractive(self):
        from click.testing import CliRunner
        from agentickit.cli import main
        r, g = _repo()
        d = Path(tempfile.mkdtemp()); (d / "BRD.md").write_text("# brd\n", encoding="utf-8")
        cwd = os.getcwd()
        try:
            os.chdir(r)
            with mock.patch.dict(os.environ, {"AGENTICKIT_FAKE_RUNNER": "1"}):
                out = CliRunner().invoke(main, ["bootstrap", "--docs", str(d), "--private-docs", "-y"])
            self.assertEqual(out.exit_code, 0, out.output)
            self.assertIn("plan ready", out.output); self.assertIn("(private, never committed)", out.output)
            out2 = CliRunner().invoke(main, ["bootstrap", "--apply", "--exclude", "E2-T1"])
            self.assertEqual(out2.exit_code, 0, out2.output); self.assertIn("added 2 ticket(s)", out2.output)
        finally:
            os.chdir(cwd)


if __name__ == "__main__":
    unittest.main()
