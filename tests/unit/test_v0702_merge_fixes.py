"""v0.70.2 merge fixes seen live on a real project (parked tickets): a stage report in the main checkout no longer
blocks the merge; a kit gate waits behind a busy merge instead of being withdrawn; an approved kit gate isn't parked
while its merge is still running."""
from __future__ import annotations

import time
import unittest
from pathlib import Path

from _support import KitRepo, git, tempdir, write

from agentickit import autocontinue as AC

DOCS = {"docs/notes.md": "just docs\n"}
LEDGER = ["- code | PASS | {sha} | go test ./... green", "- review | PASS | {sha} | reviewer read the diff"]


class Report(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()
        self.kit = KitRepo(Path(self._tmp.name))

    def tearDown(self):
        self.kit.close()
        self._tmp.cleanup()

    def test_untracked_report_in_checkout_does_not_block_merge(self):
        k = self.kit
        rep = ".brain/reports/E9-T1/02-coder.md"
        write(k.repo / rep, "the copy the run left in the main checkout\n")              # untracked
        k.work({**DOCS, rep: "the branch's committed report\n"}, LEDGER)
        task = k.complete()
        self.assertTrue(k.merged(), k.log.get_task(task.id).artifacts.get("result"))
        self.assertEqual((k.repo / rep).read_text(encoding="utf-8"), "the branch's committed report\n")   # the branch's wins
        self.assertEqual(git(k.repo, "status", "--porcelain", "--", ".brain/reports"), "")

    def test_busy_kit_gate_waits_instead_of_withdrawing(self):
        k = self.kit
        mg = k.merges
        g = mg.gates.create("git merge x", str(k.repo), "kit:t", kind="integration", ticket="E9-T1", title="t", dir=str(k.repo),
                            source="kit", kit=True, task_id="t", **{"from": "x", "into": "main"})
        mg.meta[g["id"]] = {"gid": g["id"], "kind": "integration", "ticket": "E9-T1", "dir": str(k.repo), "from": "x", "into": "main",
                            "sub": "merge", "kit": True, "pass_at": 0, "details": {}, "checks": [], "how": None}
        mg.locks[str(k.repo)] = "g-other"
        mg._details = lambda *a, **kw: {}; mg._checks = lambda *a, **kw: []   # v0.80.3: a clean gate (a hold would wait for you first)
        r = mg.pass_check(g["id"])
        self.assertEqual((r["status"], r.get("held")), ("pending", "busy"))
        self.assertEqual(mg.gates.get(g["id"])["status"], "pending")
        mg.locks.pop(str(k.repo), None)


class Approved(unittest.TestCase):
    def test_approved_gate_gets_a_grace_period(self):
        src = (Path(AC.__file__)).read_text(encoding="utf-8")
        self.assertIn("APPROVED_GRACE_S", src)
        self.assertGreaterEqual(AC.APPROVED_GRACE_S, 120)


if __name__ == "__main__":
    unittest.main()


class LibrarianFiles(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()
        self.kit = KitRepo(Path(self._tmp.name))

    def tearDown(self):
        self.kit.close()
        self._tmp.cleanup()

    def test_librarian_index_line_does_not_block_the_merge(self):
        k = self.kit
        idx = k.repo / ".brain" / "wiki" / "index.md"
        write(idx, "# Index\n")
        git(k.repo, "add", "-A"); git(k.repo, "commit", "-qm", "index")
        with open(idx, "a", encoding="utf-8") as fh:
            fh.write("- [system/digests.md](system/digests.md) — generated\n")      # what the librarian appends
        k.work(DOCS, LEDGER)
        task = k.complete()
        self.assertTrue(k.merged(), k.log.get_task(task.id).artifacts.get("result"))
        self.assertIn("system/digests.md", idx.read_text(encoding="utf-8"))           # its line is kept
