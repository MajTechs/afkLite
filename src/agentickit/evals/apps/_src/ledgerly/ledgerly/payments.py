"""Payments against issued invoices."""

from ledgerly import audit, invoices, timeutil
from ledgerly.db import transaction
from ledgerly.errors import Conflict, ValidationError
from ledgerly.models import Payment

METHODS = ("bank", "upi", "card", "cash", "gateway")


def record_payment(conn, number, amount_cents, method="bank", reference=None,
                   received_at=None, actor=None):
    """Record a payment and return it. Overpayment is rejected."""
    try:
        amount_cents = int(amount_cents)
    except (TypeError, ValueError):
        raise ValidationError("amount_cents must be an integer")
    if amount_cents <= 0:
        raise ValidationError("payment amount must be positive")
    if method not in METHODS:
        raise ValidationError("method must be one of: %s" % ", ".join(METHODS))
    invoice = invoices.get_invoice(conn, number)
    if invoice.status != "issued":
        raise Conflict("cannot record a payment on a %s invoice" % invoice.status)
    if amount_cents > invoice.balance_cents:
        raise ValidationError(
            "payment of %d exceeds outstanding balance of %d" % (amount_cents, invoice.balance_cents)
        )
    when = received_at or timeutil.now_iso()
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO payments (invoice_id, amount_cents, method, reference, received_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (invoice.id, amount_cents, method, reference, when),
        )
        payment_id = cur.lastrowid
        status = invoices.refresh_status(conn, invoice.id)
        audit.record(conn, actor, "payment.record", "invoice", number,
                     amount_cents=amount_cents, method=method, status=status)
    return get_payment(conn, payment_id)


def get_payment(conn, payment_id):
    row = conn.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone()
    return Payment.from_row(row) if row else None


def list_payments(conn, number):
    invoice = invoices.get_invoice(conn, number)
    rows = conn.execute(
        "SELECT * FROM payments WHERE invoice_id = ? ORDER BY received_at, id", (invoice.id,)
    )
    return [Payment.from_row(r) for r in rows]


# TODO(priya): refunds. For now a mistaken payment is fixed by hand in SQLite
# and noted in the audit log.
