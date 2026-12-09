"""Customer records."""

import re

from ledgerly import audit, timeutil
from ledgerly.db import transaction
from ledgerly.errors import NotFound, ValidationError
from ledgerly.models import Customer

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_NAME = 200
MAX_NOTES = 2000


def _clean(name=None, email=None, notes=None):
    if name is not None:
        name = name.strip()
        if not name:
            raise ValidationError("name is required")
        if len(name) > MAX_NAME:
            raise ValidationError("name is too long")
    if email is not None:
        email = email.strip() or None
        if email and not _EMAIL_RE.match(email):
            raise ValidationError("not a valid email address: %r" % email)
    if notes is not None:
        if len(notes) > MAX_NOTES:
            raise ValidationError("notes are too long")
        notes = notes or None
    return name, email, notes


def create_customer(conn, name, email=None, notes=None, actor=None):
    name, email, notes = _clean(name if name is not None else "", email, notes)
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO customers (name, email, notes, created_at) VALUES (?, ?, ?, ?)",
            (name, email, notes, timeutil.now_iso()),
        )
        customer_id = cur.lastrowid
        audit.record(conn, actor, "customer.create", "customer", customer_id, name=name)
    return get_customer(conn, customer_id)


def get_customer(conn, customer_id):
    row = conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
    if row is None:
        raise NotFound("customer %s not found" % customer_id)
    return Customer.from_row(row)


def list_customers(conn, limit=100, offset=0):
    rows = conn.execute(
        "SELECT * FROM customers ORDER BY name COLLATE NOCASE, id LIMIT ? OFFSET ?",
        (int(limit), int(offset)),
    )
    return [Customer.from_row(r) for r in rows]


def update_customer(conn, customer_id, actor=None, **changes):
    allowed = {"name", "email", "notes"}
    unknown = set(changes) - allowed
    if unknown:
        raise ValidationError("cannot update: %s" % ", ".join(sorted(unknown)))
    current = get_customer(conn, customer_id)
    name, email, notes = _clean(
        changes.get("name", current.name),
        changes.get("email", current.email),
        changes.get("notes", current.notes),
    )
    with transaction(conn):
        conn.execute(
            "UPDATE customers SET name = ?, email = ?, notes = ? WHERE id = ?",
            (name, email, notes, customer_id),
        )
        audit.record(conn, actor, "customer.update", "customer", customer_id, fields=sorted(changes))
    return get_customer(conn, customer_id)
