"""v0.80.21 (audit: without Claude = no Claude anywhere · choices that stick · plan limit, one owner)."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _support import write

from agentickit import cliagents, diagnosis, extensions, failsafe, summaries


def _w(cfg: str = "") -> Path:
    w = Path(tempfile.mkdtemp())
    write(w / ".agentickit" / "config.yaml", cfg or "x: 1\n")
    return w


class NoClaudeAnywhere(unittest.TestCase):
    def test_helper_calls_follow_the_side_route(self):
        w = _w()
        with mock.patch("agentickit.summaries._pick_ollama", return_value=""), mock.patch("shutil.which", return_value="claude"):
            with mock.patch.object(cliagents, "side_route", return_value=("off", None)):
                self.assertEqual(summaries.pick_model("", "haiku", w), "")              # run summaries / librarian: none
                self.assertEqual(summaries.once(w, "p"), "")                            # diagnosis
                with self.assertRaises(RuntimeError):                                   # skill review
                    asyncio.run(extensions.review(w, "x") if False else _review_off(w))
            with mock.patch.object(cliagents, "side_route", return_value=("tool", ("cursor", ""))), \
                    mock.patch.object(cliagents, "side_text_blocking", return_value=" a line "):
                self.assertEqual(summaries.pick_model("", "haiku", w), summaries.SIDE)
                self.assertEqual(summaries.generate(summaries.SIDE, "p"), "a line")
                self.assertEqual(summaries.once(w, "p"), "a line")
            with mock.patch.object(cliagents, "side_route", return_value=("claude", None)):
                self.assertEqual(summaries.pick_model("", "haiku", w), summaries.HAIKU)

    def test_diagnosis_uses_the_route(self):
        w = _w()
        with mock.patch.object(diagnosis, "build_case", return_value="case"), \
                mock.patch.object(summaries, "once", return_value="ROOT: x\n## Next run\n- y") as m:
            r = diagnosis.run(w, None, "t1", "T-1", "handoff", {})
        self.assertEqual(m.call_args[0][0], w); self.assertEqual(r["root"], "x")


async def _review_off(w):
    st = {"staged": {"x": {"kind": "skill", "scan": {"name": "s"}}}}
    with mock.patch.object(extensions, "_state", return_value=st), mock.patch.object(extensions, "review_prompt", return_value="p"):
        return await extensions.review(w, "x")


class ChoicesStick(unittest.TestCase):
    def test_every_preset_switches_to_kit_merge(self):
        for preset in ("all", "codes", "reviews"):
            w = _w("git:\n  merge_mode: agent\n")
            said = cliagents.choose(w, "cursor", preset)
            from agentickit.config_file import merge_mode
            self.assertEqual(merge_mode(w), "kit", preset); self.assertTrue(any("kit" in x for x in said))

    def test_the_feature_switch_really_turns_it_off(self):
        w = _w("cli_agents:\n  enabled: true\n  default:\n    tool: cursor\nfeatures:\n  cli_agents: false\n")
        s = cliagents.settings(w)
        self.assertFalse(s["enabled"]); self.assertIsNone(s["default"]); self.assertIsNone(cliagents.for_role(w, "coder"))

    def test_this_ticket_on_a_tool_is_kept_for_its_reruns(self):
        import inspect
        from agentickit import native
        src = inspect.getsource(native.NativeRunner._run)
        self.assertIn('_sst.data["run_on"] = str(model)', src); self.assertIn('model = str(_sst.data["run_on"])', src)


class PlanLimitOneOwner(unittest.TestCase):
    def test_the_pause_stands_aside_only_when_the_fallback_takes_over_first(self):
        w = _w("fallback:\n  enabled: true\n  base_url: http://gw\n  near_limit_pct: 90\n")
        self.assertTrue(failsafe.takes_over(w, 95))
        w = _w("fallback:\n  enabled: true\n  base_url: http://gw\n  near_limit_pct: 98\n")
        self.assertFalse(failsafe.takes_over(w, 95))                       # would leave 95–98 % with nobody acting
        w = _w("fallback:\n  enabled: true\n  base_url: http://gw\n  near_limit_pct: 90\n  triggers:\n    near_limit: false\n")
        self.assertFalse(failsafe.takes_over(w, 95))
        self.assertFalse(failsafe.takes_over(_w(), 95))                    # no fallback


if __name__ == "__main__":
    unittest.main()
