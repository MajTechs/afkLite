"""v0.80 the end-to-end smoke script (tools/smoke.py) runs green against a real daemon."""
import subprocess
import sys
import unittest
from pathlib import Path

SMOKE = Path(__file__).resolve().parents[2] / "tools" / "smoke.py"


class Smoke(unittest.TestCase):
    def test_smoke(self):
        p = subprocess.run([sys.executable, str(SMOKE)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
        self.assertEqual(p.returncode, 0, (p.stdout + p.stderr)[-1500:])
        self.assertIn("0 failed", p.stdout)


if __name__ == "__main__":
    unittest.main()
