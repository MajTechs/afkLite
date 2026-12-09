"""v0.63.1 core: lesson checks (derive, scan added lines, merge row, suggest / answer) and rework-aware preset estimates."""
import json
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from agentickit import lessonchecks as LC
from agentickit import model_presets as MP


def _repo():
    r = Path(tempfile.mkdtemp())
    g = lambda *a: subprocess.run(["git", "-C", str(r), *a], capture_output=True, text=True)  # noqa: E731
    g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
    (r / ".agentickit").mkdir()
    (r / ".agentickit" / ".gitignore").write_text("lesson-checks.json\n", encoding="utf-8")
    (r / "svc" / "wallet").mkdir(parents=True)
    (r / "svc" / "wallet" / "pay.py").write_text("def pay():\n    with db.tx():\n        wallets.update(1)\n", encoding="utf-8")
    (r / "BACKLOG.md").write_text("## E1 — Pay\n- E1-T1 | todo | P1 | Pay | deps: -\n", encoding="utf-8")
    g("add", "-A"); g("commit", "-qm", "a"); g("checkout", "-qb", "feat")
    return r, g


class Derive(unittest.TestCase):
    def test_negative_and_wrap_and_none(self):
        self.assertEqual(LC.derive("Never call `eval(` in `src/`"), {"flag": "eval(", "regex": False, "unless": "", "within": 10, "glob": "src/**"})
        d = LC.derive("Wrap writes to `wallets` in `db.tx()` in `svc/wallet/`")
        self.assertEqual((d["flag"], d["unless"], d["glob"]), ("wallets", "db.tx(", "svc/wallet/**"))
        self.assertIsNone(LC.derive("Retry the provider at most 3 times with backoff"))


class Scan(unittest.TestCase):
    def test_only_added_lines_unless_and_modes(self):
        r, g = _repo()
        c = LC.add(r, "L1", "wrap", {"flag": "wallets.update(", "unless": "db.tx(", "within": 5, "glob": "svc/wallet/**"})
        (r / "svc" / "wallet" / "top.py").write_text("def top():\n    wallets.update(2)\n", encoding="utf-8")
        g("add", "-A"); g("commit", "-qm", "top"); g("checkout", "-q", "main")
        row = LC.gate_row(r, r, "feat", ticket="E1-T2")
        self.assertTrue(row["ok"]); self.assertTrue(row["warn"]); self.assertIn("svc/wallet/top.py:2", row["detail"])
        self.assertNotIn("pay.py", row["detail"])                                   # old code is not blamed
        LC.gate_row(r, r, "feat", ticket="E1-T2")
        self.assertEqual(LC.load(r)["checks"][0]["stats"]["flagged"], 1)            # once per ticket
        LC.update(r, c["id"], {"mode": "block"})
        self.assertFalse(LC.gate_row(r, r, "feat")["ok"])
        LC.update(r, c["id"], {"mode": "off"})
        self.assertIsNone(LC.gate_row(r, r, "feat"))
        with self.assertRaises(ValueError):
            LC.update(r, c["id"], {"flag": "(", "regex": True})
        self.assertEqual(LC.hits_on(r, {"flag": "wallets.update(", "unless": "db.tx(", "within": 5, "glob": "svc/wallet/**"}), 0)


