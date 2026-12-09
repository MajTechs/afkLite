"""Hidden tests for ledgerly-02: --to / ?to= must include the whole last day."""

import csv
import datetime as dt
import os
import unittest
from unittest import mock

from tests.helpers import ApiTestCase, run_cli


def at(*args):
    return dt.datetime(*args, tzinfo=dt.timezone.utc)


class TestDateRangeEndDay(ApiTestCase):
    def setUp(self):
        super().setUp()
        cid = self.member.post("/customers", {"name": "Month End Ltd"}).json["id"]
        self.numbers = {}
        for label, when in (
            ("mar01", at(2026, 3, 1, 0, 0, 0)),
            ("mar15", at(2026, 3, 15, 9, 0, 0)),
            ("mar31_afternoon", at(2026, 3, 31, 15, 42, 10)),
            ("mar31_late", at(2026, 3, 31, 23, 59, 59)),
            ("apr01", at(2026, 4, 1, 0, 30, 0)),
        ):
            res = self.member.post("/invoices", {
                "customer_id": cid,
                "lines": [{"description": label, "quantity": 1, "unit_price_cents": 10000}],
            })
            number = res.json["number"]
            with mock.patch("ledgerly.timeutil.now", return_value=when):
                self.assertEqual(self.member.post("/invoices/%s/issue" % number).status, 200)
            self.numbers[label] = number
        self.march = {self.numbers[k] for k in ("mar01", "mar15", "mar31_afternoon", "mar31_late")}

    def test_cli_export_includes_last_day(self):
        out = os.path.join(self.tmpdir, "march.csv")
        code, _, err = run_cli("--db", self.db_path, "export", "invoices",
                               "--from", "2026-03-01", "--to", "2026-03-31", "--out", out)
        self.assertEqual(code, 0, err)
        with open(out, encoding="utf-8", newline="") as fh:
            got = {row["number"] for row in csv.DictReader(fh)}
        self.assertEqual(got, self.march)

    def test_api_list_includes_last_day(self):
        res = self.member.get("/invoices?from=2026-03-01&to=2026-03-31")
        self.assertEqual(res.status, 200)
        got = {inv["number"] for inv in res.json["invoices"]}
        self.assertEqual(got, self.march)

    def test_single_day_range(self):
        res = self.member.get("/invoices?from=2026-03-31&to=2026-03-31")
        got = {inv["number"] for inv in res.json["invoices"]}
        self.assertEqual(got, {self.numbers["mar31_afternoon"], self.numbers["mar31_late"]})

    def test_cli_list_includes_last_day(self):
        code, out, err = run_cli("--db", self.db_path, "invoices", "list",
                                 "--from", "2026-03-31", "--to", "2026-03-31")
        self.assertEqual(code, 0, err)
        self.assertIn(self.numbers["mar31_afternoon"], out)
        self.assertNotIn(self.numbers["apr01"], out)


if __name__ == "__main__":
    unittest.main()
