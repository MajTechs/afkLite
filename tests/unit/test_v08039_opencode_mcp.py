"""v0.80.39: an opencode stage gets the role's MCP servers in the run folder's .opencode/opencode.json (kept out of git;
your own file there is never touched)."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agentickit import cliagents

ROOT = Path(__file__).resolve().parents[2]
SERVERS = {"afkbrain": {"command": "py", "args": ["-m", "agentickit.cli", "brain-mcp"], "env": {"A": "1"}},
           "docs": {"url": "https://mcp.example.com", "headers": {"X": "y"}},
           "odd name!": {"command": "node", "args": ["s.js"]},
           "broken": {"nothing": True}}


class Doc(unittest.TestCase):
    def test_v2_shape(self):
        d = cliagents.opencode_mcp_doc(SERVERS, 2)
        s = d["mcp"]["servers"]
        self.assertEqual(s["afkbrain"], {"type": "local", "command": ["py", "-m", "agentickit.cli", "brain-mcp"], "environment": {"A": "1"}})
        self.assertEqual(s["docs"], {"type": "remote", "url": "https://mcp.example.com", "headers": {"X": "y"}})
        self.assertIn("odd_name_", s)
        self.assertNotIn("broken", s)

    def test_v1_shape(self):
        d = cliagents.opencode_mcp_doc(SERVERS, 1)
        self.assertNotIn("servers", d["mcp"])
        self.assertTrue(d["mcp"]["afkbrain"]["enabled"])


@unittest.skipIf(not shutil.which("git"), "needs git")
class Stage(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", str(self.d)], check=True)
        cfg = self.d / "role.json"
        cfg.write_text(json.dumps({"mcpServers": {"afkbrain": SERVERS["afkbrain"]}}), encoding="utf-8")
        self.p = [mock.patch("agentickit.mcpcfg.mcp_config_for", return_value=cfg),
                  mock.patch.object(cliagents, "opencode_major", return_value=2)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        shutil.rmtree(self.d, ignore_errors=True)

    def test_written_and_excluded(self):
        self.assertEqual(cliagents.opencode_stage_mcp(self.d, "coder", self.d), ["afkbrain"])
        f = self.d / ".opencode" / "opencode.json"
        self.assertIn("afkbrain", json.loads(f.read_text(encoding="utf-8"))["mcp"]["servers"])
        st = subprocess.run(["git", "-C", str(self.d), "status", "--porcelain", "--untracked-files=all"], capture_output=True, text=True).stdout
        self.assertNotIn(".opencode", st)

    def test_rewritten_next_stage_and_removed_when_none(self):
        cliagents.opencode_stage_mcp(self.d, "coder", self.d)
        self.assertEqual(cliagents.opencode_stage_mcp(self.d, "coder", self.d), ["afkbrain"])   # the kit's own: replaced
        with mock.patch("agentickit.mcpcfg.mcp_config_for", return_value=None):
            self.assertEqual(cliagents.opencode_stage_mcp(self.d, "reviewer", self.d), [])
        self.assertFalse((self.d / ".opencode" / "opencode.json").exists())

    def test_your_own_file_is_never_touched(self):
        f = self.d / ".opencode" / "opencode.json"
        f.parent.mkdir()
        f.write_text('{"model": "mine"}', encoding="utf-8")
        self.assertEqual(cliagents.opencode_stage_mcp(self.d, "coder", self.d), [])
        with mock.patch("agentickit.mcpcfg.mcp_config_for", return_value=None):
            cliagents.opencode_stage_mcp(self.d, "reviewer", self.d)
        self.assertEqual(f.read_text(encoding="utf-8"), '{"model": "mine"}')

    def test_tracked_file_left_alone(self):
        f = self.d / ".opencode" / "opencode.json"
        f.parent.mkdir()
        f.write_text("{}", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.d), "add", "-f", ".opencode/opencode.json"], check=True)
        self.assertEqual(cliagents.opencode_stage_mcp(self.d, "coder", self.d), [])
        self.assertEqual(f.read_text(encoding="utf-8"), "{}")


class Wiring(unittest.TestCase):
    def test_native(self):
        src = (ROOT / "src" / "agentickit" / "native.py").read_text(encoding="utf-8")
        self.assertIn("_cla.opencode_stage_mcp(self.workdir, role, cwd)", src)


if __name__ == "__main__":
    unittest.main()
