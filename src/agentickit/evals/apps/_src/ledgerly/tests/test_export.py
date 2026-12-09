import csv
import datetime as dt
import io
import os
import unittest
from unittest import mock

from ledgerly import export, invoices, payments
from tests.helpers import DBTestCase, run_cli


def at(*args):
    return dt.datetime(*args, tzinfo=dt.timezone.utc)


class ExportTests(DBTestCase):
    def rows(self, **kw):
        buf = io.StringIO()
        export.export_invoices(self.conn, buf, **kw)
        return list(csv.DictReader(io.StringIO(buf.getvalue())))

    def test_header_and_amounts(self):
        inv = self.make_invoice(issue=True)  # 1000.00 + 180.00
        payments.record_payment(self.conn, inv.number, 18000)
        rows = self.rows()
        self.assertEqual(list(rows[0].keys()), list(export.INVOICE_COLUMNS))
        self.assertEqual(rows[0]["total"], "1180.00")
        self.assertEqual(rows[0]["paid"], "180.00")
        self.assertEqual(rows[0]["balance"], "1000.00")

    def test_drafts_excluded(self):
        self.make_invoice()
        self.assertEqual(self.rows(), [])

    def test_formula_in_customer_name_neutralised(self):
        c = self.make_customer(name="=HYPERLINK(\"http://evil.example\")")
        self.make_invoice(customer=c, issue=True)
        self.assertTrue(self.rows()[0]["customer_name"].startswith("'="))

    def test_date_range(self):
        c = self.make_customer()
        numbers = []
        for month in (1, 2, 3):
            inv = self.make_invoice(customer=c)
            numbers.append(inv.number)
            with mock.patch("ledgerly.timeutil.now", return_value=at(2026, month, 1, 0, 0)):
                invoices.issue_invoice(self.conn, inv.number)
        rows = self.rows(date_from="2026-02-01", date_to="2026-02-28")
        self.assertEqual([r["number"] for r in rows], [numbers[1]])

    def test_cli_writes_file(self):
        self.make_invoice(issue=True)
        out = os.path.join(self.tmpdir, "inv.csv")
        code, stdout, _ = run_cli("--db", self.db_path, "export", "invoices", "--out", out)
        self.assertEqual(code, 0)
        self.assertIn("wrote 1 invoices", stdout)
        with open(out, encoding="utf-8", newline="") as fh:
            self.assertEqual(len(list(csv.DictReader(fh))), 1)


if __name__ == "__main__":
    unittest.main()
