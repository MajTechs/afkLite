import unittest

from ledgerly import audit, invoices, payments
from ledgerly.errors import Conflict, ValidationError
from tests.helpers import DBTestCase


class PaymentTests(DBTestCase):
    def setUp(self):
        super().setUp()
        # 1000.00 + 18% = 1180.00
        self.inv = self.make_invoice(lines=[{"description": "Retainer", "quantity": 1,
                                             "unit_price_cents": 100000}], issue=True)

    def test_partial_then_full(self):
        payments.record_payment(self.conn, self.inv.number, 18000, method="upi")
        inv = invoices.get_invoice(self.conn, self.inv.number)
        self.assertEqual(inv.status, "issued")
        self.assertEqual(inv.balance_cents, 100000)
        payments.record_payment(self.conn, self.inv.number, 100000)
        inv = invoices.get_invoice(self.conn, self.inv.number)
        self.assertEqual(inv.status, "paid")
        self.assertEqual(inv.balance_cents, 0)

    def test_overpayment_rejected(self):
        with self.assertRaises(ValidationError):
            payments.record_payment(self.conn, self.inv.number, 118001)

    def test_non_positive_rejected(self):
        for amount in (0, -5, "abc"):
            with self.subTest(amount=amount):
                with self.assertRaises(ValidationError):
                    payments.record_payment(self.conn, self.inv.number, amount)

    def test_draft_and_paid_invoices_reject_payments(self):
        draft = self.make_invoice()
        with self.assertRaises(Conflict):
            payments.record_payment(self.conn, draft.number, 100)
        payments.record_payment(self.conn, self.inv.number, 118000)
        with self.assertRaises(Conflict):
            payments.record_payment(self.conn, self.inv.number, 1)

    def test_unknown_method(self):
        with self.assertRaises(ValidationError):
            payments.record_payment(self.conn, self.inv.number, 100, method="barter")

    def test_listed_and_audited(self):
        payments.record_payment(self.conn, self.inv.number, 5000, reference="UTR123", actor="cli")
        listed = payments.list_payments(self.conn, self.inv.number)
        self.assertEqual([(p.amount_cents, p.reference) for p in listed], [(5000, "UTR123")])
        entry = audit.entries(self.conn, entity="invoice", entity_id=self.inv.number)[0]
        self.assertEqual(entry["action"], "payment.record")
        self.assertEqual(entry["detail"]["amount_cents"], 5000)

    def test_cannot_void_with_payments(self):
        payments.record_payment(self.conn, self.inv.number, 5000)
        with self.assertRaises(Conflict):
            invoices.void_invoice(self.conn, self.inv.number)


if __name__ == "__main__":
    unittest.main()
