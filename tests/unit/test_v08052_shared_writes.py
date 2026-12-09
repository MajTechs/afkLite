"""v0.80.52: a dashboard failed to start on Windows — every daemon wrote the shared registry through the same
`daemons.tmp`, and a replace while another process held the file raised WinError 32 out of startup."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

from agentickit import fsutil, registry

ROOT = Path(__file__).resolve().parents[2]


class SharedWrites(unittest.TestCase):
    def test_parallel_writers_dont_collide(self):
        p = Path(tempfile.mkdtemp()) / "daemons.json"
        errs = []

        def w(port):
            try:
                for _ in range(30):
                    registry.register(p, port, f"/w/{port}", os.getpid())
            except Exception as e:   # noqa: BLE001
                errs.append(e)
        ts = [threading.Thread(target=w, args=(7000 + i,)) for i in range(6)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(errs, [])
        json.loads(p.read_text())                                     # a whole file, never half-written
        self.assertEqual([x.name for x in p.parent.iterdir() if x.name.endswith(".tmp")], [])   # no temp files left

    def test_own_temp_name_and_retry(self):
        p = Path(tempfile.mkdtemp()) / "x.json"
        calls = []
        real = os.replace

        def flaky(a, b):
            calls.append(Path(a).name)
            if len(calls) < 3 and os.name == "nt":
                raise PermissionError(32, "in use")
            return real(a, b)
        os.replace = flaky
        try:
            fsutil.write_text_atomic(p, "{}")
        finally:
            os.replace = real
        self.assertEqual(p.read_text(), "{}")
        self.assertIn(str(os.getpid()), calls[0])                     # x.json.<pid>.<thread>.tmp, not x.tmp

    def test_startup_survives_a_registry_failure(self):
        d = (ROOT / "src/agentickit/daemon.py").read_text(encoding="utf-8")
        self.assertIn("registry write skipped (next heartbeat retries)", d)


if __name__ == "__main__":
    unittest.main()
