"""Hidden tests for ledgerly-05: GET /customers/<id>/statement."""

import unittest

from tests.helpers import ApiTestCase


class TestCustomerStatement(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.cid = self.member.post("/customers", {"name": "Statement Traders"}).json["id"]
        self.other = self.member.post("/customers", {"name": "Someone Else"}).json["id"]

        # issued, untouched: 1180.00 open
        self.open_number = self.invoice(self.cid, 100000, issue=True)
        # issued, partly paid: 590.00 total, 90.00 paid -> 500.00 open
        self.partial_number = self.invoice(self.cid, 50000, issue=True)
        self.member.post("/invoices/%s/payments" % self.partial_number, {"amount_cents": 9000})
        # fully paid: 118.00
        self.paid_number = self.invoice(self.cid, 10000, issue=True)
        self.member.post("/invoices/%s/payments" % self.paid_number, {"amount_cents": 11800})
        # draft: never sent
        self.draft_number = self.invoice(self.cid, 70000)
        # voided after issue
        self.void_number = self.invoice(self.cid, 20000, issue=True)
        self.client.post("/invoices/%s/void" % self.void_number, {"reason": "duplicate"})
        # another customer's invoice
        self.foreign_number = self.invoice(self.other, 30000, issue=True)

    def invoice(self, customer_id, price, issue=False):
        res = self.member.post("/invoices", {
            "customer_id": customer_id, "tax_bps": 1800,
            "lines": [{"description": "Work", "quantity": 1, "unit_price_cents": price}],
        })
        number = res.json["number"]
        if issue:
            self.member.post("/invoices/%s/issue" % number)
        return number

    def statement(self, client=None, customer_id=None):
        client = client or self.member
        return client.get("/customers/%d/statement" % (customer_id or self.cid))

    def by_number(self, body):
        return {inv["number"]: inv for inv in body["invoices"]}

    def test_total_owed(self):
        res = self.statement()
        self.assertEqual(res.status, 200, res)
        self.assertEqual(res.json["balance_cents"], 118000 + 50000)

    def test_per_invoice_amounts(self):
        rows = self.by_number(self.statement().json)
        self.assertEqual(rows[self.open_number]["total_cents"], 118000)
        self.assertEqual(rows[self.open_number]["paid_cents"], 0)
        self.assertEqual(rows[self.open_number]["balance_cents"], 118000)
        self.assertEqual(rows[self.partial_number]["total_cents"], 59000)
        self.assertEqual(rows[self.partial_number]["paid_cents"], 9000)
        self.assertEqual(rows[self.partial_number]["balance_cents"], 50000)

    def test_drafts_left_out(self):
        rows = self.by_number(self.statement().json)
        self.assertNotIn(self.draft_number, rows)
        self.assertIn(self.paid_number, rows)

    def test_void_does_not_count(self):
        body = self.statement().json
        rows = self.by_number(body)
        if self.void_number in rows:
            self.assertEqual(rows[self.void_number]["balance_cents"], 0)
        self.assertEqual(body["balance_cents"], 168000)

    def test_only_this_customers_invoices(self):
        rows = self.by_number(self.statement().json)
        self.assertNotIn(self.foreign_number, rows)
        other = self.statement(customer_id=self.other)
        self.assertEqual(other.status, 200)
        self.assertEqual(other.json["balance_cents"], 35400)

    def test_members_allowed_anonymous_not(self):
        self.assertEqual(self.statement(client=self.member).status, 200)
        self.assertEqual(self.statement(client=self.anon).status, 401)


if __name__ == "__main__":
    unittest.main()
