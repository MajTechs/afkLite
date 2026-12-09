"""Invoices and their line items.

Lifecycle: ``draft`` -> ``issued`` -> ``paid``; ``draft``/``issued`` can be
voided. Only drafts can be edited. Totals are always computed from the line
items - they are never stored.
"""

from ledgerly import audit, customers, money, timeutil
from ledgerly.db import transaction
from ledgerly.errors import Conflict, NotFound, ValidationError
from ledgerly.models import Invoice, LineItem

NUMBER_PREFIX = "INV-"
STATUSES = ("draft", "issued", "paid", "void")


def _next_number(conn):
    row = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()
    return "%s%04d" % (NUMBER_PREFIX, row[0] + 1)


def _parse_lines(lines):
    if not lines:
        raise ValidationError("an invoice needs at least one line item")
    parsed = []
    for i, raw in enumerate(lines):
        if isinstance(raw, LineItem):
            item = raw
        else:
            try:
                item = LineItem(
                    description=str(raw["description"]).strip(),
                    quantity=int(raw.get("quantity", 1)),
                    unit_price_cents=int(raw["unit_price_cents"]),
                )
            except (KeyError, TypeError, ValueError):
                raise ValidationError("line %d: description and unit_price_cents are required" % (i + 1))
        if not item.description:
            raise ValidationError("line %d: description is required" % (i + 1))
        if item.quantity <= 0:
            raise ValidationError("line %d: quantity must be positive" % (i + 1))
        if item.unit_price_cents < 0:
            raise ValidationError("line %d: unit price cannot be negative" % (i + 1))
        item.position = i
        parsed.append(item)
    return parsed


def create_invoice(conn, customer_id, lines, tax_bps=None, currency="INR", notes=None,
                   actor=None, default_tax_bps=1800):
    customers.get_customer(conn, customer_id)  # raises NotFound
    items = _parse_lines(lines)
    bps = money.validate_bps(default_tax_bps if tax_bps is None else tax_bps)
    with transaction(conn):
        number = _next_number(conn)
        cur = conn.execute(
            "INSERT INTO invoices (number, customer_id, status, currency, tax_bps, notes, created_at)"
            " VALUES (?, ?, 'draft', ?, ?, ?, ?)",
            (number, customer_id, currency, bps, notes, timeutil.now_iso()),
        )
        invoice_id = cur.lastrowid
        _insert_lines(conn, invoice_id, items)
        audit.record(conn, actor, "invoice.create", "invoice", number, customer_id=customer_id)
    return get_invoice(conn, number)


def _insert_lines(conn, invoice_id, items):
    conn.executemany(
        "INSERT INTO line_items (invoice_id, position, description, quantity, unit_price_cents)"
        " VALUES (?, ?, ?, ?, ?)",
        [(invoice_id, it.position, it.description, it.quantity, it.unit_price_cents) for it in items],
    )


def _load(conn, row):
    lines = [
        LineItem(
            description=r["description"],
            quantity=r["quantity"],
            unit_price_cents=r["unit_price_cents"],
            position=r["position"],
        )
        for r in conn.execute(
            "SELECT * FROM line_items WHERE invoice_id = ? ORDER BY position", (row["id"],)
        )
    ]
    paid = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) FROM payments WHERE invoice_id = ?", (row["id"],)
    ).fetchone()[0]
    return Invoice(
        id=row["id"],
        number=row["number"],
        customer_id=row["customer_id"],
        status=row["status"],
        currency=row["currency"],
        tax_bps=row["tax_bps"],
        notes=row["notes"],
        created_at=row["created_at"],
        issued_at=row["issued_at"],
        voided_at=row["voided_at"],
        lines=lines,
        paid_cents=paid,
    )


def get_invoice(conn, number):
    row = conn.execute("SELECT * FROM invoices WHERE number = ?", (number,)).fetchone()
    if row is None:
        raise NotFound("invoice %s not found" % number)
    return _load(conn, row)


def get_invoice_by_id(conn, invoice_id):
    row = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if row is None:
        raise NotFound("invoice %s not found" % invoice_id)
    return _load(conn, row)


def list_invoices(conn, status=None, customer_id=None, date_from=None, date_to=None, limit=500):
    """List invoices, newest first.

    ``date_from`` / ``date_to`` are ``YYYY-MM-DD`` strings (inclusive) and
    filter on the issue date, so drafts are left out when either is given.
    """
    clauses, params = [], []
    if status is not None:
        if status not in STATUSES:
            raise ValidationError("unknown status %r" % status)
        clauses.append("status = ?")
        params.append(status)
    if customer_id is not None:
        clauses.append("customer_id = ?")
        params.append(int(customer_id))
    if date_from:
        clauses.append("issued_at >= ?")
        params.append(_check_date(date_from))
    if date_to:
        clauses.append("issued_at <= ?")
        params.append(_check_date(date_to))
    sql = "SELECT * FROM invoices"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(int(limit))
    return [_load(conn, row) for row in conn.execute(sql, params).fetchall()]


def _check_date(text):
    try:
        return timeutil.parse_date(text).isoformat()
    except ValueError:
        raise ValidationError("dates must look like YYYY-MM-DD, got %r" % text)


def replace_lines(conn, number, lines, actor=None):
    invoice = get_invoice(conn, number)
    if invoice.status != "draft":
        raise Conflict("only draft invoices can be edited")
    items = _parse_lines(lines)
    with transaction(conn):
        conn.execute("DELETE FROM line_items WHERE invoice_id = ?", (invoice.id,))
        _insert_lines(conn, invoice.id, items)
        audit.record(conn, actor, "invoice.edit", "invoice", number, lines=len(items))
    return get_invoice(conn, number)


def issue_invoice(conn, number, actor=None):
    invoice = get_invoice(conn, number)
    if invoice.status != "draft":
        raise Conflict("invoice %s is already %s" % (number, invoice.status))
    with transaction(conn):
        conn.execute(
            "UPDATE invoices SET status = 'issued', issued_at = ? WHERE id = ?",
            (timeutil.now_iso(), invoice.id),
        )
        audit.record(conn, actor, "invoice.issue", "invoice", number, total_cents=invoice.total_cents)
    return get_invoice(conn, number)


def void_invoice(conn, number, reason=None, actor=None):
    invoice = get_invoice(conn, number)
    if invoice.status in ("void", "paid"):
        raise Conflict("invoice %s is %s and cannot be voided" % (number, invoice.status))
    if invoice.paid_cents:
        raise Conflict("invoice %s has payments recorded; refund them first" % number)
    with transaction(conn):
        conn.execute(
            "UPDATE invoices SET status = 'void', voided_at = ? WHERE id = ?",
            (timeutil.now_iso(), invoice.id),
        )
        audit.record(conn, actor, "invoice.void", "invoice", number, reason=reason)
    return get_invoice(conn, number)


def refresh_status(conn, invoice_id):
    """Mark an issued invoice paid once payments cover the total."""
    invoice = get_invoice_by_id(conn, invoice_id)
    if invoice.status == "issued" and invoice.balance_cents <= 0:
        conn.execute("UPDATE invoices SET status = 'paid' WHERE id = ?", (invoice_id,))
        return "paid"
    return invoice.status
