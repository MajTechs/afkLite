"""v0.71 pro: PC-wide coordinator (shared cap, priority order, reservations, stale projects, routes, auto-continue hook)."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agentickit import coord as C


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {"AGENTICKIT_COORD_DIR": self.dir})
        self.env.start()
        self.a, self.b, self.c = (Path(tempfile.mkdtemp()) for _ in range(3))

    def tearDown(self):
        self.env.stop()


class Cap(Base):
    def test_cap_counts_live_runs_everywhere(self):
        C.beat(self.a, 7777, live=1, wants=0)
        C.beat(self.b, 7783, live=1, wants=0)
        ok, why = C.may_start(self.c)
        self.assertFalse(ok); self.assertIn("cap of 2", why)
        C.set_cap(3)
        self.assertTrue(C.may_start(self.c)[0])
        self.assertFalse(C.may_start(self.c)[0])          # the reservation took the last slot

    def test_alone_on_the_pc_is_never_held(self):
        C.beat(self.a, 7777, live=5, wants=2)
        self.assertEqual(C.may_start(self.a), (True, ""))

    def test_reservation_is_used_up_by_the_heartbeat(self):
        C.beat(self.b, 7783, live=0, wants=0)
        C.beat(self.a, 7777, live=0, wants=1)
        self.assertTrue(C.may_start(self.a)[0])
        self.assertEqual(C.overview()["used"], 1)            # reserved
        C.beat(self.a, 7777, live=1, wants=0)                # the run showed up
        self.assertEqual(C.overview()["used"], 1)            # not counted twice

    def test_stale_project_drops_out(self):
        C.beat(self.a, 7777, live=2, wants=0)
        self.assertFalse(C.may_start(self.b)[0])
        ps = C._read("projects.json", {}); ps[C.pid_of(self.a)]["at"] = time.time() - 120; C._write("projects.json", ps)
        self.assertTrue(C.may_start(self.b)[0])


class Priority(Base):
    def test_higher_priority_takes_free_slots_first(self):
        C.beat(self.a, 7777, live=0, wants=2)                # registers first → rank 1
        C.beat(self.b, 7783, live=0, wants=1)
        ok, why = C.may_start(self.b)
        self.assertFalse(ok); self.assertIn("higher-priority", why)
        C.beat(self.a, 7777, live=0, wants=1)                # A wants one: one slot left for B
        self.assertTrue(C.may_start(self.b)[0])
        C.set_order([C.pid_of(self.b), C.pid_of(self.a)])
        self.assertEqual([p["name"] for p in C.overview()["projects"]][:2], [self.b.name, self.a.name])

    def test_idle_higher_project_does_not_block(self):
        C.beat(self.a, 7777, live=0, wants=0)
        C.beat(self.b, 7783, live=0, wants=1)
        self.assertTrue(C.may_start(self.b)[0])

    def test_wants_from_auto_continue_status(self):
        st = {"state": "active", "next": {"main": "E1-T1", "small": "E2-T1"}, "running": {"main": None, "small": {"ticket": "E2-T0"}}}
        self.assertEqual(C.wants_of(st), 1)
        self.assertEqual(C.wants_of({**st, "state": "paused"}), 0)


class Wiring(Base):
    def test_routes_and_hook(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from types import SimpleNamespace as NS
        from agentickit.plugins import coordinator as P
        app = FastAPI()
        P.register(app, NS(workdir=self.a, me=lambda r: "", extra={}))
        c = TestClient(app)
        C.beat(self.a, 7777, 0, 0); C.beat(self.b, 7783, 0, 0)
        d = c.get("/api/coord").json()
        self.assertEqual((d["cap"], d["me"], len(d["projects"])), (2, C.pid_of(self.a), 2))
        self.assertEqual(c.post("/api/coord/cap", json={"cap": 9}).status_code, 400)
        self.assertEqual(c.post("/api/coord/cap", json={"cap": 1}).json()["cap"], 1)
        self.assertEqual(c.post("/api/coord/order", json={"order": [C.pid_of(self.b)]}).json()["order"][0], C.pid_of(self.b))
        src = (Path(C.__file__).parent / "autocontinue.py").read_text(encoding="utf-8")
        self.assertIn('"runs.auto_hold"', src)
        from agentickit import features as F
        self.assertEqual(F.BY_ID["coordinator"].tier, "pro")
        html = (Path(P.__file__).parent / "panel.html").read_text(encoding="utf-8")
        self.assertIn('id="prjv"', html)


if __name__ == "__main__":
    unittest.main()
