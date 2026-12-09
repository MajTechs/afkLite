"""v0.79 reused worktrees (pool) and the Unity helpers."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from agentickit import pool, unity


def _repo(cfg="worktree:\n  mode: reused\n  pool_size: 2\n") -> Path:
    w = Path(tempfile.mkdtemp()) / "game"
    w.mkdir()
    g = lambda *a: subprocess.run(["git", *a], cwd=w, check=True, capture_output=True)
    g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
    (w / ".gitignore").write_text("Library/\n.agentickit/\n", encoding="utf-8")
    (w / "a.txt").write_text("1", encoding="utf-8")
    g("add", "."); g("commit", "-qm", "init")
    (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


class Pool(unittest.TestCase):
    def test_reuse_keeps_ignored_cache_and_drops_leftovers(self):
        w = _repo()
        p1, note = pool.acquire(w, "G-1", "main")
        self.assertEqual(p1.name, "pool-1"); self.assertIn("reset", note)
        (p1 / "Library").mkdir(); (p1 / "Library" / "big.bin").write_text("cache", encoding="utf-8")
        (p1 / "stray.txt").write_text("leftover", encoding="utf-8")
        (p1 / "a.txt").write_text("changed", encoding="utf-8")
        self.assertEqual(pool.release(w, "G-1"), "pool-1")
        p, _ = pool.acquire(w, "G-2", "main")
        self.assertEqual(p, p1)
        self.assertTrue((p / "Library" / "big.bin").exists())      # the engine's cache stays
        self.assertFalse((p / "stray.txt").exists())              # leftovers go
        self.assertEqual((p / "a.txt").read_text(encoding="utf-8"), "1")
        self.assertEqual(subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=p, capture_output=True, text=True).stdout.strip(), "afk/G-2")

    def test_busy_and_own_slot(self):
        w = _repo()
        p1, _ = pool.acquire(w, "G-1", "main")
        (p1 / "work.txt").write_text("unfinished", encoding="utf-8")   # handed off with uncommitted work
        p2, _ = pool.acquire(w, "G-2", "main")
        self.assertEqual(p2.name, "pool-2")
        with self.assertRaises(pool.Busy):
            pool.acquire(w, "G-3", "main", live={"G-2"})
        pool.run_ended(w, "G-1")                       # v0.80.1: its first run is over (handed off)
        again, note = pool.acquire(w, "G-1", "main")   # the resumed ticket gets its own back, untouched
        self.assertEqual(again, p1); self.assertTrue((p1 / "work.txt").exists()); self.assertIn("its own", note)

    def test_fresh_detail_and_recommend(self):
        self.assertTrue(pool.wants_fresh("tier: full\nworktree: fresh\n"))
        self.assertFalse(pool.wants_fresh("tier: full"))
        w = _repo("")
        self.assertEqual(pool.settings(w)["mode"], "fresh")
        self.assertEqual(pool.recommend(w)["mode"], "fresh")
        (w / "ProjectSettings").mkdir(); (w / "ProjectSettings" / "ProjectVersion.txt").write_text("m_EditorVersion: 6000.0.23f1\n", encoding="utf-8")
        self.assertEqual(pool.recommend(w)["engine"], "unity")


class Unity(unittest.TestCase):
    def _proj(self, cfg=""):
        w = _repo(cfg)
        (w / "ProjectSettings").mkdir(); (w / "ProjectSettings" / "ProjectVersion.txt").write_text("m_EditorVersion: 6000.0.23f1\n", encoding="utf-8")
        return w

    def test_version_flags_brief(self):
        w = self._proj("unity:\n  cache_server: 127.0.0.1:10080\n")
        self.assertEqual(unity.version(w), "6000.0.23f1")
        f = unity.cache_flags(w)
        self.assertEqual(f[:3], ["-EnableCacheServer", "-cacheServerEndpoint", "127.0.0.1:10080"])
        wt = Path(tempfile.mkdtemp())
        b = unity.brief(w, wt)
        self.assertIn("do NOT use Unity MCP tools", b); self.assertIn("-EnableCacheServer", b)
        (wt / "Temp").mkdir(); (wt / "Temp" / "UnityLockfile").write_text("", encoding="utf-8")
        if not unity.sys.platform.startswith("win"):
            self.assertTrue(unity.editor_open(wt))
            self.assertIn("set_active_instance", unity.brief(w, wt))
        self.assertEqual(unity.brief(_repo(""), wt), "")

    def test_open_editor_needs_unity(self):
        w = self._proj("unity:\n  editor: /nope/Unity\n")
        with self.assertRaises(RuntimeError):
            unity.open_editor(w, w, popen=lambda *a, **k: None)


if __name__ == "__main__":
    unittest.main()
