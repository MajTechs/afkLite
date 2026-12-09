"""Hidden tests for ledgerly-03: amounts typed with one decimal place."""

import unittest

from ledgerly import invoices
from tests.helpers import DBTestCase, run_cli


class TestOneDecimalAmounts(DBTestCase):
    def setUp(self):
        super().setUp()
        self.inv = self.make_invoice(
            lines=[{"description": "Retainer", "quantity": 1, "unit_price_cents": 100000}],
            tax_bps=1800, issue=True)  # 1180.00

    def cli(self, *args):
        return run_cli("--db", self.db_path, *args)

    def test_payment_with_one_decimal(self):
        code, out, err = self.cli("payments", "add", self.inv.number, "12.5", "--method", "upi")
        self.assertEqual(code, 0, err)
        inv = invoices.get_invoice(self.conn, self.inv.number)
        self.assertEqual(inv.paid_cents, 1250)
        self.assertIn("12.50", out)
        self.assertIn("1167.50", out)

    def test_payment_with_grouping_and_one_decimal(self):
        code, _, err = self.cli("payments", "add", self.inv.number, "1,000.5")
        self.assertEqual(code, 0, err)
        self.assertEqual(invoices.get_invoice(self.conn, self.inv.number).paid_cents, 100050)

    def test_line_price_with_one_decimal(self):
        customer = self.make_customer("Decimal Co")
        code, _, err = self.cli("invoices", "create", str(customer.id), "--line", "Widget:2:499.9",
                                "--tax-bps", "0")
        self.assertEqual(code, 0, err)
        created = invoices.list_invoices(self.conn, customer_id=customer.id)[0]
        self.assertEqual(created.lines[0].unit_price_cents, 49990)
        self.assertEqual(created.total_cents, 99980)


if __name__ == "__main__":
    unittest.main()
