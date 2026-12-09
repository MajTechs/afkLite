"""Guard rails (v0.17), decision register (v0.20), cache attribution (v0.20), transcript ground
truth (v0.17): the enforcement + measurement layer, as pure functions over temp dirs."""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agentickit import cache as C
from agentickit import decisions as D
from agentickit import hooks as H
from agentickit import transcript as T
from agentickit.models import Event, EventType


def _guard(workdir, cwd, tool, tool_input, others=()):
    return H.guard("t1", {"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd)},
                   {"cwd": str(cwd), "task_id": "t1"}, workdir, list(others))


class GuardRails(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.wt = self.root / ".agentickit" / "worktrees" / "module-core"
        self.wt.mkdir(parents=True)
        (self.root / ".brain").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_edit_inside_worktree_and_brain_allowed(self):
        self.assertEqual(_guard(self.root, self.wt, "Write", {"file_path": str(self.wt / "a.py")})[0], "allow")
        self.assertEqual(_guard(self.root, self.wt, "Edit", {"file_path": "src/b.py"})[0], "allow")
        self.assertEqual(_guard(self.root, self.wt, "Write", {"file_path": str(self.root / ".brain" / "runs" / "x.md")})[0], "allow")

    def test_edit_outside_worktree_denied(self):
        v, why = _guard(self.root, self.wt, "Write", {"file_path": str(self.root / "main_checkout.py")})
        self.assertEqual(v, "deny")
        self.assertIn("outside this run's worktree", why)

    def test_held_file_by_repo_relative_path(self):
        other = {"task_id": "t2", "current_ticket": "E1-T9", "held": {"src/shared.py": time.time() - 60}}
        v, why = _guard(self.root, self.wt, "Edit", {"file_path": str(self.wt / "src" / "shared.py")}, [other])
        self.assertEqual(v, "deny")
        self.assertIn("E1-T9", why)
        stale = {"task_id": "t2", "held": {"src/shared.py": time.time() - H.HELD_MIN * 60 - 5}}
        self.assertEqual(_guard(self.root, self.wt, "Edit", {"file_path": "src/shared.py"}, [stale])[0], "allow")

    def test_shell_rules(self):
        deny = lambda cmd: _guard(self.root, self.wt, "Bash", {"command": cmd})[0] == "deny"
        self.assertTrue(deny("git push --force origin main"))
        self.assertTrue(deny("git push -f"))
        self.assertTrue(deny(f"rm -rf {self.root}/src"))
        self.assertTrue(deny("rm -rf ../../../"))
        self.assertFalse(deny("rm -rf build/"))
        self.assertTrue(deny(f"git -C {self.root} reset --hard HEAD~1"))
        self.assertFalse(deny("git reset --hard HEAD"))
        self.assertFalse(deny("pytest -q && git commit -am wip"))
        self.assertTrue(deny(f"Remove-Item -Recurse -Force {self.root}\\src"))
        # a drive-letter path must survive tokenising on every platform (it was eaten by shlex → "inside")
        self.assertEqual(H._shell_targets(r"rm -rf C:\Users\me\proj\src"), [r"C:\Users\me\proj\src"])
        self.assertEqual(H._shell_targets('Remove-Item -Recurse -Force "C:\\a b\\c"'), [r"C:\a b\c"])

    def test_deny_response_shape(self):
        r = H.deny_response("PreToolUse", "nope")
        self.assertEqual(r["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(r["hookSpecificOutput"]["permissionDecisionReason"], "nope")


class DecisionRegister(unittest.TestCase):
    def test_supersession_and_reopen(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            a = D.record(w, "E1-T1", "Which DB?", "postgres")
            self.assertTrue(a["status"] == "active" and not a["contradiction"])
            dup = D.record(w, "E1-T1", "which db ?", "postgres")       # fingerprint ignores case/punct
            self.assertTrue(dup.get("duplicate"))
            b = D.record(w, "E1-T1", "Which DB?", "sqlite")
            self.assertTrue(b["contradiction"])
            self.assertEqual(b["supersedes"], a["id"])
            act = D.active(w, ["E1-T1"])
            self.assertEqual([x["answer"] for x in act["active"]], ["sqlite"])
            self.assertEqual(act["reversals"][0]["was"], "postgres")
            self.assertEqual(act["reversals"][0]["now"], "sqlite")
            r = D.reopen(w, b["id"], note="revisit")
            self.assertEqual(r["status"], "reopened")
            self.assertEqual(D.active(w, ["E1-T1"])["active"], [])
            self.assertEqual(len(D.active(w, ["E1-T1"])["reopened"]), 1)
            # append-only: 2 decisions (the duplicate is not written) + 2 close records on disk
            self.assertEqual(len((w / D.REGISTER).read_text().splitlines()), 4)

    def test_legacy_rows_are_read_as_active(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d); p = w / D.REGISTER; p.parent.mkdir(parents=True)
            p.write_text(json.dumps({"ticket": "E1-T2", "question": "Q", "answer": "A", "at": "2026-01-01T00:00:00+00:00"}) + "\n")
            act = D.active(w, ["E1-T2"])["active"]
            self.assertEqual(act[0]["answer"], "A")
            self.assertEqual(act[0]["recorded_at"], "2026-01-01T00:00:00+00:00")


def _turn(agent, at, cr=0, cw=0, c1h=0, c5m=0, model="claude-sonnet-5-5"):
    return Event(task_id="t", agent=agent, type=EventType.agent_turn, ts=at.isoformat(),
                 data={"model": model, "in": 10, "out": 50, "cr": cr, "cw": cw, "c1h": c1h, "c5m": c5m})


class CacheAttribution(unittest.TestCase):
    def test_cold_ttl_and_compaction_causes(self):
        t0 = datetime(2026, 10, 20, 10, 0, tzinfo=timezone.utc)
        evs = [
            _turn("sub-1", t0, cw=20000, c5m=20000),                                   # cold
            _turn("sub-1", t0 + timedelta(minutes=2), cr=20000, cw=500, c5m=500),      # growth
            _turn("sub-1", t0 + timedelta(minutes=9), cw=20500, c5m=20500),            # 5m TTL expired → ttl
            Event(task_id="t", agent="sub-1", type=EventType.context_compact, ts=(t0 + timedelta(minutes=10)).isoformat(), data={"phase": "post"}),
            _turn("sub-1", t0 + timedelta(minutes=11), cw=9000, c5m=9000),             # after compaction
        ]
        r = C.attribute(evs, {"subagent_ttl": "5m"})
        A = r["agents"]["sub-1"]
        self.assertEqual(A["causes"]["cold"]["n"], 1)
        self.assertEqual(A["causes"]["ttl"]["n"], 1)
        self.assertEqual(A["causes"]["compaction"]["n"], 1)
        self.assertEqual(A["ttl_seen"], "5m")
        self.assertGreater(r["totals"]["miss_cost"], 0)

    def test_expiry_warns_near_ttl(self):
        now = time.time()
        # v0.23: the fleet's real shape — last_turn + cache.ttl of the agent's last write
        run = {"agents": {"manager": {"last_turn": now - 3300, "cache": {"ttl": "1h"}},
                          "sub-2": {"last_turn": now - 60, "cache": {"ttl": "5m"}},
                          "sub-3": {"last_turn": now - 600, "cache": {"ttl": ""}}}}
        ex = C.expiry(run, {"warn_pct": 80}, now=now)
        self.assertEqual(ex["manager"]["ttl"], 3600)
        self.assertTrue(ex["manager"]["warn"])
        self.assertEqual(ex["sub-2"]["ttl"], 300)
        self.assertFalse(ex["sub-2"]["warn"])
        self.assertEqual(ex["sub-3"]["ttl"], 3600)    # nothing written yet → policy default 1 h

    def test_instances_and_ttl_carry_forward(self):
        t0 = datetime(2026, 10, 20, 10, 0, tzinfo=timezone.utc)
        def tt(inst, at, **k):
            e = _turn("coder", at, **k); e.data["inst"] = inst; return e
        evs = [
            tt("tu1", t0, cw=20000, c1h=20000),                                  # cold, 1 h
            tt("tu1", t0 + timedelta(minutes=2), cr=20000),                     # read only — 1 h carries
            tt("tu1", t0 + timedelta(minutes=30), cr=20000, cw=400, c1h=400),   # 28 min gap < 1 h → growth
            tt("tu2", t0 + timedelta(minutes=31), cw=18000, c1h=18000),         # 2nd coder: cold, not prefix
        ]
        A = C.attribute(evs, {"subagent_ttl": "1h"})["agents"]["coder"]
        self.assertEqual(A["causes"]["cold"]["n"], 2)
        self.assertEqual(A["causes"]["ttl"]["n"], 0)
        self.assertEqual(A["causes"]["prefix"]["n"], 0)
        self.assertEqual(A["instances"], 2)

    def test_ttl_warn_when_policy_1h_but_5m_written(self):
        t0 = datetime(2026, 10, 20, 10, 0, tzinfo=timezone.utc)
        r = C.attribute([_turn("qa", t0, cw=9000, c5m=9000)], {"subagent_ttl": "1h"})
        self.assertEqual(r["ttl_warn"], ["qa"])


class TranscriptGroundTruth(unittest.TestCase):
    def test_summary_dedupes_messages_and_reads_cost_state(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.jsonl"
            usage = {"input_tokens": 5, "output_tokens": 7, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 50,
                     "cache_creation": {"ephemeral_1h_input_tokens": 50, "ephemeral_5m_input_tokens": 0}}
            lines = [
                {"type": "user", "timestamp": "2026-10-20T10:00:00Z", "message": {"role": "user", "content": "do the thing"}},
                {"type": "assistant", "timestamp": "2026-10-20T10:00:01Z", "message": {"id": "m1", "model": "claude-sonnet-5-5", "usage": usage,
                 "content": [{"type": "text", "text": "ok"}, {"type": "tool_use", "id": "tu1", "name": "Bash", "input": {"command": "ls"}}]}},
                {"type": "assistant", "timestamp": "2026-10-20T10:00:01Z", "message": {"id": "m1", "model": "claude-sonnet-5-5", "usage": usage,
                 "content": [{"type": "tool_use", "id": "tu2", "name": "Read", "input": {"file_path": "a"}}]}},
                {"type": "user", "timestamp": "2026-10-20T10:00:02Z", "toolUseResult": {}, "message": {"role": "user",
                 "content": [{"type": "tool_result", "tool_use_id": "tu1", "content": "x", "is_error": True}]}},
                {"type": "system", "subtype": "compact_boundary", "timestamp": "2026-10-20T10:00:03Z",
                 "compactMetadata": {"trigger": "auto", "preTokens": 150000, "postTokens": 20000, "durationMs": 1200}},
                {"type": "cost-state", "timestamp": "2026-10-20T10:00:04Z", "totalCostUSD": 0.42,
                 "modelUsage": {"claude-sonnet-5-5": {"costUSD": 0.42, "inputTokens": 5, "outputTokens": 7}}},
            ]
            p.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
            s = T.summary(p)
            self.assertEqual(s["turns"], 1)            # same message id counted once
            self.assertEqual(s["tool_calls"], 2)
            self.assertEqual(s["tool_errors"], 1)
            self.assertEqual(s["prompts"], 1)
            self.assertEqual(s["compactions"][0]["pre"], 150000)
            self.assertEqual(s["claude_code"]["cost_usd"], 0.42)
            self.assertEqual(s["by_model"]["claude-sonnet-5-5"]["cw_1h"], 50)
            evs = T.to_events(p, "replay-1")
            self.assertEqual(evs[0]["type"], "agent.started")
            self.assertIn("agent.turn", {e["type"] for e in evs})
            self.assertEqual(evs[-1]["type"], "task.completed")


if __name__ == "__main__":
    unittest.main()
