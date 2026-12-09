"""v0.80.48 (BUGS-T13): kit issues on the brain page — a redacted draft for the kit's tracker that you submit on GitHub
yourself, dismiss / sent / undo, and "probably fixed in vX" from a small model reading the newer changelog entries."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from agentickit import kitissues as K, learnstore as LS

ROOT = Path(__file__).resolve().parents[2]
CL = """# changelog

## v0.80.48 — kit issues page
- stuff about the page.

## v0.80.46 — agents can read the kit's hook files
- **The guard no longer refuses reads of `.claude/hooks`.** stderr redirects are not writes.

## v0.80.45 — docs
- docs only.
"""


def _proj(name="shopapp") -> Path:
    w = Path(tempfile.mkdtemp()) / name
    (w / ".agentickit").mkdir(parents=True)
    (w / ".agentickit" / "config.yaml").write_text("", encoding="utf-8")
    (w / "BACKLOG.md").write_text("# b\n", encoding="utf-8")
    return w


def _issue(w, lid, text, tickets=("SA-12", "SA-14"), ver="0.80.44", **kw):
    d = LS.load_proposals(w)
    d["items"].append({"id": lid, "text": text, "tickets": list(tickets), "state": "kit", "kit_version": ver,
                       "first": "2026-11-16T10:00:00", "last": "2026-11-17T10:00:00", **kw})
    LS._save(w, d)


class Draft(unittest.TestCase):
    def test_redacted_and_prefilled(self):
        w = _proj()
        _issue(w, "k1", f"The guard blocks `ls .claude/hooks` in {w}/src for SA-12; mail me at dev@example.com "
                        f"with token sk-ant-api03-{'x' * 40}")
        d = K.draft(w, "k1")
        for bad in (str(w), "SA-12", "SA-14", "dev@example.com", "sk-ant-api03", "shopapp"):
            self.assertNotIn(bad, d["title"] + d["body"], bad)
        self.assertIn("<project>", d["body"])
        self.assertIn("ticket ids: hidden", d["body"])
        self.assertTrue(d["removed"])
        u = urlparse(d["url"])
        self.assertEqual(f"{u.scheme}://{u.netloc}{u.path}", K.TRACKER + "/issues/new")
        q = parse_qs(u.query)
        self.assertEqual(q["title"][0], d["title"])
        self.assertNotIn("SA-12", q["body"][0])

    def test_switches(self):
        w = _proj()
        _issue(w, "k1", "The done-gate rejected SA-12's review PASS line")
        d = K.draft(w, "k1", hide_ids=False)
        self.assertIn("SA-12", d["body"])

    def test_edited_text_is_scanned_again(self):
        w = _proj()
        t, removed = K.redact(w, f"see {Path.home()}/x and me@corp.io")
        self.assertNotIn("me@corp.io", t)
        self.assertNotIn(str(Path.home()), t)
        self.assertTrue(removed)


class Status(unittest.TestCase):
    def test_mark_and_list(self):
        w = _proj()
        _issue(w, "k1", "The done-gate rejected the review PASS line")
        _issue(w, "k2", "The handoff cap escalates too early")
        K.mark(w, "k1", "sent")
        K.mark(w, "k2", "dismissed")
        self.assertEqual([(i["id"], i["status"]) for i in K.items(w)], [("k1", "sent")])
        self.assertEqual(len(K.items(w, dismissed=True)), 2)
        K.mark(w, "k2", "new")
        self.assertEqual(K.items(w)[0]["id"], "k2")                    # new first
        with self.assertRaises(ValueError):
            K.mark(w, "k1", "deleted")
        with self.assertRaises(KeyError):
            K.mark(w, "nope", "sent")

    def test_kit_version_recorded_when_filed(self):
        w = _proj()
        LS.propose(w, "SA-1", ["When the done-gate says no review PASS, check the ledger line's SHA"])
        from agentickit import __version__
        self.assertEqual(LS.load_proposals(w)["items"][0]["kit_version"], __version__)


class Fixed(unittest.TestCase):
    def setUp(self):
        self._cl = K.changelog_text
        K.changelog_text = lambda: CL

    def tearDown(self):
        K.changelog_text = self._cl

    def test_entries(self):
        self.assertEqual([v for v, _ in K.entries(CL)], ["0.80.48", "0.80.46", "0.80.45"])

    def test_small_model_marks_fixed_only_with_a_shown_version(self):
        w = _proj()
        _issue(w, "k1", "The AgenticKit guard blocks reads of `.claude/hooks` with 2>&1", ver="0.80.45")
        _issue(w, "k2", "The handoff cap escalates too early", ver="0.80.45")
        _issue(w, "k3", "Something the model invents a version for", ver="0.80.45")
        seen = {}

        def call(prompt, **kw):
            seen["prompt"], seen["kw"] = prompt, kw
            return ('{"id": "k1", "fixed_in": "0.80.46", "why": "guard reads fixed"}\n'
                    '{"id": "k2", "fixed_in": null, "why": "not covered"}\n'
                    '{"id": "k3", "fixed_in": "0.79.1", "why": "made up"}\n')
        r = K.check_fixed(w, call=call)
        self.assertEqual(r, {"checked": 3, "fixed": 1})
        self.assertEqual(seen["kw"]["model"], "haiku")
        self.assertIn("v0.80.46", seen["prompt"])
        self.assertNotIn("## v0.80.45", seen["prompt"])                 # only entries after the issue's version
        got = {i["id"]: i["fixed_in"] for i in K.items(w)}
        self.assertEqual(got, {"k1": "0.80.46", "k2": "", "k3": ""})
        self.assertIn("skipped", K.check_fixed(w, call=call))            # no second call the same day
        self.assertIn("v0.80.46 fixed this", K.draft(w, "k1")["body"])     # the draft says so

    def test_once_a_day_and_nothing_open(self):
        w = _proj()
        self.assertEqual(K.check_fixed(w, call=lambda *a, **k: ""), {"skipped": "nothing open"})
        _issue(w, "k1", "The handoff cap escalates too early", ver="0.80.45")
        K.check_fixed(w, call=lambda *a, **k: "", now=1000.0)
        _issue(w, "k2", "The done-gate is slow", ver="0.80.45")
        self.assertEqual(K.check_fixed(w, call=lambda *a, **k: "", now=2000.0), {"skipped": "checked today"})
        self.assertNotEqual(K.check_fixed(w, call=lambda *a, **k: "", now=1000.0 + 90000), {"skipped": "checked today"})


class Wiring(unittest.TestCase):
    def test_page_api_and_package(self):
        js = (ROOT / "src/agentickit/plugins/learnings/ui/brain.js").read_text(encoding="utf-8")
        for want in ("setLearnView('kit')", "/api/kit-issues/link", "open on GitHub", "kitMark(", "probably fixed in v"):
            self.assertIn(want, js)
        api = (ROOT / "src/agentickit/plugins/learnings/__init__.py").read_text(encoding="utf-8")
        self.assertIn('"/api/kit-issues/{lid}/draft"', api)
        self.assertIn('"CHANGELOG.md" = "agentickit/CHANGELOG.md"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertIn("check_fixed", (ROOT / "src/agentickit/plugins/learnings/services.py").read_text(encoding="utf-8"))
        self.assertTrue(K.changelog_text())                              # found from a source checkout too


if __name__ == "__main__":
    unittest.main()
