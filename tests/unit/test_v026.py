"""v0.26: the AgenticKit rename — `afk migrate` moves a pre-rename project onto the new names."""
from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path

from agentickit import legacy as L
from agentickit.migrate import migrate
from agentickit.config_file import load_secrets

from _support import init_repo, git


def _td():
    return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)


def _legacy(w: Path) -> None:
    o = w / L.OLD_DIR
    (o / "slice_state").mkdir(parents=True)
    (o / "config.yaml").write_text(f"slices:\n  state_dir: {L.OLD_DIR}/slice_state\nmodels:\n  auth_token_env: {L.OLD_ENV}GATEWAY_TOKEN\n", encoding="utf-8")
    (o / "secrets.env").write_text(f"# {L.OLD_DIR[1:]} secrets\n{L.OLD_ENV}GATEWAY_TOKEN=s3cret\n", encoding="utf-8")
    (o / "slice_state" / "E1-T1.json").write_text(f'{{"branch": "{L.OLD_BRANCH}ticket-e1-t1"}}', encoding="utf-8")
    (o / "journal.jsonl").write_text(f'{{"note": "{L.OLD_DIR}"}}\n', encoding="utf-8")
    h = w / ".claude" / "hooks"; h.mkdir(parents=True)
    (h / f"{L.OLD_HOOK}gate.py").write_text("# old\n", encoding="utf-8")
    (w / ".claude" / "settings.json").write_text(
        f'{{"hooks": {{"PreToolUse": [{{"hooks": [{{"command": "python $CLAUDE_PROJECT_DIR/.claude/hooks/{L.OLD_HOOK}gate.py"}}]}}]}}}}',
        encoding="utf-8")
    (w / ".gitignore").write_text(f"{L.OLD_DIR}/\n", encoding="utf-8")


