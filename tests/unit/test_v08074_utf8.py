"""v0.80.74 seen in the benchmark on Windows: a diff with a curly quote / Hindi text could not be decoded as cp1252, a
git call's output came back as None and the done-gate's code scan crashed the run ('NoneType' has no 'splitlines').
Every bounded text call reads UTF-8 with bad bytes replaced, and the scan can never fail the gate."""
from __future__ import annotations

import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from _support import init_repo, git

from agentickit import proc
from agentickit import security as SEC


class Utf8(unittest.TestCase):
    def test_text_output_is_utf8_with_replacement_whatever_the_console_code_page(self):
        code = "import sys; sys.stdout.buffer.write('quote ” hindi नहीं bad '.encode('utf-8') + b'\\x9d\\x81')"
        with unittest.mock.patch("locale.getpreferredencoding", lambda *a, **k: "cp1252"), \
                unittest.mock.patch("locale.getencoding", lambda *a, **k: "cp1252", create=True):
            r = proc.run([sys.executable, "-c", code], timeout=30, text=True)
        self.assertIn("quote ” hindi नहीं", r.stdout)
        self.assertIn("�", r.stdout)                                  # undecodable bytes are replaced, not fatal
        self.assertEqual(r.stderr, "")

    def test_none_never_reaches_a_caller(self):
        class P:
            returncode, pid = 0, 0

            def communicate(self, *a, **k):
                return None, None
        with unittest.mock.patch("subprocess.Popen", lambda *a, **k: P()):
            r = proc.run(["x"], timeout=5, text=True)
        self.assertEqual((r.stdout, r.stderr), ("", ""))

    def test_code_scan_reads_a_diff_with_non_latin_text(self):
        w = init_repo(Path(tempfile.mkdtemp()) / "p", branch="main")
        git(w, "checkout", "-q", "-b", "t")
        (w / "src").mkdir()
        (w / "src" / "say.py").write_text("# नहीं “quoted”\nimport os\nos.system(cmd)\n", encoding="utf-8")
        git(w, "add", "-A"); git(w, "commit", "-qm", "नहीं ”")
        self.assertEqual(SEC.code_signs(w, "main"), ["runs a shell command (src/say.py)"])
        self.assertEqual(SEC.changed_paths(w, "main"), ["src/say.py"])

    def test_scan_with_no_output_is_empty_and_the_gate_survives_a_failing_scan(self):
        class R:
            returncode, stdout = 0, None
        with unittest.mock.patch.object(SEC, "_git", lambda *a, **k: R()):
            self.assertEqual(SEC.code_signs(Path("."), "main"), [])
            self.assertEqual(SEC.changed_paths(Path("."), "main"), [])
        import inspect
        from agentickit import donegate
        src = inspect.getsource(donegate)
        self.assertIn("code scan skipped", src)
        self.assertIn('encoding="utf-8", errors="replace"', inspect.getsource(SEC._git))


if __name__ == "__main__":
    unittest.main()
