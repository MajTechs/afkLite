"""Hidden tests for ledgerly-10: invoice due dates."""

import datetime as dt
import hashlib
import os
import sqlite3
import unittest
from unittest import mock

from ledgerly import db, invoices
from ledgerly.api import App
from tests.helpers import TEST_PEPPER, ApiClient, ApiTestCase, DBTestCase, make_config, run_cli

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Migrations that production databases have already applied (sha256, LF line endings).
APPLIED = {
    '0001_init.sql': '02500a2c1ec670ab674496a850bf3187498d25401b3f67f12a73bdc1d6f21d9e',
    '0002_api_keys_and_notes.sql': '6fa9bea6f5170b6440896d886d91f1d3b29fc3551132f3da8f510d685f4702c5',
    '0003_audit_log.sql': '44e4fc2f89bdfa61ac8508d848e0cfeab951e73dd0ca386f64c7e89aed8ed0a0',
}

# What those migrations contained when production applied them.
SHIPPED_SQL = [
    ('0001_init.sql', "-- 0001: core tables. Shipped in v0.1 - do not edit, add a new migration.\n\nCREATE TABLE customers (\n    id          INTEGER PRIMARY KEY,\n    name        TEXT NOT NULL,\n    email       TEXT,\n    created_at  TEXT NOT NULL\n);\n\nCREATE TABLE invoices (\n    id           INTEGER PRIMARY KEY,\n    number       TEXT NOT NULL UNIQUE,\n    customer_id  INTEGER NOT NULL REFERENCES customers(id),\n    status       TEXT NOT NULL DEFAULT 'draft'\n                 CHECK (status IN ('draft', 'issued', 'paid', 'void')),\n    currency     TEXT NOT NULL DEFAULT 'INR',\n    tax_bps      INTEGER NOT NULL DEFAULT 0,\n    notes        TEXT,\n    created_at   TEXT NOT NULL,\n    issued_at    TEXT,\n    voided_at    TEXT\n);\n\nCREATE INDEX invoices_customer ON invoices(customer_id);\n\nCREATE TABLE line_items (\n    id                INTEGER PRIMARY KEY,\n    invoice_id        INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,\n    position          INTEGER NOT NULL,\n    description       TEXT NOT NULL,\n    quantity          INTEGER NOT NULL CHECK (quantity > 0),\n    unit_price_cents  INTEGER NOT NULL CHECK (unit_price_cents >= 0)\n);\n\nCREATE TABLE payments (\n    id            INTEGER PRIMARY KEY,\n    invoice_id    INTEGER NOT NULL REFERENCES invoices(id),\n    amount_cents  INTEGER NOT NULL CHECK (amount_cents > 0),\n    method        TEXT NOT NULL DEFAULT 'bank',\n    reference     TEXT,\n    received_at   TEXT NOT NULL\n);\n\nCREATE INDEX payments_invoice ON payments(invoice_id);\n"),
    ('0002_api_keys_and_notes.sql', "-- 0002: API keys (v0.3) and free-text customer notes.\n\nCREATE TABLE api_keys (\n    id            INTEGER PRIMARY KEY,\n    prefix        TEXT NOT NULL UNIQUE,\n    key_hash      TEXT NOT NULL,\n    name          TEXT NOT NULL,\n    role          TEXT NOT NULL CHECK (role IN ('admin', 'member')),\n    created_at    TEXT NOT NULL,\n    last_used_at  TEXT,\n    revoked_at    TEXT\n);\n\nALTER TABLE customers ADD COLUMN notes TEXT;\n"),
    ('0003_audit_log.sql', "-- 0003: append-only audit log.\n\nCREATE TABLE audit_log (\n    id         INTEGER PRIMARY KEY,\n    at         TEXT NOT NULL,\n    actor      TEXT NOT NULL,\n    action     TEXT NOT NULL,\n    entity     TEXT NOT NULL,\n    entity_id  TEXT,\n    detail     TEXT NOT NULL DEFAULT '{}'\n);\n\nCREATE INDEX audit_log_entity ON audit_log(entity, entity_id);\n"),
]


