"""v0.74.3: the plan card's usage check — one per PC every 2 min, shared, backs off on 429, never hides old numbers —
and the one-click price table update."""
import json
import os
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from agentickit import plan as P
from agentickit import model_routing as M

RAW = {"five_hour": {"utilization": 40, "resets_at": "2099-01-01T00:00:00+00:00"},
       "seven_day": {"utilization": 20, "resets_at": "2099-01-05T00:00:00+00:00"}}


class Plan(unittest.TestCase):
    def setUp(self):
        self.h = tempfile.mkdtemp(); os.environ["AGENTICKIT_HOME"] = self.h
        P._cache.update(at=0.0, data=None, error="", raw=None); P._HIST.clear()
        self.cred = mock.patch.object(P, "_read_credentials", return_value={"accessToken": "x", "subscriptionType": "max"})
        self.cred.start()

    def tearDown(self):
        self.cred.stop(); os.environ.pop("AGENTICKIT_HOME", None)

    def test_shared_copy_means_one_check_per_pc(self):
        calls = []
        with mock.patch.object(P, "_fetch", side_effect=lambda t: calls.append(1) or RAW):
            P.refresh()
            P._cache.update(at=0.0, data=None)     # a second daemon on this PC
            s = P.refresh()
        self.assertEqual(len(calls), 1)
        self.assertTrue(s["available"])
        self.assertTrue((Path(self.h) / "plan_cache.json").is_file())

    def test_429_backs_off_and_keeps_old_numbers(self):
        with mock.patch.object(P, "_fetch", return_value=RAW):
            P.refresh()
        st = json.loads((Path(self.h) / "plan_cache.json").read_text()); st["at"] = time.time() - 999
        (Path(self.h) / "plan_cache.json").write_text(json.dumps(st))
        err = urllib.error.HTTPError(P.USAGE_URL, 429, "Too Many Requests", {"Retry-After": "600"}, None)
        calls = []

        def boom(t):
            calls.append(1); raise err
        with mock.patch.object(P, "_fetch", side_effect=boom):
            s = P.refresh(); s2 = P.refresh()
        self.assertEqual(len(calls), 1)                        # the second poll waits out the back-off
        self.assertTrue(s["available"] and s2["available"])   # the old numbers stay on the card
        self.assertIn("rate-limited", s["error"]); self.assertIn("10 min", s["error"])

    def test_restart_shows_last_numbers_without_a_check(self):
        with mock.patch.object(P, "_fetch", return_value=RAW):
            P.refresh()
        P._cache.update(at=0.0, data=None, error="")
        with mock.patch.object(P, "_fetch", side_effect=AssertionError("no check needed")):
            self.assertTrue(P.refresh()["available"])

    def test_poll_is_two_minutes(self):
        self.assertEqual(P.POLL_S, 600)


class Prices(unittest.TestCase):
    def test_diff_and_refresh_keep_custom_rows(self):
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        t = json.loads(json.dumps(M.DEFAULT_TABLE))
        for r in t["pricing"]:
            if r["match"] == "haiku":
                r["window"] = 200000
        t["pricing"].append({"match": "my-model", "custom": True, "in": 0, "out": 0, "window": 32000})
        (w / ".agentickit" / "models.json").write_text(json.dumps(t))
        d = M.pricing_diff(w)
        self.assertEqual(d, [{"match": "haiku", "changes": {"window": [200000, 1000000]}}])
        self.assertEqual(M.pricing_refresh(w)["kept"], ["my-model"])
        self.assertEqual(M.pricing_diff(w), [])
        self.assertTrue(list((w / ".agentickit").glob("models.before-prices-*.json")))


if __name__ == "__main__":
    unittest.main()
