"""v0.84.0 pipeline.mode is standard (default) / strong / kit (legacy); lean, auto and manager were retired and run as
standard; standard and strong fix the core preset and set the effort."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentickit import pipeline as PL
from agentickit.plugins.core_v2 import flow as F
from agentickit.settings_schema import FIELDS

from test_v082_core_mode import builder, _go
from test_v08075_lean_proof import Checks, _ledger


def _w(d, cfg):
    w = Path(d)
    (w / ".agentickit").mkdir(exist_ok=True)
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


class Resolve(unittest.TestCase):
    def test_values(self):
        self.assertEqual(PL.resolve_mode(None), ("core", "standard", ""))
        self.assertEqual(PL.resolve_mode("strong"), ("core", "strong", ""))
        self.assertEqual(PL.resolve_mode("kit"), ("kit", "", ""))
        self.assertEqual(PL.resolve_mode("core"), ("core", "", ""))
        self.assertEqual(PL.resolve_mode("lean-legacy"), ("lean", "", ""))
        for old in ("lean", "auto", "manager"):
            self.assertEqual(PL.resolve_mode(old), ("core", "standard", old))
        self.assertEqual(PL.resolve_mode("turbo")[2], "turbo (unknown)")


class CoreSettings(unittest.TestCase):
    def test_standard_is_lite_by_tier_and_strong_is_lean_on_high(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            s = F.settings(_w(d, "core:\n  preset: full\n"))           # the mode wins over a hand-set preset
            self.assertEqual((s["preset"], s["spec"], s["advisor"]), ("lite", "off", "on"))
            self.assertEqual(s["effort"], {"light": "low", "standard": "medium", "full": "high"})
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            s = F.settings(_w(d, "pipeline:\n  mode: strong\n"))
            self.assertEqual((s["preset"], s["builder_model"], s["advisor"]), ("lean", "opus", "off"))
            self.assertEqual(set(s["effort"].values()), {"high"})

    def test_effort_choices(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            s = F.settings(_w(d, "pipeline:\n  mode: standard\n  standard_effort: xhigh\n"))
            self.assertEqual(set(s["effort"].values()), {"xhigh"})
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            s = F.settings(_w(d, "pipeline:\n  mode: strong\n  strong_effort: tier\n"))
            self.assertEqual(s["effort"]["light"], "low")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            s = F.settings(_w(d, "pipeline:\n  mode: standard\n  standard_effort: ludicrous\n"))
            self.assertEqual(s["effort"]["light"], "low")             # unknown → by tier

    def test_hand_set_core_keeps_its_preset(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            self.assertEqual(F.settings(_w(d, "pipeline:\n  mode: core\ncore:\n  preset: full\n"))["preset"], "full")


class Flow(unittest.TestCase):
    def test_retired_mode_runs_standard_and_says_so(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            from test_v08075_lean_proof import _repo
            w = _repo(d, "git:\n  merge_mode: kit\npipeline:\n  mode: auto\nproof:\n  contract: off\n  mutation: off\n")
            out, r = _go(w, {"coder": [builder()]}, checks=Checks([True] * 4))
            self.assertEqual([c[0] for c in r.calls], ["coder"])
            self.assertEqual(r.kw[0][1].get("extra_args"), ["--advisor", "opus"])
            self.assertIn("pipeline.mode auto was retired in v0.84.0", _ledger(w))
            self.assertIn("core lite: standard", _ledger(w))

    def test_strong_runs_the_strong_model_alone_at_high(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            from test_v08075_lean_proof import _repo
            w = _repo(d, "git:\n  merge_mode: kit\npipeline:\n  mode: strong\nproof:\n  contract: off\n  mutation: off\n")
            out, r = _go(w, {"coder": [builder()]}, checks=Checks([True] * 4))
            self.assertEqual(r.calls[0][:2], ("coder", "opus"))
            self.assertEqual(r.calls[0][3], "high")
            self.assertEqual(r.kw[0][1].get("agent_def"), "builder-lean")


class Schema(unittest.TestCase):
    def test_settings_page(self):
        by = {f["path"]: f for f in FIELDS}
        self.assertEqual(by["pipeline.mode"]["default"], "standard")
        self.assertEqual(by["pipeline.strong_effort"]["choices"], ["tier", "low", "medium", "high", "xhigh", "max"])
        for p in ("pipeline.lean_model", "pipeline.review_heavy", "pipeline.manager_tiers", "pipeline.language_lenses"):
            self.assertEqual(by[p]["tab"], "legacy", p)
        self.assertEqual(by["pipeline.resume_session"]["tab"], "budget")


if __name__ == "__main__":
    unittest.main()


class PlanPauseRace(unittest.TestCase):
    """v0.84.0 the plan guard paused the queue between the start check and the run's start: the run waits, spends nothing."""

    def test_a_run_that_starts_into_a_plan_pause_waits(self):
        import asyncio
        from test_v0802_holds import _repo as _hrepo, RunnerHold
        from _support import board_status
        from agentickit import holds
        w = _hrepo("queue:\n  paused: true\n  paused_by: plan\n")
        h = RunnerHold(); r, log = h._runner(w); t = h._task()
        asyncio.run(r.run(t, "p", "m"))
        self.assertEqual(t.artifacts["waiting"]["kind"], "limit")
        self.assertEqual(board_status(w, "E1-T1"), "todo")
        self.assertIn("pause point", holds.get(w, "E1-T1")["reason"])
        self.assertNotIn("agent.started", h._types(log, t.id))

    def test_a_pause_you_set_is_not_this_hold(self):
        from test_v0802_holds import _repo as _hrepo
        from agentickit.native import _plan_paused
        self.assertFalse(_plan_paused(_hrepo("queue:\n  paused: true\n")))
        self.assertTrue(_plan_paused(_hrepo("queue:\n  paused: true\n  paused_by: plan\n")))