class Migrate(unittest.TestCase):
    def test_moves_and_rewrites_everything_the_kit_owns(self):
        with _td() as d:
            w = init_repo(Path(d) / "repo")
            _legacy(w)
            git(w, "worktree", "add", "-q", str(w / L.OLD_DIR / "worktrees" / "ticket-E1-T1"), "-b", f"{L.OLD_BRANCH}ticket-e1-t1")
            self.assertTrue(L.needs_migration(w))
            r = migrate(w)
            self.assertTrue(r["ok"], r)
            n = w / L.NEW_DIR
            self.assertFalse((w / L.OLD_DIR).exists())
            self.assertIn(f"{L.NEW_DIR}/slice_state", (n / "config.yaml").read_text(encoding="utf-8"))
            self.assertIn(f"{L.NEW_ENV}GATEWAY_TOKEN", (n / "config.yaml").read_text(encoding="utf-8"))
            self.assertEqual(load_secrets(w)[f"{L.NEW_ENV}GATEWAY_TOKEN"], "s3cret")
            self.assertIn(f"{L.NEW_BRANCH}ticket-e1-t1", (n / "slice_state" / "E1-T1.json").read_text(encoding="utf-8"))
            self.assertIn(L.OLD_DIR, (n / "journal.jsonl").read_text(encoding="utf-8"))       # hash chain untouched
            self.assertTrue((w / ".claude" / "hooks" / "afk_gate.py").exists())
            self.assertFalse((w / ".claude" / "hooks" / f"{L.OLD_HOOK}gate.py").exists())
            self.assertIn("afk_gate.py", (w / ".claude" / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual((w / ".gitignore").read_text(encoding="utf-8"), f"{L.NEW_DIR}/\n")
            self.assertIn(f"{L.NEW_BRANCH}ticket-e1-t1", git(w, "branch"))
            wl = git(w, "worktree", "list", "--porcelain").replace("\\", "/")
            self.assertIn(f"{L.NEW_DIR}/worktrees/ticket-E1-T1", wl); self.assertNotIn(f"{L.OLD_DIR}/", wl)
            self.assertTrue((n / "migrated-backup").is_dir())
            self.assertFalse(L.needs_migration(w))
            self.assertEqual(migrate(w)["steps"], ["nothing to migrate"])

    def test_ansi_secrets_and_a_resumed_migrate(self):
        with _td() as d:
            w = init_repo(Path(d) / "repo")
            _legacy(w)
            (w / L.OLD_DIR / "secrets.env").write_bytes(b"# tokens \x97 keep safe\r\n" + L.OLD_ENV.encode() + b"GATEWAY_TOKEN=s3cret\r\n")
            (w / L.OLD_DIR).rename(w / L.NEW_DIR)            # an earlier migrate stopped after moving the folder
            self.assertTrue(L.needs_migration(w))
            r = migrate(w)
            self.assertTrue(r["ok"], r)
            raw = (w / L.NEW_DIR / "secrets.env").read_bytes()
            self.assertIn(b"\x97", raw); self.assertIn(L.NEW_ENV.encode() + b"GATEWAY_TOKEN=s3cret\r\n", raw)
            self.assertEqual(load_secrets(w)[f"{L.NEW_ENV}GATEWAY_TOKEN"], "s3cret")
            self.assertTrue((w / ".claude" / "hooks" / "afk_gate.py").exists())
            self.assertFalse(L.needs_migration(w))

    def test_migration_is_committed_and_secrets_stay_out(self):
        with _td() as d:
            w = init_repo(Path(d) / "repo")
            _legacy(w)
            (w / ".gitignore").write_text("", encoding="utf-8")
            git(w, "add", "-A"); git(w, "commit", "-q", "-m", "kit files tracked")   # some projects track the kit folder
            r = migrate(w)
            self.assertTrue(r["ok"], r)
            self.assertTrue(any(s.startswith("committed the migration") for s in r["steps"]), r["steps"])
            tracked = git(w, "ls-files")
            self.assertIn(f"{L.NEW_DIR}/config.yaml", tracked)
            self.assertNotIn(f"{L.OLD_DIR}/", tracked)
            self.assertNotIn("secrets.env", tracked)
            st = git(w, "status", "--porcelain")
            self.assertNotIn(L.OLD_DIR, st)

    def test_refuses_when_both_folders_exist(self):
        with _td() as d:
            w = Path(d); (w / L.OLD_DIR).mkdir(); (w / L.NEW_DIR).mkdir()
            self.assertFalse(migrate(w)["ok"])

    def test_old_env_and_secret_names_still_resolve(self):
        e = {f"{L.OLD_ENV}URL": "http://x"}
        L.env_compat(e)
        self.assertEqual(e[f"{L.NEW_ENV}URL"], "http://x")
        with _td() as d:
            w = Path(d); (w / L.NEW_DIR).mkdir()
            (w / L.NEW_DIR / "secrets.env").write_text(f"{L.OLD_ENV}FALLBACK_TOKEN=t\n", encoding="utf-8")
            self.assertEqual(load_secrets(w)[f"{L.NEW_ENV}FALLBACK_TOKEN"], "t")


class MigratePrev(unittest.TestCase):
    def test_early_v026_names_are_renamed(self):
        with _td() as d:
            w = init_repo(Path(d) / "repo")
            (w / L.NEW_DIR).mkdir()
            h = w / ".claude" / "hooks"; h.mkdir(parents=True)
            (h / f"{L.PREV_HOOK}gate.py").write_text("# early\n", encoding="utf-8")
            (w / ".claude" / "settings.json").write_text(f'{{"cmd": "python .claude/hooks/{L.PREV_HOOK}gate.py"}}', encoding="utf-8")
            (w / ".claude" / "commands").mkdir()
            (w / ".claude" / "commands" / "x.md").write_text(f"run `{L.PREV_CMD} up` then {L.PREV_CMD} work", encoding="utf-8")
            git(w, "branch", f"{L.PREV_BRANCH}ticket-e1-t1")
            self.assertTrue(L.needs_migration(w))
            r = migrate(w)
            self.assertTrue(r["ok"], r)
            self.assertTrue((h / f"{L.NEW_HOOK}gate.py").exists())
            self.assertFalse((h / f"{L.PREV_HOOK}gate.py").exists())
            self.assertIn(f"{L.NEW_HOOK}gate.py", (w / ".claude" / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual((w / ".claude" / "commands" / "x.md").read_text(encoding="utf-8"), "run `afk up` then afk work")
            self.assertIn(f"{L.NEW_BRANCH}ticket-e1-t1", git(w, "branch"))
            self.assertFalse(L.needs_migration(w))


class NoOldName(unittest.TestCase):
    def test_kit_sources_never_spell_the_old_name(self):
        root = Path(__file__).resolve().parents[2]
        bad = []
        for sub in ("src", "claude_templates", "tests", "docs", "tools"):
            for p in (root / sub).rglob("*"):
                if p.is_file() and p.suffix in (".py", ".md", ".html", ".js", ".json", ".yaml", ".toml", ".css"):
                    t = p.read_text(encoding="utf-8", errors="ignore")
                    if L.OLD_DIR[1:] in t.lower() or re.search(r"(?<![A-Za-z])" + L.PREV_CMD + r"(?![A-Za-z])", t):
                        bad.append(str(p.relative_to(root)))
        self.assertEqual(bad, [])


from agentickit import brain as BR


class Brain(unittest.TestCase):
    def test_vault_setup_never_overwrites(self):
        with _td() as d:
            w = Path(d); (w / ".brain").mkdir()
            wrote = BR.setup_vault(w)
            self.assertIn(".brain/.obsidian/app.json", wrote)
            self.assertTrue((w / ".brain" / "HOME.md").exists())
            (w / ".brain" / "HOME.md").write_text("mine", encoding="utf-8")
            self.assertEqual(BR.setup_vault(w), [])
            self.assertEqual((w / ".brain" / "HOME.md").read_text(encoding="utf-8"), "mine")
            self.assertIn("workspace.json", (w / ".brain" / ".obsidian" / ".gitignore").read_text(encoding="utf-8"))




if __name__ == "__main__":
    unittest.main()