class Suggest(unittest.TestCase):
    def _lessons(self):
        return [{"id": "L1", "text": "Never call `eval(` in `src/`", "tickets": ["A-1", "A-2", "A-3"]},
                {"id": "L2", "text": "Retry the provider at most 3 times", "tickets": ["A-1", "A-2", "A-3", "A-4"]},
                {"id": "L3", "text": "Use `x(`", "tickets": ["A-1", "A-2", "A-3"]},
                {"id": "L4", "text": "Only twice `y(`", "tickets": ["A-1", "A-2"]}]

    def test_quota_answers_and_never(self):
        r, _ = _repo()
        now = datetime(2026, 11, 2)
        with mock.patch("agentickit.ext.call", return_value=self._lessons()):
            cs = LC.candidates(r, now)
            self.assertEqual([c["lesson"] for c in cs], ["L2", "L1"])                  # 2 a week, most tickets first; L4 too few
            for c in cs:
                LC.mark_suggested(r, c, now)
            self.assertEqual(LC.candidates(r, now), [])
            card = LC.card(r, cs[1], now)
            self.assertEqual(card["options"][0], "add pattern check (warn)"); self.assertIn("eval(", card["found"])
            self.assertEqual(LC.card(r, cs[0], now)["options"][0], "make a ticket: write a test")
            self.assertEqual(LC.answer(r, card["id"], "add pattern check (warn)")["lesson_check"], "added")
            self.assertEqual(LC.load(r)["checks"][0]["mode"], "warn")
            t = LC.answer(r, LC.card_id("L2", "2026-W45"), "make a ticket: write a test")
            self.assertIn(t["ticket"], (r / "BACKLOG.md").read_text(encoding="utf-8"))
            self.assertEqual(LC.answer(r, LC.card_id("L3"), "never for this lesson")["lesson_check"], "never")
            self.assertNotIn("L3", [c["lesson"] for c in LC.candidates(r, datetime(2026, 11, 20))])

    def test_not_now_comes_back_next_week(self):
        r, _ = _repo()
        with mock.patch("agentickit.ext.call", return_value=self._lessons()[:1]):
            c = LC.candidates(r, datetime(2026, 11, 2))[0]
            LC.mark_suggested(r, c, datetime(2026, 11, 2))
            LC.answer(r, LC.card(r, c)["id"], "not now")
            self.assertEqual(LC.candidates(r, datetime.now()), [])
            self.assertEqual(len(LC.candidates(r, datetime(2027, 1, 20))), 1)


class Rework(unittest.TestCase):
    def test_estimate_includes_rework_per_coder_model(self):
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        evs = []
        for k in range(10):   # 5 tickets on opus (no rework), 5 on sonnet (1 round each)
            t, m = f"t{k}", ("claude-opus-5-5" if k < 5 else "claude-sonnet-5-5")
            evs += [NS(type="router.decided", task_id=t, agent="manager", data={"tier": "standard"}),
                    NS(type="agent.started", task_id=t, agent="coder", data={}),
                    NS(type="agent.turn", task_id=t, agent="coder", data={"model": m, "in": 1_000_000})]
            if k >= 5:
                evs += [NS(type="agent.started", task_id=t, agent="reviewer", data={}), NS(type="agent.started", task_id=t, agent="coder", data={})]
        log = NS(events_of_type_since=lambda types, since, limit=0: [e for e in evs if e.type in types])
        h = MP._history(w, log)
        self.assertEqual(MP.rework_rates(h), {"opus": 0.0, "sonnet": 1.0})
        v = MP.view(w, log)
        by = {p["id"]: p for p in v["presets"]}
        # Saver: every ticket's coder on sonnet → the opus tickets get the sonnet rework (×2): (5·2·2 + 5·2) / 10
        self.assertEqual(by["saver"]["est"], 3.0); self.assertEqual(by["saver"]["rework"]["rate"], 1.0)
        # Max: coder on opus → the sonnet tickets lose their rework (÷2): (5·4 + 5·4/2) / 10
        self.assertEqual(by["max"]["est"], 3.0); self.assertEqual(by["max"]["rework"]["fams"], ["opus"])

    def test_unknown_model_says_so(self):
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        evs = [NS(type="agent.turn", task_id="t1", agent="coder", data={"model": "claude-sonnet-5-5", "in": 1000})]
        log = NS(events_of_type_since=lambda types, since, limit=0: [e for e in evs if e.type in types])
        mx = next(p for p in MP.view(w, log)["presets"] if p["id"] == "max")
        self.assertEqual(mx["rework"]["missing"], ["opus"]); self.assertIsNone(mx["rework"]["rate"])


if __name__ == "__main__":
    unittest.main()
