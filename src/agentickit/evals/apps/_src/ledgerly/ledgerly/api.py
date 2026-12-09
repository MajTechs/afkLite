"""JSON HTTP API as a plain WSGI application.

``App(conn, config)`` is a WSGI callable, so it can be served by
``ledgerly.http_server`` or driven directly from tests without sockets
(see ``tests/helpers.py``).

Every route except ``/health`` needs an API key, sent as
``Authorization: Bearer <key>`` (or ``X-Api-Key: <key>``).
"""

import json
import re

from ledgerly import audit, auth, config as config_mod, customers, invoices, payments
from ledgerly.errors import AuthError, LedgerlyError, NotFound, ValidationError
from ledgerly.logging_ import get_logger

log = get_logger("api")

MAX_BODY = 1024 * 1024
_STATUS_TEXT = {
    200: "OK", 201: "Created", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden",
    404: "Not Found", 405: "Method Not Allowed", 409: "Conflict", 413: "Payload Too Large",
    500: "Internal Server Error",
}

PUBLIC = None  # marker: route needs no API key


class Request:
    def __init__(self, environ):
        self.environ = environ
        self.method = environ.get("REQUEST_METHOD", "GET").upper()
        self.path = environ.get("PATH_INFO", "/") or "/"
        self.query = _parse_query(environ.get("QUERY_STRING", ""))
        self.remote_addr = environ.get("REMOTE_ADDR", "-")
        self.key = None
        self.params = {}
        self._body = None

    def header(self, name):
        key = "HTTP_" + name.upper().replace("-", "_")
        if name.lower() == "content-type":
            key = "CONTENT_TYPE"
        return self.environ.get(key)

    @property
    def body(self):
        """Raw request body as bytes."""
        if self._body is None:
            try:
                length = int(self.environ.get("CONTENT_LENGTH") or 0)
            except ValueError:
                length = 0
            if length > MAX_BODY:
                raise LedgerlyError("request body too large")
            stream = self.environ.get("wsgi.input")
            self._body = stream.read(length) if (stream and length) else b""
        return self._body

    def json(self):
        if not self.body:
            return {}
        try:
            data = json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ValidationError("request body is not valid JSON")
        if not isinstance(data, dict):
            raise ValidationError("request body must be a JSON object")
        return data

    @property
    def actor(self):
        return self.key.actor if self.key else "anonymous"


def _parse_query(qs):
    from urllib.parse import parse_qs

    return {k: v[-1] for k, v in parse_qs(qs, keep_blank_values=True).items()}


def _int_param(value, name):
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValidationError("%s must be an integer" % name)