class ShareBuild(unittest.TestCase):
    """v0.84.1 the share profile and the share edition."""

    @unittest.skipUnless(__import__("agentickit.strip", fromlist=["PROFILES"]).PROFILES.get("share"),
                         "the profile lives in the kit's own checkout (tools/share), not in the shared copy")
    def test_profile(self):
        from agentickit import strip as S
        ids = S.profile_ids("share")
        for k in ("core_v2", "brain", "needs_triage", "attention", "learnings", "extensions", "intake", "coordinator",
                  "assistant", "cli_agents"):
            self.assertIn(k, ids)
        for k in ("reactor", "governance", "judge", "remote", "sovereign", "roi", "data_guard", "integrity"):
            self.assertNotIn(k, ids)
        self.assertEqual(S.audit_ids(ids), {k: [] for k in S.audit_ids(ids)})   # nothing kept imports a dropped one

    def test_share_edition_hides_the_legacy_pipeline(self):
        from unittest import mock
        from agentickit import edition, settings_schema as SS
        with mock.patch.object(edition, "NAME", "share"):
            sch = SS.public_schema()
            mode = [f for f in sch["fields"] if f["path"] == "pipeline.mode"][0]
            self.assertEqual(mode["choices"], ["standard", "strong"])
            self.assertFalse(any(f["tab"] == "legacy" for f in sch["fields"]))
            self.assertNotIn("legacy", [t["id"] for t in sch["tabs"]])
            self.assertIn('window.AFK_EDITION="share"', edition.js())
        if edition.NAME != "share":
            self.assertIn("legacy", [t["id"] for t in SS.public_schema()["tabs"]])

    @unittest.skipUnless(__import__("agentickit.strip", fromlist=["PROFILES"]).PROFILES.get("share")
                         and (Path(__file__).resolve().parents[2] / ".git").exists(), "a git checkout of the kit only")
    def test_a_share_build_is_clean(self):
        from agentickit import strip as S
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            out = Path(d) / "share"
            r = S.build(S.kit_root(), ["core"], out, profile="share", source="https://github.com/o/AgenticKit.git",
                        tracker="https://github.com/o/AgenticKit")
            self.assertEqual((r["leftovers"], r["private"]), ([], []))
            ed = (out / "src/agentickit/edition.py").read_text(encoding="utf-8")
            self.assertIn('NAME = "share"', ed); self.assertIn("https://github.com/o/AgenticKit.git", ed)
            self.assertFalse((out / "src/agentickit/dashboard").joinpath("reactor.html").exists())
            self.assertFalse((out / "src/agentickit/plugins").joinpath("governance").exists())
            self.assertFalse((out / "BACKLOG.md").exists()); self.assertFalse((out / "tools/share").exists())
            readme = (out / "README.md").read_text(encoding="utf-8")
            self.assertNotIn("{{", readme); self.assertIn("https://github.com/o/AgenticKit", readme)
            self.assertIn("first shared build", (out / "CHANGELOG.md").read_text(encoding="utf-8"))
            # v0.85.1 the product name people see, the licence notice, no old screenshots of real projects
            lic = (out / "LICENSE").read_text(encoding="utf-8")
            self.assertIn("https://github.com/o/AgenticKit)", lic); self.assertNotIn("AmirJaved13", lic)
            page = (out / "src/agentickit/dashboard/index.html").read_text(encoding="utf-8")
            self.assertIn("<title>afkLite</title>", page); self.assertIn("AgenticKit-Run", page)   # a trailer name stays
            self.assertIn("AgenticKit", (out / "claude_templates/hooks/afk_gate.py").read_text(encoding="utf-8"))   # templates keep it
            self.assertFalse((out / "docs/assets/hero.gif").exists())
            self.assertNotIn("AmirJaved13" + "/Agentic", (out / ".github/workflows/ci.yml").read_text(encoding="utf-8"))

    def test_the_dashboard_is_focus_only_in_the_share_build(self):
        idx = (Path(__file__).resolve().parents[2] / "src/agentickit/dashboard/index.html").read_text(encoding="utf-8")
        self.assertIn('<script src="/edition.js"></script>', idx)
        self.assertIn("if (window.AFK_EDITION === 'share') v = 'focus';", idx)
        self.assertIn('id="view-switch" class="ed-full"', idx)


