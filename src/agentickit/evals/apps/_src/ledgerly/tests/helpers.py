"""Shared test fixtures: a throwaway database, an in-process API client and
a CLI runner. Nothing here opens a socket."""

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

from ledgerly import auth, config as config_mod, customers, db, invoices
from ledgerly.api import App

TEST_PEPPER = "test-pepper"


def make_config(**overrides):
    values = {"key_pepper": TEST_PEPPER, "db_path": ":memory:"}
    values.update(overrides)
    return config_mod.Config(**values)


class Response:
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = headers
        self.body = body

    @property
    def json(self):
        return json.loads(self.body.decode("utf-8")) if self.body else None

    def __repr__(self):
        return "<Response %d %r>" % (self.status, self.body[:200])


class ApiClient:
    """Calls a WSGI app directly."""

    def __init__(self, app, key=None):
        self.app = app
        self.key = key

    def request(self, method, path, body=None, key=None, headers=None, raw=None,
                remote_addr="127.0.0.1"):
        path, _, query = path.partition("?")
        if raw is None:
            raw = b"" if body is None else json.dumps(body).encode("utf-8")
        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": query,
            "REMOTE_ADDR": remote_addr,
            "CONTENT_LENGTH": str(len(raw)),
            "CONTENT_TYPE": "application/json",
            "wsgi.input": io.BytesIO(raw),
        }
        key = self.key if key is None else key
        if key:
            environ["HTTP_AUTHORIZATION"] = "Bearer " + key
        for name, value in (headers or {}).items():
            environ["HTTP_" + name.upper().replace("-", "_")] = value
        captured = {}

        def start_response(status, response_headers):
            captured["status"] = int(status.split()[0])
            captured["headers"] = dict(response_headers)

        chunks = self.app(environ, start_response)
        return Response(captured["status"], captured["headers"], b"".join(chunks))

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.request("POST", path, body=body, **kw)

    def patch(self, path, body=None, **kw):
        return self.request("PATCH", path, body=body, **kw)

    def delete(self, path, **kw):
        return self.request("DELETE", path, **kw)


class DBTestCase(unittest.TestCase):
    """A fresh, migrated SQLite database file per test."""

    def setUp(self):
        super().setUp()
        self.tmpdir = tempfile.mkdtemp(prefix="ledgerly-test-")
        self.addCleanup(shutil.rmtree, self.tmpdir, True)
        self.db_path = os.path.join(self.tmpdir, "test.sqlite3")
        self.conn = db.open_db(self.db_path)
        self.addCleanup(self.conn.close)

    # small factories -------------------------------------------------------

    def make_customer(self, name="Acme Traders", email="accounts@acme.example", notes=None):
        return customers.create_customer(self.conn, name, email=email, notes=notes)

    def make_invoice(self, customer=None, lines=None, tax_bps=1800, issue=False):
        customer = customer or self.make_customer()
        lines = lines or [{"description": "Consulting", "quantity": 2, "unit_price_cents": 50000}]
        inv = invoices.create_invoice(self.conn, customer.id, lines, tax_bps=tax_bps)
        if issue:
            inv = invoices.issue_invoice(self.conn, inv.number)
        return inv


class ApiTestCase(DBTestCase):
    """DBTestCase plus an App, an admin client and a member client."""

    def setUp(self):
        super().setUp()
        self.config = make_config(db_path=self.db_path)
        self.app = App(self.conn, self.config)
        self.admin_key, _ = auth.create_key(self.conn, "admin", role="admin", pepper=TEST_PEPPER)
        self.member_key, _ = auth.create_key(self.conn, "member", role="member", pepper=TEST_PEPPER)
        self.client = ApiClient(self.app, key=self.admin_key)
        self.member = ApiClient(self.app, key=self.member_key)
        self.anon = ApiClient(self.app)


def run_cli(*argv):
    """Run ``ledgerly`` in-process; returns ``(exit_code, stdout, stderr)``."""
    from ledgerly.cli import main

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = main([str(a) for a in argv])
        except SystemExit as exc:  # argparse errors
            code = exc.code
    return code, out.getvalue(), err.getvalue()
