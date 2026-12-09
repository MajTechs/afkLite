import os
import unittest

from ledgerly import invoices
from tests.helpers import DBTestCase, run_cli


class CliTests(DBTestCase):
    def cli(self, *args):
        return run_cli("--db", self.db_path, *args)

    def test_init(self):
        path = os.path.join(self.tmpdir, "fresh.sqlite3")
        code, out, _ = run_cli("--db", path, "init")
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(path))

    def test_customer_and_invoice_flow(self):
        code, out, _ = self.cli("customers", "add", "Iyer Clinic", "--email", "ops@iyer.example")
        self.assertEqual(code, 0)
        self.assertIn("customer #1", out)
        code, out, _ = self.cli("invoices", "create", "1", "--line", "Website: phase 1:1:25000",
                                "--line", "Hosting:12:999.00")
        self.assertEqual(code, 0, out)
        inv = invoices.list_invoices(self.conn)[0]
        self.assertIn(inv.number, out)
        self.assertEqual(inv.lines[0].description, "Website: phase 1")
        self.assertEqual(inv.subtotal_cents, 2500000 + 12 * 99900)
        code, out, _ = self.cli("invoices", "show", inv.number)
        self.assertIn("balance", out)

    def test_payment(self):
        inv = self.make_invoice(lines=[{"description": "x", "quantity": 1, "unit_price_cents": 100000}],
                                tax_bps=0, issue=True)
        code, out, _ = self.cli("payments", "add", inv.number, "250.75", "--method", "upi")
        self.assertEqual(code, 0)
        self.assertIn("recorded 250.75", out)
        self.assertEqual(invoices.get_invoice(self.conn, inv.number).paid_cents, 25075)

    def test_errors_exit_2(self):
        code, _, err = self.cli("invoices", "show", "INV-9999")
        self.assertEqual(code, 2)
        self.assertIn("not found", err)

    def test_bad_line_format(self):
        self.make_customer()
        code, _, err = self.cli("invoices", "create", "1", "--line", "just text")
        self.assertEqual(code, 2)
        self.assertIn("DESCRIPTION:QTY:UNIT_PRICE", err)

    def test_keys_create_prints_key_once(self):
        code, out, _ = self.cli("keys", "create", "deploy", "--role", "admin")
        self.assertEqual(code, 0)
        self.assertIn("key: lk_", out)

    def test_list_customers(self):
        self.make_customer("Bose Media")
        code, out, _ = self.cli("customers", "list")
        self.assertIn("Bose Media", out)


if __name__ == "__main__":
    unittest.main()
