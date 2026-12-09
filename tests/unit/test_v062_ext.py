"""v0.62 core: no core file imports a switchable feature; the merged weakened-test check (v0.62.1). Plugin parts: tests/unit/plugins/."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agentickit import ext, features as F


def _w(features: dict | None = None) -> Path:
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    if features:
        (w / ".agentickit" / "config.yaml").write_text(
            "features:\n" + "".join(f"  {k}: {str(v).lower()}\n" for k, v in features.items()), encoding="utf-8")
    return w


class Audit(unittest.TestCase):
    def test_core_imports_no_feature(self):
        from agentickit import strip as S
        self.assertEqual({k: v for k, v in S.audit().items() if v}, {})


class TestGuardMerged(unittest.TestCase):
    """v0.62.1: the old §56.5 rules live in testguard — tolerance changes, golden files as info, the ledger reason."""
    def _repo(self):
        r = Path(tempfile.mkdtemp())
        g = lambda *a: subprocess.run(["git", "-C", str(r), *a], capture_output=True, text=True)  # noqa: E731
        g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
        (r / "tests").mkdir(); (r / "tests" / "__snapshots__").mkdir()
        (r / "tests" / "test_a.py").write_text("def test_a():\n    assert f() == approx(1.0, rel=1e-6)\n")
        (r / "tests" / "__snapshots__" / "a.snap").write_text("x\n")
        g("add", "-A"); g("commit", "-qm", "a"); g("checkout", "-qb", "feat")
        return r, g

    def test_tolerance_is_a_finding_golden_is_info(self):
        from agentickit import testguard as TG
        r, g = self._repo()
        (r / "tests" / "test_a.py").write_text("def test_a():\n    assert f() == approx(1.0, rel=1e-1)\n")
        (r / "tests" / "__snapshots__" / "a.snap").write_text("y\n")
        g("commit", "-qam", "loosen"); g("checkout", "-q", "main")
        row = TG.gate_row(r, r, "feat")
        self.assertTrue(row["warn"]); self.assertIn("tolerance changed", row["detail"]); self.assertIn("1 golden/snapshot", row["detail"])

    def test_golden_only_is_not_a_finding(self):
        from agentickit import testguard as TG
        r, g = self._repo()
        (r / "tests" / "__snapshots__" / "a.snap").write_text("y\n")
        g("commit", "-qam", "snap"); g("checkout", "-q", "main")
        row = TG.gate_row(r, r, "feat")
        self.assertNotIn("warn", row); self.assertIn("no weakened tests", row["detail"])

    def test_ledger_reason_justifies(self):
        from agentickit import testguard as TG
        r, g = self._repo()
        (r / "tests" / "test_a.py").unlink()
        (r / ".brain" / "runs").mkdir(parents=True)
        (r / ".brain" / "runs" / "T-1.md").write_text("- test-integrity: replaced by test_b\n")
        g("add", "-A"); g("commit", "-qm", "drop"); g("checkout", "-q", "main")
        row = TG.gate_row(r, r, "feat", ticket="T-1")
        self.assertTrue(row["ok"]); self.assertIn("justified (replaced by test_b)", row["detail"])


class ExtDefaults(unittest.TestCase):
    def test_unknown_service_gives_default(self):
        self.assertEqual(ext.call("no.such.service", _w(), default=7), 7)
        self.assertFalse(ext.has("no.such.service", _w()))


if __name__ == "__main__":
    unittest.main()
