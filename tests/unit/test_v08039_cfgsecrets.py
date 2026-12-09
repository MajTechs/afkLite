"""v0.80.39: a secret written into config.yaml raises one NEEDS YOU card (never moved, value never shown);
`${NAME}` in claude_env comes from secrets.env."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from agentickit import cfgsecrets
from agentickit.config_file import claude_env

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "eyJhbGciOiJIUzI1NiJ9abcdef1234567890XYZ"   # agentickit:allow-secret (test value)

CFG = f"""# project settings
models:
  provider: anthropic
  auth_token_env: AGENTICKIT_GATEWAY_TOKEN
claude_env:
  CLAUDE_CODE_ENABLE_TELEMETRY: "1"
  OTEL_EXPORTER_OTLP_ENDPOINT: https://otel.example.com
  OTEL_EXPORTER_OTLP_HEADERS: "Authorization=Bearer {TOKEN}"
jira:
  api_token: {TOKEN}
  user: someone
notion:
  token: ${{NOTION_TOKEN}}
git:
  allow_push: true
"""


class Find(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        (self.d / ".agentickit").mkdir()
        (self.d / ".agentickit" / "config.yaml").write_text(CFG, encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_finds_the_two_secrets(self):
        fs = cfgsecrets.find(self.d)
        self.assertEqual([f["path"] for f in fs], ["claude_env.OTEL_EXPORTER_OTLP_HEADERS", "jira.api_token"])
        self.assertEqual([f["line"] for f in fs], [8, 10])

    def test_not_flagged(self):
        paths = [f["path"] for f in cfgsecrets.find(self.d)]
        for p in ("models.auth_token_env", "notion.token", "claude_env.OTEL_EXPORTER_OTLP_ENDPOINT", "jira.user"):
            self.assertNotIn(p, paths)

    def test_value_never_in_card(self):
        for f in cfgsecrets.find(self.d):
            c = cfgsecrets.card(self.d, f, is_committed=False)
            self.assertNotIn(TOKEN, str(c))
            self.assertNotIn(TOKEN, str(f))
            self.assertTrue(c["id"].startswith("kit-"))          # a hold: stays until you answer
            self.assertIn("won't move it for you", c["question"])

    def test_claude_env_card_says_placeholder(self):
        f = cfgsecrets.find(self.d)[0]
        q = cfgsecrets.card(self.d, f, is_committed=False)["question"]
        self.assertIn("${OTEL_EXPORTER_OTLP_HEADERS}", q)
        self.assertIn("isn't committed", q)

    def test_committed_says_rotate(self):
        f = cfgsecrets.find(self.d)[1]
        self.assertIn("rotate", cfgsecrets.card(self.d, f, is_committed=True)["question"])

    def test_once_per_secret(self):
        fresh = cfgsecrets.new_findings(self.d)
        self.assertEqual(len(fresh), 2)
        cfgsecrets.mark_raised(self.d, [f["fp"] for f in fresh])
        self.assertEqual(cfgsecrets.new_findings(self.d), [])
        cfg = (self.d / ".agentickit" / "config.yaml").read_text(encoding="utf-8").replace(TOKEN, TOKEN[::-1], 1)
        (self.d / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
        self.assertEqual(len(cfgsecrets.new_findings(self.d)), 1)   # a changed secret asks again

    def test_files_untouched(self):
        before = (self.d / ".agentickit" / "config.yaml").read_bytes()
        for f in cfgsecrets.find(self.d):
            cfgsecrets.card(self.d, f, is_committed=False)
        self.assertEqual((self.d / ".agentickit" / "config.yaml").read_bytes(), before)
        self.assertFalse((self.d / ".agentickit" / "secrets.env").exists())

    @unittest.skipIf(not shutil.which("git"), "needs git")
    def test_committed_detection(self):
        subprocess.run(["git", "init", "-q", str(self.d)], check=True)
        self.assertFalse(cfgsecrets.committed(self.d))
        subprocess.run(["git", "-C", str(self.d), "add", "-f", ".agentickit/config.yaml"], check=True)
        self.assertTrue(cfgsecrets.committed(self.d))


class Placeholder(unittest.TestCase):
    def test_claude_env_filled_from_secrets(self):
        d = Path(tempfile.mkdtemp())
        try:
            (d / ".agentickit").mkdir()
            (d / ".agentickit" / "config.yaml").write_text(
                'claude_env:\n  OTEL_EXPORTER_OTLP_HEADERS: "Authorization=Bearer ${OTLP_TOKEN}"\n  PLAIN: "x"\n  MISSING: "${NOPE}"\n',
                encoding="utf-8")
            (d / ".agentickit" / "secrets.env").write_text("OTLP_TOKEN=abc123\n", encoding="utf-8")
            e = claude_env(d)
            self.assertEqual(e["OTEL_EXPORTER_OTLP_HEADERS"], "Authorization=Bearer abc123")
            self.assertEqual(e["PLAIN"], "x")
            self.assertEqual(e["MISSING"], "")
            self.assertEqual(cfgsecrets.find(d), [])   # a placeholder isn't a secret
        finally:
            shutil.rmtree(d, ignore_errors=True)


class Wiring(unittest.TestCase):
    def test_daemon_loop(self):
        src = (ROOT / "src" / "agentickit" / "daemon.py").read_text(encoding="utf-8")
        self.assertIn("cfgsec_task = asyncio.create_task(_config_secret_loop())", src)
        self.assertIn("cfgsec_task.cancel()", src)


if __name__ == "__main__":
    unittest.main()
