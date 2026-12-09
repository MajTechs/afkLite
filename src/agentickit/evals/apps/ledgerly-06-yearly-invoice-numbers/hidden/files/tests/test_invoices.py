import datetime as dt
import unittest
from unittest import mock

from ledgerly import invoices
from ledgerly.errors import Conflict, NotFound, ValidationError
from tests.helpers import DBTestCase


def at(*args):
    return dt.datetime(*args, tzinfo=dt.timezone.utc)


class InvoiceTests(DBTestCase):
    def test_totals(self):
        inv = self.make_invoice(lines=[
            {"description": "Logo design", "quantity": 1, "unit_price_cents": 1500000},
            {"description": "Revisions", "quantity": 3, "unit_price_cents": 250000},
        ], tax_bps=1800)
        self.assertEqual(inv.subtotal_cents, 2250000)
        self.assertEqual(inv.tax_cents, 405000)
        self.assertEqual(inv.total_cents, 2655000)
        self.assertEqual(inv.balance_cents, 2655000)

    def test_tax_rounding_to_cent(self):
        inv = self.make_invoice(lines=[{"description": "Tea", "quantity": 1, "unit_price_cents": 1001}])
        self.assertEqual(inv.tax_cents, 180)  # 180.18 -> 180

    def test_zero_tax(self):
        inv = self.make_invoice(tax_bps=0)
        self.assertEqual(inv.tax_cents, 0)
        self.assertEqual(inv.total_cents, inv.subtotal_cents)

    def test_numbers_are_sequential_per_year(self):
        c = self.make_customer()
        with mock.patch("ledgerly.timeutil.now", return_value=at(2026, 4, 1, 10, 0)):
            first = self.make_invoice(customer=c)
            second = self.make_invoice(customer=c)
        with mock.patch("ledgerly.timeutil.now", return_value=at(2027, 1, 1, 0, 0)):
            third = self.make_invoice(customer=c)
        self.assertEqual(first.number, "INV-2026-0001")
        self.assertEqual(second.number, "INV-2026-0002")
        self.assertEqual(third.number, "INV-2027-0001")

    def test_needs_lines(self):
        c = self.make_customer()
        with self.assertRaises(ValidationError):
            invoices.create_invoice(self.conn, c.id, [])
        with self.assertRaises(ValidationError):
            invoices.create_invoice(self.conn, c.id, [{"description": "x", "quantity": 0,
                                                       "unit_price_cents": 1}])

    def test_unknown_customer(self):
        with self.assertRaises(NotFound):
            invoices.create_invoice(self.conn, 999, [{"description": "x", "unit_price_cents": 1}])

    def test_issue_sets_timestamp_once(self):
        inv = self.make_invoice()
        with mock.patch("ledgerly.timeutil.now", return_value=at(2026, 3, 5, 9, 30)):
            issued = invoices.issue_invoice(self.conn, inv.number)
        self.assertEqual(issued.status, "issued")
        self.assertEqual(issued.issued_at, "2026-03-05T09:30:00+00:00")
        with self.assertRaises(Conflict):
            invoices.issue_invoice(self.conn, inv.number)

    def test_only_drafts_editable(self):
        inv = self.make_invoice()
        edited = invoices.replace_lines(self.conn, inv.number,
                                        [{"description": "New", "quantity": 1, "unit_price_cents": 100}])
        self.assertEqual(edited.subtotal_cents, 100)
        invoices.issue_invoice(self.conn, inv.number)
        with self.assertRaises(Conflict):
            invoices.replace_lines(self.conn, inv.number,
                                   [{"description": "Nope", "quantity": 1, "unit_price_cents": 1}])

    def test_void(self):
        inv = self.make_invoice(issue=True)
        voided = invoices.void_invoice(self.conn, inv.number, reason="duplicate")
        self.assertEqual(voided.status, "void")
        self.assertEqual(voided.balance_cents, 0)
        with self.assertRaises(Conflict):
            invoices.void_invoice(self.conn, inv.number)

    def test_list_filters(self):
        c1 = self.make_customer("One")
        c2 = self.make_customer("Two")
        self.make_invoice(customer=c1, issue=True)
        self.make_invoice(customer=c2)
        self.assertEqual(len(invoices.list_invoices(self.conn)), 2)
        self.assertEqual(len(invoices.list_invoices(self.conn, status="draft")), 1)
        self.assertEqual(len(invoices.list_invoices(self.conn, customer_id=c1.id)), 1)
        with self.assertRaises(ValidationError):
            invoices.list_invoices(self.conn, status="lost")

    def test_list_by_issue_date(self):
        c = self.make_customer()
        for day in (3, 10, 20):
            inv = self.make_invoice(customer=c)
            with mock.patch("ledgerly.timeutil.now", return_value=at(2026, 2, day, 0, 0)):
                invoices.issue_invoice(self.conn, inv.number)
        self.make_invoice(customer=c)  # draft, never in a date filter
        found = invoices.list_invoices(self.conn, date_from="2026-02-05", date_to="2026-02-15")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].issued_at[:10], "2026-02-10")
        self.assertEqual(len(invoices.list_invoices(self.conn, date_from="2026-02-01")), 3)
        with self.assertRaises(ValidationError):
            invoices.list_invoices(self.conn, date_from="02/01/2026")


if __name__ == "__main__":
    unittest.main()
