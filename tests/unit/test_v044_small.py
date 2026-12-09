"""v0.44: ablation settings and the merge-time days filter."""
import json
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from agentickit import githooks, providers as pv
from agentickit.events import EventLog
from agentickit.models import Event, EventType


def _w(cfg=""):
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    if cfg:
        (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


if __name__ == "__main__":
    unittest.main()


class Small(unittest.TestCase):
    def test_ablate_setting(self):
        from agentickit import pipeline
        w = _w("pipeline:\n  ablate: [craft, lang, nonsense]\n")
        self.assertEqual(pipeline.settings(w)["ablate"], {"craft", "lang"})
        self.assertEqual(pipeline.settings(_w())["ablate"], set())
        w2 = _w("pipeline:\n  ablate: pack\n")
        self.assertEqual(pipeline.settings(w2)["ablate"], {"pack"})

    def test_days_filter_uses_merge_time(self):
        from agentickit import outcomes as oc
        w = _w()
        rows = [{"ticket": "A-T1", "at": "2026-10-27T01:00:00", "merged_at": "2020-01-01T00:00:00+00:00", "checks": {"first_ok": None, "failed": []},
                 "reviews": [], "models": {}, "rework": 0, "runs": 1, "cost": 1.0},
                {"ticket": "A-T2", "at": "2026-10-27T01:00:00", "merged_at": __import__("datetime").datetime.now().astimezone().isoformat(),
                 "checks": {"first_ok": None, "failed": []}, "reviews": [], "models": {}, "rework": 0, "runs": 1, "cost": 2.0}]
        (w / ".agentickit" / "outcomes.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        self.assertEqual(oc.summary(w, 30)["tickets"], 1)
        self.assertEqual(oc.summary(w)["tickets"], 2)
