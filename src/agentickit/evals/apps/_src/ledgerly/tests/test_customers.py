import unittest

from ledgerly import audit, customers
from ledgerly.errors import NotFound, ValidationError
from tests.helpers import DBTestCase


class CustomerTests(DBTestCase):
    def test_create_and_get(self):
        c = self.make_customer("Sharma & Sons", "billing@sharma.example", notes="Pays by UPI")
        again = customers.get_customer(self.conn, c.id)
        self.assertEqual(again.name, "Sharma & Sons")
        self.assertEqual(again.notes, "Pays by UPI")

    def test_name_required_and_trimmed(self):
        with self.assertRaises(ValidationError):
            customers.create_customer(self.conn, "   ")
        c = customers.create_customer(self.conn, "  Patel Exports ")
        self.assertEqual(c.name, "Patel Exports")

    def test_bad_email_rejected(self):
        with self.assertRaises(ValidationError):
            customers.create_customer(self.conn, "X", email="not-an-email")

    def test_list_sorted_case_insensitively(self):
        for name in ("zeta", "Alpha", "beta"):
            customers.create_customer(self.conn, name)
        self.assertEqual([c.name for c in customers.list_customers(self.conn)], ["Alpha", "beta", "zeta"])

    def test_update_writes_audit(self):
        c = self.make_customer()
        customers.update_customer(self.conn, c.id, actor="key:abcd1234", email="new@acme.example")
        self.assertEqual(customers.get_customer(self.conn, c.id).email, "new@acme.example")
        entry = audit.entries(self.conn, entity="customer", entity_id=c.id)[0]
        self.assertEqual(entry["action"], "customer.update")
        self.assertEqual(entry["actor"], "key:abcd1234")

    def test_update_unknown_field(self):
        c = self.make_customer()
        with self.assertRaises(ValidationError):
            customers.update_customer(self.conn, c.id, id=99)

    def test_missing(self):
        with self.assertRaises(NotFound):
            customers.get_customer(self.conn, 404)


if __name__ == "__main__":
    unittest.main()
