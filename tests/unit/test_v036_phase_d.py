"""v0.36 Phase D: inline diff review, checkpoints + rollback, QA evidence."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from agentickit import checkpoints, qa_evidence, reviews
from _support import pages   # v0.84.1 the share build has no reactor.html


def _git(cwd, *a):
    return subprocess.run(["git", "-C", str(cwd), *a], capture_output=True, text=True, check=True).stdout.strip()


def _repo():
    w = Path(tempfile.mkdtemp())
    _git(w, "init", "-q", "-b", "main")
    _git(w, "config", "user.email", "t@t"); _git(w, "config", "user.name", "t")
    (w / "app.js").write_text("const a = 1;\nconst b = 2;\nconst c = 3;\n", encoding="utf-8")
    _git(w, "add", "-A"); _git(w, "commit", "-qm", "base")
    (w / ".agentickit").mkdir()
    return w


@unittest.skipUnless(shutil.which("git"), "git not installed")
class Review(unittest.TestCase):
    def test_diff_comments_hold_and_brief(self):
        w = _repo()
        _git(w, "checkout", "-q", "-b", "afk/ticket-e2-t3")
        (w / "app.js").write_text("const a = 1;\nconst b = 20;\nconst c = 3;\nconst d = 4;\n", encoding="utf-8")
        _git(w, "commit", "-qam", "E2-T3 change b, add d")
        _git(w, "checkout", "-q", "main")
        self.assertEqual(reviews.branch_of(w, "E2-T3"), "afk/ticket-e2-t3")
        self.assertEqual(reviews.branch_of(w, "E2-T"), "")            # no partial id matches
        d = reviews.diff(w, "E2-T3", "main")
        f = d["files"][0]
        self.assertEqual((f["path"], f["add"], f["del"]), ("app.js", 2, 1))
        plus = [l for h in f["hunks"] for l in h["lines"] if l[0] == "+"]
        self.assertEqual(plus[0][2:], [2, "const b = 20;"])
        c = reviews.add(w, "E2-T3", "app.js", 2, "+", "keep b at 2, the API depends on it", "const b = 20;")
        self.assertEqual(len(reviews.holding(w, "E2-T3")), 1)
        rnd, sent = reviews.mark_sent(w, "E2-T3")
        self.assertEqual((rnd, len(sent)), (1, 1))
        self.assertEqual(len(reviews.holding(w, "E2-T3")), 1)        # sent still holds the merge
        b = reviews.brief("E2-T3", "Change b", sent, rnd)
        self.assertIn("REWORK ROUND 1", b); self.assertIn("app.js:2", b); self.assertIn("keep b at 2", b)
        reviews.set_status(w, "E2-T3", c["id"], "resolved")
        self.assertEqual(reviews.holding(w, "E2-T3"), [])
        with self.assertRaises(ValueError):
            reviews.add(w, "E2-T3", "app.js", 1, "+", "   ")


@unittest.skipUnless(shutil.which("git"), "git not installed")
class Checkpoints(unittest.TestCase):
    def test_mark_list_rollback_prune(self):
        w = _repo()
        _git(w, "checkout", "-q", "-b", "afk/ticket-e1-t1")
        self.assertEqual(checkpoints.mark(w, w, "E1-T1", "architect", "DESIGNED"), "afk-cp/e1-t1/01-architect")
        self.assertEqual(checkpoints.mark(w, w, "E1-T1", "reviewer", "ACCEPTED"), "")   # HEAD did not move
        first = _git(w, "rev-parse", "HEAD")
        (w / "app.js").write_text("broken\n", encoding="utf-8"); _git(w, "commit", "-qam", "coder")
        self.assertEqual(checkpoints.mark(w, w, "E1-T1", "coder", "BUILT"), "afk-cp/e1-t1/02-coder")
        L = checkpoints.listing(w, "E1-T1")
        self.assertEqual([x["stage"] for x in L], ["architect", "coder"]); self.assertTrue(all(x["exists"] for x in L))
        _git(w, "checkout", "-q", "main")
        res = checkpoints.rollback(w, "E1-T1", "afk-cp/e1-t1/01-architect", "main")
        self.assertEqual(_git(w, "rev-parse", "afk/ticket-e1-t1"), first); self.assertEqual(res["branch"], "afk/ticket-e1-t1")
        with self.assertRaises(KeyError):
            checkpoints.rollback(w, "E1-T1", "afk-cp/e1-t1/09-nope")
        self.assertEqual(checkpoints.prune(w, "E1-T1"), 2)
        self.assertEqual(_git(w, "tag", "-l", "afk-cp/*"), "")

    def test_never_tags_or_moves_main(self):
        w = _repo()
        self.assertEqual(checkpoints.mark(w, w, "E1-T1", "coder"), "")        # on main: no checkpoint
        p = w / ".agentickit" / "checkpoints"; p.mkdir(parents=True)
        (p / "e1-t1.jsonl").write_text(json.dumps({"tag": "x", "sha": _git(w, "rev-parse", "HEAD"), "stage": "coder", "branch": "main"}) + "\n", encoding="utf-8")
        with self.assertRaises(PermissionError):
            checkpoints.rollback(w, "E1-T1", "x", "main")


class QA(unittest.TestCase):
    def test_brief_and_collect(self):
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        (w / ".agentickit" / "config.yaml").write_text("git:\n  auto_merge: false\n", encoding="utf-8")
        ui = "Add a filter button to the outages page\nmodule: web"
        b = qa_evidence.brief(w, ui)
        self.assertIn("390 px", b); self.assertIn("video", b)
        self.assertEqual(qa_evidence.brief(w, "Rotate the log files nightly\nmodule: ops"), "")
        wt = Path(tempfile.mkdtemp()); q = wt / qa_evidence.SCRATCH_QA; q.mkdir(parents=True)
        (q / "01-filter-390.png").write_bytes(b"\x89PNG"); (q / "notes.txt").write_text("x")
        self.assertEqual(qa_evidence.collect(w, wt, "E3-T1"), ["01-filter-390.png"])
        L = qa_evidence.listing(w, "E3-T1")
        self.assertEqual(L[0]["files"][0]["path"], "01/01-filter-390.png")
        self.assertIsNotNone(qa_evidence.resolve(w, "E3-T1", "01/01-filter-390.png"))
        self.assertIsNone(qa_evidence.resolve(w, "E3-T1", "../../config.yaml"))


class Dashboard0361(unittest.TestCase):
    D = Path(__file__).resolve().parents[2] / "src" / "agentickit" / "dashboard"

    def test_dock_never_reopens_on_refresh(self):
        t = (self.D / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("history.replaceState(null, '', '#task=' + id)", t)       # selecting a run no longer writes the URL
        self.assertNotIn("af-brain-panel'); if (p) openPanel(p)", (self.D / "brain.html").read_text(encoding="utf-8"))

    def test_font_sizes_on_one_scale(self):
        import re
        ok = {"11", "12", "13", "14", "16", "20", "24", "32"}
        for f in pages("index.html", "reactor.html", "brain.html"):
            t = (self.D / f).read_text(encoding="utf-8")
            sizes = set(re.findall(r"font-size:\s*([0-9.]+)px", t)) | set(re.findall(r"font:\s*(?:\d{3}\s+)?([0-9.]+)px", t))
            self.assertEqual(sizes - ok, set(), f)

    def test_web_and_org_follow_theme(self):
        self.assertIn("LT ? 'source-over' : 'lighter'", (self.D / "web3d.js").read_text(encoding="utf-8"))
        if (self.D / "reactor.html").exists():   # v0.84.1 not in the share build
            r = (self.D / "reactor.html").read_text(encoding="utf-8")
            self.assertIn("#org { background: var(--gl-bg)", r); self.assertIn("orgglow", r)


if __name__ == "__main__":
    unittest.main()
