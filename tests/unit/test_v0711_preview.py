"""v0.71.1: one version everywhere, `afk --version`, runtime files kept out of git, preview docs present."""
import re
import tempfile
import unittest
from pathlib import Path

import agentickit
from click.testing import CliRunner

ROOT = Path(agentickit.__file__).resolve().parents[2]


class Version(unittest.TestCase):
    @unittest.skipIf(__import__("agentickit.edition", fromlist=["NAME"]).NAME == "share", "the shared build has its own README")   # v0.84.1
    def test_cli_version_and_single_source(self):
        from agentickit.cli import main
        r = CliRunner().invoke(main, ["--version"])
        self.assertEqual(r.exit_code, 0); self.assertIn(agentickit.__version__, r.output)
        py = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('dynamic = ["version"]', py); self.assertNotRegex(py, r'(?m)^version\s*=')
        self.assertIn(f"Version **{agentickit.__version__}**", (ROOT / "README.md").read_text(encoding="utf-8"))


class Gitignore(unittest.TestCase):
    def test_new_runtime_files_ignored(self):
        from agentickit.cli import ensure_gitignore
        af = Path(tempfile.mkdtemp()) / ".agentickit"
        ensure_gitignore(af)
        lines = set((af / ".gitignore").read_text(encoding="utf-8").split())
        for x in ("merged-tests/", "merged-tests.json", "evidence/", "allowlist-seen.json", "merge-aside/"):
            self.assertIn(x, lines)


class Docs(unittest.TestCase):
    @unittest.skipIf(__import__("agentickit.edition", fromlist=["NAME"]).NAME == "share", "the shared build has its own README")   # v0.84.1
    def test_readme_images_exist(self):
        md = (ROOT / "README.md").read_text(encoding="utf-8") + (ROOT / "GUIDE.html").read_text(encoding="utf-8")
        for p in set(re.findall(r"docs/assets/[A-Za-z0-9._-]+", md)):
            self.assertTrue((ROOT / p).is_file(), p)
        self.assertTrue((ROOT / "PREVIEW.md").is_file())


if __name__ == "__main__":
    unittest.main()


class ConfigRef(unittest.TestCase):
    def test_config_md_in_sync(self):
        """v0.72.3: CI checks this too; failing here first means a release can't ship a stale CONFIG.md."""
        import subprocess, sys
        root = Path(__file__).resolve().parents[2]
        r = subprocess.run([sys.executable, str(root / "tools" / "gen_config_ref.py"), "--check"], cwd=str(root),
                           capture_output=True, text=True, env={**__import__("os").environ, "PYTHONPATH": str(root / "src")})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