class AdvisorOnGateways(unittest.TestCase):
    """v0.84.2 Claude Code's advisor is a Claude feature: off when a gateway serves another model as the strong one."""

    def _run(self, models):
        from test_v08075_lean_proof import _repo
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, "git:\n  merge_mode: kit\npipeline:\n  mode: standard\nproof:\n  contract: off\n  mutation: off\n" + models)
            out, r = _go(w, {"coder": [builder()]}, checks=Checks([True] * 4))
            return r.kw[0][1].get("extra_args"), _ledger(w)

    def test_gateway_with_another_strong_model_runs_without_the_advisor(self):
        extra, led = self._run("models:\n  provider: custom\n  base_url: https://gw.example.test\n  map:\n"
                               "    sonnet: some-org/vendor-big\n    opus: some-org/DeepSeek-V4\n")
        self.assertIsNone(extra)
        self.assertIn("no advisor (the gateway serves some-org/DeepSeek-V4 as the strong model", led)

    def test_gateway_serving_claude_or_forced_keeps_it(self):
        extra, _ = self._run("models:\n  provider: litellm\n  base_url: http://localhost:4000\n  map:\n    opus: claude-opus-5-5\n")
        self.assertEqual(extra, ["--advisor", "opus"])
        extra, _ = self._run("models:\n  provider: custom\n  base_url: https://gw.example.test\n  map:\n    opus: x/y\n"
                             "  compat:\n    advisor: pass\n")
        self.assertEqual(extra, ["--advisor", "opus"])

    def test_anthropic_keeps_it(self):
        from agentickit.config_file import advisor_ok
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            self.assertEqual(advisor_ok(_w(d, "models:\n  provider: anthropic\n")), (True, ""))
