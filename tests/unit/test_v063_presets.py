"""v0.63 core: model presets, the picker's catalog, the per-ticket estimate, saving a role onto a provider."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS

from agentickit import model_presets as MP
from agentickit.model_routing import load_table, merge_table_edit, resolve, table_path


def _w(local: bool = False) -> Path:
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    if local:
        (w / ".agentickit" / "providers.json").write_text(json.dumps(
            {"list": [{"id": "llama", "kind": "ollama", "model": "qwen3-coder:30b", "window": 128000}], "roles": {}}), encoding="utf-8")
    return w


class Log:
    def __init__(self, evs):
        self.evs = evs

    def events_of_type_since(self, types, since, limit=0):
        return [e for e in self.evs if e.type in types]


def _turn(task, agent, model, inp=0, out=0):
    return NS(type="agent.turn", task_id=task, agent=agent, data={"model": model, "in": inp, "out": out})


class Presets(unittest.TestCase):
    def test_fresh_project_is_balanced_and_local_needs_a_local_model(self):
        v = MP.view(_w())
        by = {p["id"]: p for p in v["presets"]}
        self.assertTrue(by["balanced"]["current"])
        self.assertFalse(by["max"]["current"])
        self.assertFalse(by["local"]["available"]); self.assertEqual(by["local"]["why"], "needs a local model")
        self.assertEqual(v["tickets"], 0); self.assertIsNone(by["saver"]["est"])

    def test_saver_never_puts_haiku_on_a_no_haiku_role(self):
        sv = next(p for p in MP.view(_w())["presets"] if p["id"] == "saver")
        for r in MP.NEVER_HAIKU:
            if r in sv["models"]:
                self.assertNotIn("haiku", sv["models"][r].values(), r)
        self.assertEqual(sv["models"]["researcher"]["light"], "haiku")

    def test_local_first_resolves_to_the_local_provider(self):
        w = _w(local=True)
        lp = next(p for p in MP.view(w)["presets"] if p["id"] == "local")
        self.assertTrue(lp["available"])
        self.assertEqual(lp["providers"]["coder"], "llama"); self.assertEqual(lp["providers"]["reviewer"], "")

    def test_applying_a_preset_round_trips_through_the_table(self):
        w = _w()
        mx = next(p for p in MP.view(w)["presets"] if p["id"] == "max")
        merged = merge_table_edit(load_table(w), MP.table_edit(mx["models"], mx["effort"], mx["heavy_pool"]))
        table_path(w).write_text(json.dumps(merged), encoding="utf-8")
        v = MP.view(w)
        self.assertTrue(next(p for p in v["presets"] if p["id"] == "max")["current"])
        self.assertIn("pricing", load_table(w))                              # the rest of models.json kept
        self.assertIn("architect", resolve(w, "light")["skip"])              # "skip" became null

    def test_estimate_prices_logged_tokens_at_the_preset_models(self):
        w = _w(local=True)
        evs = [NS(type="router.decided", task_id="t1", agent="manager", data={"tier": "standard"}),
               _turn("t1", "coder", "claude-opus-5-5", 1_000_000, 0), _turn("t2", "coder", "claude-opus-5-5", 1_000_000, 0)]
        v = MP.view(w, Log(evs))
        by = {p["id"]: p for p in v["presets"]}
        self.assertEqual(v["tickets"], 2)
        self.assertEqual(by["max"]["est"], 4.0)        # opus $4 / M input, 2 M over 2 tickets
        self.assertEqual(by["saver"]["est"], 2.0)      # sonnet $2
        self.assertEqual(by["local"]["est"], 0.0)      # coder on the local model
        self.assertEqual(v["est_now"], by["balanced"]["est"])

    def test_estimate_reads_the_real_event_log(self):
        from agentickit.events import EventLog
        from agentickit.models import Event, EventType
        w = _w()
        log = EventLog(w / "e.db")
        log.append(Event(task_id="t1", agent="manager", type=EventType.router_decided, data={"tier": "light"}))
        log.append(Event(task_id="t1", agent="coder", type=EventType.agent_turn, data={"model": "sonnet", "in": 1_000_000}))
        v = MP.view(w, log)
        self.assertEqual(v["tickets"], 1)
        self.assertEqual(next(p for p in v["presets"] if p["id"] == "max")["est"], 4.0)   # light coder: @heavy under Max


class UserPresets(unittest.TestCase):
    def test_save_survives_a_grid_save_and_delete(self):
        w = _w()
        now = MP.view(w)["now"]
        pr = MP.save_user(w, "  My   mix ", now["models"], now["effort"], "fable", {})
        self.assertEqual(pr["id"], "u-my-mix")
        table_path(w).write_text(json.dumps(merge_table_edit(load_table(w), {"heavy_pool": "opus"})), encoding="utf-8")
        mine = [p for p in MP.view(w)["presets"] if p["user"]]
        self.assertEqual([p["name"] for p in mine], ["My mix"])
        self.assertTrue(MP.delete_user(w, "u-my-mix")); self.assertFalse(MP.delete_user(w, "u-my-mix"))
        MP.save_user(w, "gone", now["models"], now["effort"], "opus", {"coder": "llama"})
        self.assertEqual(next(p for p in MP.view(w)["presets"] if p["id"] == "u-gone")["why"], "needs provider llama")
        with self.assertRaises(ValueError):
            MP.save_user(w, " ", {}, {}, "opus", {})


class ProviderRoles(unittest.TestCase):
    def test_set_and_clear_and_reject(self):
        w = _w(local=True)
        self.assertEqual(MP.set_provider_roles(w, {"coder": "llama"}), [])
        self.assertEqual(MP.current_providers(w), {"coder": "llama"})
        self.assertTrue(MP.set_provider_roles(w, {"coder": "nope"}))
        self.assertTrue(MP.set_provider_roles(w, {"librarian": "llama"}))
        self.assertEqual(MP.set_provider_roles(w, {"coder": ""}), [])
        self.assertEqual(MP.current_providers(w), {})

    def test_catalog(self):
        c = MP.catalog(_w(local=True))
        self.assertEqual([a["id"] for a in c["aliases"]], ["fable", "opus", "sonnet", "haiku"])
        self.assertEqual(c["aliases"][1]["in"], 4.0)
        self.assertTrue(c["providers"][0]["local"]); self.assertEqual(c["providers"][0]["in"], 0.0)
        self.assertIn("coder", c["provider_roles"]); self.assertIn("reviewer", c["never_haiku"])


if __name__ == "__main__":
    unittest.main()
