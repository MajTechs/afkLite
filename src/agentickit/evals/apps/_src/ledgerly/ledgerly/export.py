"""CSV exports. Every cell goes through :func:`ledgerly.csvsafe.cell`."""

from ledgerly import csvsafe, invoices
from ledgerly.money import format_cents

INVOICE_COLUMNS = (
    "number", "customer_id", "customer_name", "status", "issued_at", "currency",
    "subtotal", "tax", "total", "paid", "balance", "notes",
)


def _customer_names(conn):
    return {row["id"]: row["name"] for row in conn.execute("SELECT id, name FROM customers")}


# TODO(priya): the CA wants an XLSX some day. Not without a dependency, so no.


def export_invoices(conn, fh, date_from=None, date_to=None, status=None):
    """Write issued invoices as CSV to ``fh``; returns the row count."""
    names = _customer_names(conn)
    rows = invoices.list_invoices(conn, status=status, date_from=date_from, date_to=date_to, limit=100_000)
    rows = [inv for inv in rows if inv.status != "draft"]
    rows.sort(key=lambda inv: (inv.issued_at or "", inv.id))
    out = csvsafe.writer(fh)
    out.writerow(INVOICE_COLUMNS)
    for inv in rows:
        out.writerow(csvsafe.row([
            inv.number,
            inv.customer_id,
            names.get(inv.customer_id, ""),
            inv.status,
            inv.issued_at,
            inv.currency,
            format_cents(inv.subtotal_cents),
            format_cents(inv.tax_cents),
            format_cents(inv.total_cents),
            format_cents(inv.paid_cents),
            format_cents(inv.balance_cents),
            inv.notes,
        ]))
    return len(rows)