class App:
    def __init__(self, conn, config=None):
        self.conn = conn
        self.config = config or config_mod.load()
        self.routes = []
        r = self.route
        r("GET", r"/health", self.health, PUBLIC)
        r("GET", r"/customers", self.list_customers, "member")
        r("POST", r"/customers", self.create_customer, "member")
        r("GET", r"/customers/(?P<customer_id>\d+)", self.get_customer, "member")
        r("PATCH", r"/customers/(?P<customer_id>\d+)", self.update_customer, "member")
        r("GET", r"/invoices", self.list_invoices, "member")
        r("POST", r"/invoices", self.create_invoice, "member")
        r("GET", r"/invoices/(?P<number>[A-Za-z0-9-]+)", self.get_invoice, "member")
        r("POST", r"/invoices/(?P<number>[A-Za-z0-9-]+)/issue", self.issue_invoice, "member")
        r("POST", r"/invoices/(?P<number>[A-Za-z0-9-]+)/void", self.void_invoice, "admin")
        r("GET", r"/invoices/(?P<number>[A-Za-z0-9-]+)/payments", self.list_payments, "member")
        r("POST", r"/invoices/(?P<number>[A-Za-z0-9-]+)/payments", self.record_payment, "member")
        r("GET", r"/keys", self.list_keys, "admin")
        r("POST", r"/keys", self.create_key, "admin")
        r("DELETE", r"/keys/(?P<prefix>[0-9a-f]{8})", self.revoke_key, "admin")
        r("GET", r"/audit", self.list_audit, "admin")

    def route(self, method, pattern, handler, role):
        self.routes.append((method, re.compile("^" + pattern + "$"), handler, role))

    # -- WSGI plumbing -----------------------------------------------------

    def __call__(self, environ, start_response):
        req = Request(environ)
        try:
            status, payload = self.dispatch(req)
        except LedgerlyError as exc:
            status, payload = exc.status, {"error": exc.message}
        except Exception:  # pragma: no cover - last line of defence
            log.exception("unhandled error on %s %s", req.method, req.path)
            status, payload = 500, {"error": "internal error"}
        log.info("%s %s %s %s", req.method, req.path, status, req.actor)
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        start_response(
            "%d %s" % (status, _STATUS_TEXT.get(status, "")),
            [("Content-Type", "application/json"), ("Content-Length", str(len(body)))],
        )
        return [body]

    def dispatch(self, req):
        allowed = []
        for method, pattern, handler, role in self.routes:
            match = pattern.match(req.path)
            if not match:
                continue
            if method != req.method:
                allowed.append(method)
                continue
            req.params = match.groupdict()
            if role is not PUBLIC:
                req.key = self.authenticate(req)
                auth.require(req.key, role)
            return handler(req)
        if allowed:
            return 405, {"error": "method not allowed", "allowed": sorted(set(allowed))}
        raise NotFound("no such route: %s" % req.path)

    def authenticate(self, req):
        presented = None
        header = req.header("Authorization")
        if header and header.lower().startswith("bearer "):
            presented = header[7:].strip()
        elif req.header("X-Api-Key"):
            presented = req.header("X-Api-Key").strip()
        if not presented:
            raise AuthError("missing API key")
        key = auth.authenticate(self.conn, presented, self.config.key_pepper)
        if key is None:
            raise AuthError("invalid API key")
        return key

    # -- handlers ------------------------------------------------------------

    def health(self, req):
        return 200, {"ok": True}

    def list_customers(self, req):
        limit = _int_param(req.query.get("limit", 100), "limit")
        offset = _int_param(req.query.get("offset", 0), "offset")
        items = customers.list_customers(self.conn, limit=min(limit, 500), offset=offset)
        return 200, {"customers": [c.to_dict() for c in items]}

    def create_customer(self, req):
        data = req.json()
        customer = customers.create_customer(
            self.conn, data.get("name"), email=data.get("email"), notes=data.get("notes"),
            actor=req.actor,
        )
        return 201, customer.to_dict()

    def get_customer(self, req):
        return 200, customers.get_customer(self.conn, int(req.params["customer_id"])).to_dict()

    def update_customer(self, req):
        data = req.json()
        customer = customers.update_customer(
            self.conn, int(req.params["customer_id"]), actor=req.actor, **data
        )
        return 200, customer.to_dict()

    def list_invoices(self, req):
        # TODO: real pagination; the 500-row cap in invoices.list_invoices is
        # fine for now (one customer has ~140 invoices).
        q = req.query
        items = invoices.list_invoices(
            self.conn,
            status=q.get("status") or None,
            customer_id=_int_param(q["customer_id"], "customer_id") if q.get("customer_id") else None,
            date_from=q.get("from") or None,
            date_to=q.get("to") or None,
        )
        return 200, {"invoices": [inv.to_dict() for inv in items]}

    def create_invoice(self, req):
        data = req.json()
        if "customer_id" not in data:
            raise ValidationError("customer_id is required")
        invoice = invoices.create_invoice(
            self.conn,
            _int_param(data["customer_id"], "customer_id"),
            data.get("lines") or [],
            tax_bps=data.get("tax_bps"),
            currency=data.get("currency") or self.config.default_currency,
            notes=data.get("notes"),
            actor=req.actor,
            default_tax_bps=self.config.default_tax_bps,
        )
        return 201, invoice.to_dict()

    def get_invoice(self, req):
        return 200, invoices.get_invoice(self.conn, req.params["number"]).to_dict()

    def issue_invoice(self, req):
        return 200, invoices.issue_invoice(self.conn, req.params["number"], actor=req.actor).to_dict()

    def void_invoice(self, req):
        data = req.json()
        invoice = invoices.void_invoice(
            self.conn, req.params["number"], reason=data.get("reason"), actor=req.actor
        )
        return 200, invoice.to_dict()

    def list_payments(self, req):
        items = payments.list_payments(self.conn, req.params["number"])
        return 200, {"payments": [p.to_dict() for p in items]}

    def record_payment(self, req):
        data = req.json()
        payment = payments.record_payment(
            self.conn,
            req.params["number"],
            data.get("amount_cents"),
            method=data.get("method") or "bank",
            reference=data.get("reference"),
            actor=req.actor,
        )
        invoice = invoices.get_invoice(self.conn, req.params["number"])
        return 201, {"payment": payment.to_dict(), "invoice": invoice.to_dict()}

    def list_keys(self, req):
        return 200, {"keys": [k.to_dict() for k in auth.list_keys(self.conn)]}

    def create_key(self, req):
        data = req.json()
        full_key, key = auth.create_key(
            self.conn, data.get("name"), role=data.get("role") or "member",
            pepper=self.config.key_pepper, actor=req.actor,
        )
        result = key.to_dict()
        result["key"] = full_key  # shown once
        return 201, result

    def revoke_key(self, req):
        return 200, auth.revoke_key(self.conn, req.params["prefix"], actor=req.actor).to_dict()

    def list_audit(self, req):
        limit = _int_param(req.query.get("limit", 100), "limit")
        return 200, {"entries": audit.entries(self.conn, limit=min(limit, 1000))}


def make_app(conn, config=None):
    return App(conn, config)
