"""Hidden tests for ledgerly-06: INV-<year>-<nnnn> numbering."""

import datetime as dt
import unittest
from unittest import mock

from ledgerly import invoices
from tests.helpers import ApiTestCase, run_cli


def at(*args):
    return dt.datetime(*args, tzinfo=dt.timezone.utc)


class TestYearlyNumbers(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.cid = self.member.post("/customers", {"name": "Year Co"}).json["id"]

    def create_at(self, when):
        with mock.patch("ledgerly.timeutil.now", return_value=when):
            res = self.member.post("/invoices", {
                "customer_id": self.cid,
                "lines": [{"description": "Work", "quantity": 1, "unit_price_cents": 1000}],
            })
        self.assertEqual(res.status, 201, res)
        return res.json["number"]

    def test_number_contains_year(self):
        self.assertEqual(self.create_at(at(2026, 5, 10, 12, 0)), "INV-2026-0001")
        self.assertEqual(self.create_at(at(2026, 5, 11, 12, 0)), "INV-2026-0002")

    def test_restarts_each_year(self):
        self.create_at(at(2026, 6, 1, 10, 0))
        self.create_at(at(2026, 12, 31, 23, 59))
        self.assertEqual(self.create_at(at(2027, 1, 1, 0, 5)), "INV-2027-0001")
        self.assertEqual(self.create_at(at(2027, 2, 1, 9, 0)), "INV-2027-0002")

    def test_legacy_numbers_still_work(self):
        # Invoices created under the old scheme, last year.
        for n in (1, 2, 3):
            self.conn.execute(
                "INSERT INTO invoices (number, customer_id, status, currency, tax_bps, created_at)"
                " VALUES (?, ?, 'draft', 'INR', 0, ?)",
                ("INV-%04d" % n, self.cid, "2025-11-0%dT10:00:00+00:00" % n),
            )
        self.assertEqual(self.member.get("/invoices/INV-0002").status, 200)
        self.assertEqual(self.create_at(at(2026, 1, 3, 10, 0)), "INV-2026-0001")
        self.assertEqual(self.member.get("/invoices/INV-0003").json["number"], "INV-0003")

    def test_cli_uses_new_numbers(self):
        with mock.patch("ledgerly.timeutil.now", return_value=at(2026, 8, 15, 8, 0)):
            code, out, err = run_cli("--db", self.db_path, "invoices", "create", str(self.cid),
                                     "--line", "Design:1:500")
        self.assertEqual(code, 0, err)
        self.assertIn("INV-2026-0001", out)
        self.assertEqual(invoices.get_invoice(self.conn, "INV-2026-0001").subtotal_cents, 50000)


if __name__ == "__main__":
    unittest.main()
