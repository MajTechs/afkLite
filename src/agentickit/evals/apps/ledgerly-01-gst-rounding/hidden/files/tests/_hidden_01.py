"""Hidden tests for ledgerly-01: tax rounding (halves round up)."""

import csv
import io
import unittest

from ledgerly import export
from tests.helpers import ApiTestCase, run_cli


class TestTaxRounding(ApiTestCase):
    def create(self, unit_price_cents, tax_bps):
        cid = self.member.post("/customers", {"name": "Chai Point"}).json["id"]
        res = self.member.post("/invoices", {
            "customer_id": cid, "tax_bps": tax_bps,
            "lines": [{"description": "Masala chai (case)", "quantity": 1,
                       "unit_price_cents": unit_price_cents}],
        })
        self.assertEqual(res.status, 201, res.body)
        return res.json

    def test_half_paisa_rounds_up_at_18_percent(self):
        inv = self.create(1225, 1800)  # 220.5 paise of tax
        self.assertEqual(inv["tax_cents"], 221)
        self.assertEqual(inv["total_cents"], 1446)
        again = self.member.get("/invoices/%s" % inv["number"]).json
        self.assertEqual(again["total_cents"], 1446)

    def test_half_paisa_rounds_up_at_5_percent(self):
        inv = self.create(1010, 500)  # 50.5 paise of tax
        self.assertEqual(inv["tax_cents"], 51)
        self.assertEqual(inv["total_cents"], 1061)

    def test_cli_show_and_export_match(self):
        inv = self.create(1225, 1800)
        self.member.post("/invoices/%s/issue" % inv["number"])
        code, out, _ = run_cli("--db", self.db_path, "invoices", "show", inv["number"])
        self.assertEqual(code, 0)
        self.assertIn("14.46", out)
        buf = io.StringIO()
        export.export_invoices(self.conn, buf)
        row = list(csv.DictReader(io.StringIO(buf.getvalue())))[0]
        self.assertEqual(row["tax"], "2.21")
        self.assertEqual(row["total"], "14.46")


if __name__ == "__main__":
    unittest.main()
