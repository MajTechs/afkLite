---
name: receiving-code-review
description: Turn review findings into action — verify each finding first, fix blockers/majors and re-verify, push minors to follow-ups, push back with evidence when a finding is wrong. Use when acting on a reviewer's or auditor's report.
---
# receiving-code-review

Adapted from obra/superpowers (MIT).

1. **Verify every finding** against the actual code before acting — reviewers are sometimes wrong.
2. **BLOCKER / MAJOR** → fix, then re-verify (re-run the test or re-read the path). Don't mark done
   on assertion.
3. **MINOR / nit** → record as a follow-up (`{{FOLLOWUPS_PATH}}`), don't gold-plate the ticket.
4. **Disagree?** Push back in the report WITH evidence (the line, the test, the spec), not opinion.
5. Report: each finding → fixed / follow-up / disputed (+ evidence).
