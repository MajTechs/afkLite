"""v0.80.46: reading the kit's hook files is not changing them. Seen live across three projects (about 45 blocked
calls): `ls .claude/hooks 2>&1`, `grep "a\\|b" .claude/hooks/afk_done_gate.py | head`, and the kit's own
`afk_report.py checkpoint "… 43.9->24.5 …"` were refused as "would change .claude/hooks" — a `2>&1`, a `->` in a quoted
message and a quoted `\\|` read as writes. Real writes stay refused."""
from __future__ import annotations

import unittest

from agentickit.hooks import _split_outside_quotes, _touches_controls

READS = [
    'ls .claude/hooks/ 2>&1; echo $CLAUDE_PROJECT_DIR; grep -rn -il "ledger" .claude 2>/dev/null | head',
    'cd /f/work/proj/.agentickit/worktrees/ticket-a-19; ls .claude/hooks 2>/dev/null; grep -n -i "ledger\\|runs" .claude/hooks/afk_done_gate.py | head -40',
    'grep -n -i "ledger\\|review" .claude/hooks/afk_done_gate.py | head -50',
    "grep -n -i -E 'ledger|sha|commit|startswith|\\[:' .claude/hooks/afk_done_gate.py | head -60",
    'ls -a .claude/hooks 2>&1 | head; grep -rn -i "ledger" "F:/work/proj/.claude/hooks/" 2>/dev/null | head',
    '"$AGENTICKIT_PY" .claude/hooks/afk_report.py checkpoint "vault re-conformed (snap 43.9->24.5), EM 441/0; next: capture"',
    '"$AGENTICKIT_PY" .claude/hooks/afk_report.py checkpoint "sprint_loop canonical, run->sprint_loop, EditMode 447/0 (6fb8b65); next: review"',
    'grep -n -i -B2 -A12 "pre_merge\\|checks:" .agentickit/config.yaml | head -60',
    'ls .claude/hooks > /dev/null 2>&1 && echo present',
]
WRITES = [
    "echo x > .claude/settings.json", "cat a >> .claude/hooks/afk_x.py", "cp evil.py .claude/hooks/afk_report.py",
    "sed -i s/a/b/ .claude/settings.json", "rm .agentickit/config.yaml", "tee .claude/hooks/x < y",
    "ls x; echo 1 > .agentickit/secrets.env", "grep a .claude/hooks/x.py > .claude/hooks/y.py",
    "mv x .claude/settings.local.json", "python -c 'open(\".claude/settings.json\",\"w\")'",
    'cat x | tee -a ".claude/settings.json"', "echo hi >| .claude/settings.json", "printf x 1> .agentickit/config.yaml",
    'ls .claude/hooks 2>&1 > ".claude/hooks/out.txt"', 'echo "a->b" > .claude/settings.json',
    "cat .agentickit/config.yaml > /tmp/copy.yaml",
]


class GuardReads(unittest.TestCase):
    def test_reads_of_hook_files_pass(self):
        for c in READS:
            self.assertEqual(_touches_controls(c), "", c)

    def test_writes_still_refused(self):
        for c in WRITES:
            self.assertNotEqual(_touches_controls(c), "", c)

    def test_split_respects_quotes_and_redirects(self):
        self.assertEqual(_split_outside_quotes('ls a 2>&1 | head; grep "x\\|y" f && echo "a;b"'),
                         ["ls a 2>&1 ", " head", ' grep "x\\|y" f ', ' echo "a;b"'])


if __name__ == "__main__":
    unittest.main()
