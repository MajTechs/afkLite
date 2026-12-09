"""v0.83.0 needs-you triage: the same question on several tickets is one group answered once (never a sensitive one);
cards ordered by how many tickets an answer unblocks."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentickit import ext, features
from agentickit.plugins.needs_triage import services as S


def card(cid, ticket, q, **kw):
    return {"id": cid, "ticket": ticket, "question": q, "kind": "decision", "source": "ledger", "asked_at": kw.pop("at", "2026-12-01"),
            "answered": False, "dismissed": False, **kw}


BACKLOG = ("# Backlog\n\n- E1-T1 | todo | P1 | first | deps: -\n- E1-T2 | todo | P1 | second | deps: -\n"
           "- E1-T3 | todo | P1 | third | deps: E1-T2\n- E1-T4 | todo | P1 | fourth | deps: E1-T3\n"
           "- E1-T5 | done | P1 | done one | deps: E1-T2\n")


class Annotate(unittest.TestCase):
    def test_same_question_on_two_tickets_is_one_group(self):
        cs = S.annotate(None, [card("a", "E1-T1", "Use UTC or local time?"), card("b", "E1-T2", "use utc, or local time"),
                               card("c", "E1-T3", "Which font?")])
        g = {c["id"]: c.get("group") for c in cs}
        self.assertTrue(g["a"] and g["a"] == g["b"])
        self.assertIsNone(g["c"])
        self.assertEqual(next(c for c in cs if c["id"] == "a")["group_tickets"], ["E1-T1", "E1-T2"])

    def test_sensitive_questions_and_notices_are_never_grouped(self):
        qs = ["Rotate the Stripe API key?", "Delete the old exports folder?", "Give the agent access to F:\\Clips?",
              "Raise the monthly budget?", "Is the auth flow ok?"]
        for q in qs:
            cs = S.annotate(None, [card("a", "E1-T1", q), card("b", "E1-T2", q)])
            self.assertFalse(any(c.get("group") for c in cs), q)
        cs = S.annotate(None, [card("a", "E1-T1", "Note this", kind="info"), card("b", "E1-T2", "Note this", kind="info")])
        self.assertFalse(any(c.get("group") for c in cs))
        cs = S.annotate(None, [card("data-1", "E1-T1", "Same q"), card("data-2", "E1-T2", "Same q")])
        self.assertFalse(any(c.get("group") for c in cs))

    def test_ranked_by_what_an_answer_unblocks_then_age(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            bp = Path(d) / "BACKLOG.md"
            bp.write_text(BACKLOG, encoding="utf-8")
            cs = S.annotate(None, [card("x", "E1-T1", "Q one", at="2026-11-01"), card("y", "E1-T2", "Q two", at="2026-12-02"),
                                   card("z", "E1-T4", "Q four", at="2026-10-01"),
                                   card("esc", "E1-T1", "stuck", source="escalation", at="2026-12-05")], bp)
            self.assertEqual([c["id"] for c in cs], ["esc", "y", "z", "x"])
            self.assertEqual(next(c for c in cs if c["id"] == "y")["unblocks"], 3)   # T2 → T3 → T4 (T5 is done)

    def test_input_is_not_changed(self):
        src = [card("a", "E1-T1", "Q"), card("b", "E1-T2", "Q")]
        S.annotate(None, src)
        self.assertNotIn("group", src[0])


class FakeNeeds:
    def __init__(self, cards):
        self.cards, self.answers = cards, {}

    def scan(self):
        return [c for c in self.cards if c["id"] not in self.answers]

    def answer(self, cid, ans):
        self.answers[cid] = ans
        return {"ok": True}


class AnswerGroup(unittest.TestCase):
    def test_one_answer_reaches_every_card_of_the_group_only(self):
        nh = FakeNeeds([card("a", "E1-T1", "Use UTC?"), card("b", "E1-T2", "Use UTC?"), card("c", "E1-T3", "Other?")])
        gid = next(c["group"] for c in S.annotate(None, nh.scan()) if c.get("group"))
        r = S.answer_group(None, nh, gid, "UTC")
        self.assertEqual((r["answered"], r["tickets"]), (2, ["E1-T1", "E1-T2"]))
        self.assertEqual(nh.answers, {"a": "UTC", "b": "UTC"})
        self.assertFalse(S.answer_group(None, nh, gid, "UTC")["ok"])

    def test_feature_registered(self):
        self.assertIn("needs_triage", [f.id for f in features.FEATURES])
        ext.reset()
        self.assertTrue(ext.has("needs.annotate"))


if __name__ == "__main__":
    unittest.main()


class Ui(unittest.TestCase):
    def test_group_card_and_attention_tile_load_on_the_board_only_when_on(self):
        from agentickit import plugins as P
        on = {"needs_triage": {"on": True}, "attention": {"on": True}}
        js = P.ui_assets(on, "index")["js"]
        self.assertTrue(any("needs_triage" in u and "index.js" in u for u in js))
        self.assertTrue(any("attention" in u and "index.js" in u for u in js))
        off = P.ui_assets({"needs_triage": {"on": False}, "attention": {"on": False}}, "index")
        self.assertEqual(off, {"css": [], "js": []})
        src = (Path(P.__file__).parent / "needs_triage" / "ui" / "index.js").read_text(encoding="utf-8")
        self.assertIn("/api/needs/group/", src)
        self.assertIn("AFK.on('needs.card'", src)