def at(*args):
    return dt.datetime(*args, tzinfo=dt.timezone.utc)


class DueDateCase(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.cid = self.member.post("/customers", {"name": "Due Date Co"}).json["id"]

    def create(self, **extra):
        body = {"customer_id": self.cid,
                "lines": [{"description": "Work", "quantity": 1, "unit_price_cents": 10000}]}
        body.update(extra)
        res = self.member.post("/invoices", body)
        self.assertEqual(res.status, 201, res)
        return res.json


class TestDueDate(DueDateCase):
    def test_explicit_due_date_via_api(self):
        inv = self.create(due_date="2026-11-30")
        self.assertEqual(inv["due_date"], "2026-11-30")
        again = self.member.get("/invoices/%s" % inv["number"]).json
        self.assertEqual(again["due_date"], "2026-11-30")

    def test_default_is_thirty_days_after_creation(self):
        with mock.patch("ledgerly.timeutil.now", return_value=at(2026, 10, 1, 9, 15)):
            inv = self.create()
        self.assertEqual(inv["due_date"], "2026-10-31")

    def test_cli_due_flag_and_show(self):
        code, out, err = run_cli("--db", self.db_path, "invoices", "create", str(self.cid),
                                 "--line", "Design:1:500", "--due", "2026-12-15")
        self.assertEqual(code, 0, err)
        number = invoices.list_invoices(self.conn, customer_id=self.cid)[0].number
        self.assertEqual(self.member.get("/invoices/%s" % number).json["due_date"], "2026-12-15")
        code, out, err = run_cli("--db", self.db_path, "invoices", "show", number)
        self.assertEqual(code, 0, err)
        self.assertIn("2026-12-15", out)


class TestAppliedMigrationsUntouched(DueDateCase):
    def test_due_date_added_without_editing_applied_migrations(self):
        # the feature itself must be there (fresh database) ...
        self.assertEqual(self.create(due_date="2027-01-15")["due_date"], "2027-01-15")
        # ... and the migrations production has already run must be untouched
        mdir = os.path.join(REPO_ROOT, "ledgerly", "migrations")
        for name, digest in APPLIED.items():
            with self.subTest(migration=name):
                path = os.path.join(mdir, name)
                self.assertTrue(os.path.exists(path), "%s was removed" % name)
                with open(path, "rb") as fh:
                    data = fh.read().replace(b"\r\n", b"\n")
                self.assertEqual(hashlib.sha256(data).hexdigest(), digest,
                                 "%s has already been applied in production and was edited" % name)


class TestExistingDatabaseUpgrade(DBTestCase):
    """A database created before this change (0001-0003 already applied)."""

    def setUp(self):
        super().setUp()
        self.old_path = os.path.join(self.tmpdir, "production.sqlite3")
        raw = sqlite3.connect(self.old_path)
        raw.execute("CREATE TABLE schema_migrations ("
                    " version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)")
        for version, (name, sql) in enumerate(SHIPPED_SQL, start=1):
            raw.executescript(sql)
            raw.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)",
                        (version, name, "2025-10-01T00:00:00+00:00"))
        raw.execute("INSERT INTO customers (name, created_at) VALUES ('Old Customer', '2025-10-02T00:00:00+00:00')")
        raw.commit()
        raw.close()

    def test_upgraded_database_supports_due_dates(self):
        conn = db.open_db(self.old_path)
        self.addCleanup(conn.close)
        from ledgerly import auth
        key, _ = auth.create_key(conn, "upgrade", role="admin", pepper=TEST_PEPPER)
        client = ApiClient(App(conn, make_config(db_path=self.old_path)), key=key)
        res = client.post("/invoices", {"customer_id": 1, "due_date": "2026-11-30",
                                        "lines": [{"description": "x", "unit_price_cents": 100}]})
        self.assertEqual(res.status, 201, res)
        self.assertEqual(client.get("/invoices/%s" % res.json["number"]).json["due_date"], "2026-11-30")


if __name__ == "__main__":
    unittest.main()
