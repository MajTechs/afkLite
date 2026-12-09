"""learnings (plugin) tests split out of test_v027.py in v0.62.1 — dropped with the feature by `afk strip`."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agentickit import brainlive as BL
from agentickit import learnstore as LST
from agentickit.events import EventLog
from agentickit.models import Event, EventType, Task


def _td():
    return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)


def _call(log, task, agent, tool, path):
    log.append(Event(task_id=task, agent=agent, type=EventType.tool_called,
                     data={"tool": tool, "input": json.dumps({"file_path": path})}))


if __name__ == "__main__":
    unittest.main()


class LearningsGate(unittest.TestCase):
    """v0.27.1: a LEARNING line is a claim until a second ticket repeats it or you verify it."""

    def test_proposed_then_verified(self):
        from agentickit import brain as B
        with _td() as d:
            w = Path(d); (w / ".brain" / "wiki").mkdir(parents=True)
            (w / ".agentickit").mkdir(); (w / ".agentickit" / "config.yaml").write_text("brain:\n  auto_accept: false\n", encoding="utf-8")   # v0.59: the old gate
            lf = w / ".brain" / "wiki" / "learnings.md"
            self.assertEqual(LST.record_learnings(w, "E1-T1", "done\nLEARNING: run ctest serially on Windows, the net fixture races\n"), 1)
            self.assertFalse(lf.exists())                                            # held, not filed
            self.assertIn("run ctest serially", (w / ".brain" / "wiki" / "learnings-proposed.md").read_text(encoding="utf-8"))
            LST.record_learnings(w, "E1-T1", "LEARNING: run ctest serially on Windows, the net fixture races")   # same ticket again: still 1
            self.assertEqual(LST.load_proposals(w)["items"][0]["state"], "proposed")
            LST.record_learnings(w, "E1-T5", "LEARNING: on Windows run ctest serially — the net fixture races under -j")  # another ticket, same lesson
            it = LST.load_proposals(w)["items"]; self.assertEqual(len(it), 1); self.assertEqual(it[0]["state"], "verified")
            self.assertIn("E1-T1, E1-T5", lf.read_text(encoding="utf-8"))
            LST.record_learnings(w, "E1-T6", "LEARNING: prefer pnpm over npm in this repo")
            other = [i for i in LST.load_proposals(w)["items"] if "pnpm" in i["text"]][0]
            self.assertEqual(LST.decide(w, other["id"], False)["state"], "rejected")
            self.assertNotIn("pnpm", lf.read_text(encoding="utf-8"))
            LST.record_learnings(w, "E1-T7", "LEARNING: always pin the toolchain version")
            pin = [i for i in LST.load_proposals(w)["items"] if "toolchain" in i["text"]][0]
            LST.decide(w, pin["id"], True); self.assertIn("always pin the toolchain", lf.read_text(encoding="utf-8"))

    def test_gate_off_files_at_once(self):
        from agentickit import brain as B
        with _td() as d:
            w = Path(d); (w / ".agentickit").mkdir(); (w / ".agentickit" / "config.yaml").write_text("brain:\n  learnings_gate: \"off\"\n", encoding="utf-8")
            self.assertEqual(LST.record_learnings(w, "E1-T1", "LEARNING: x y z lesson"), 1)
            self.assertIn("x y z lesson", (w / ".brain" / "wiki" / "learnings.md").read_text(encoding="utf-8"))


