"""Command line interface: ``python -m ledgerly <command> ...``.

``main(argv)`` returns a process exit code and prints to stdout, which keeps
it easy to test (see tests/test_cli.py).
"""

import argparse
import sys

from ledgerly import auth, config as config_mod, customers, db, export, invoices, payments
from ledgerly.errors import LedgerlyError, ValidationError
from ledgerly.money import format_cents, parse_amount

ACTOR = "cli"


def _parse_line(text):
    """``"Design work:3:1500.00"`` -> line dict (description:qty:unit price)."""
    parts = text.rsplit(":", 2)
    if len(parts) != 3:
        raise ValidationError("line items look like DESCRIPTION:QTY:UNIT_PRICE, got %r" % text)
    description, qty, price = parts
    try:
        quantity = int(qty)
    except ValueError:
        raise ValidationError("quantity must be a whole number in %r" % text)
    return {"description": description, "quantity": quantity, "unit_price_cents": parse_amount(price)}


def _print_invoice(inv):
    print("%s  %s  customer #%d" % (inv.number, inv.status.upper(), inv.customer_id))
    for line in inv.lines:
        print("  %-40s %4d x %10s = %10s" % (
            line.description[:40], line.quantity, format_cents(line.unit_price_cents),
            format_cents(line.total_cents),
        ))
    print("  subtotal %s" % format_cents(inv.subtotal_cents))
    print("  tax (%s%%) %s" % (format_cents(inv.tax_bps), format_cents(inv.tax_cents)))
    print("  total    %s %s" % (format_cents(inv.total_cents), inv.currency))
    print("  paid     %s" % format_cents(inv.paid_cents))
    print("  balance  %s" % format_cents(inv.balance_cents))


def cmd_init(conn, args, cfg):
    print("database ready: %s" % args.db)
    return 0


def cmd_customers_add(conn, args, cfg):
    c = customers.create_customer(conn, args.name, email=args.email, notes=args.notes, actor=ACTOR)
    print("customer #%d %s" % (c.id, c.name))
    return 0


def cmd_customers_list(conn, args, cfg):
    for c in customers.list_customers(conn, limit=args.limit):
        print("%5d  %-30s %s" % (c.id, c.name, c.email or ""))
    return 0


def cmd_invoices_create(conn, args, cfg):
    lines = [_parse_line(text) for text in args.line]
    inv = invoices.create_invoice(
        conn, args.customer_id, lines, tax_bps=args.tax_bps, notes=args.notes,
        currency=cfg.default_currency, actor=ACTOR, default_tax_bps=cfg.default_tax_bps,
    )
    print("created %s (draft), total %s" % (inv.number, format_cents(inv.total_cents)))
    return 0


def cmd_invoices_issue(conn, args, cfg):
    inv = invoices.issue_invoice(conn, args.number, actor=ACTOR)
    print("issued %s, total %s" % (inv.number, format_cents(inv.total_cents)))
    return 0


def cmd_invoices_void(conn, args, cfg):
    inv = invoices.void_invoice(conn, args.number, reason=args.reason, actor=ACTOR)
    print("voided %s" % inv.number)
    return 0


def cmd_invoices_show(conn, args, cfg):
    _print_invoice(invoices.get_invoice(conn, args.number))
    return 0


def cmd_invoices_list(conn, args, cfg):
    for inv in invoices.list_invoices(conn, status=args.status, date_from=args.date_from,
                                      date_to=args.date_to):
        print("%-14s %-7s %12s %12s" % (
            inv.number, inv.status, format_cents(inv.total_cents), format_cents(inv.balance_cents)
        ))
    return 0


def cmd_payments_add(conn, args, cfg):
    amount = parse_amount(args.amount)
    payments.record_payment(conn, args.number, amount, method=args.method,
                            reference=args.reference, actor=ACTOR)
    inv = invoices.get_invoice(conn, args.number)
    print("recorded %s against %s, balance %s (%s)" % (
        format_cents(amount), inv.number, format_cents(inv.balance_cents), inv.status
    ))
    return 0


def cmd_keys_create(conn, args, cfg):
    full_key, key = auth.create_key(conn, args.name, role=args.role, pepper=cfg.key_pepper, actor=ACTOR)
    print("created %s key %s (%s)" % (key.role, key.prefix, key.name))
    print("key: %s" % full_key)
    print("store it now - it will not be shown again")
    return 0


def cmd_keys_revoke(conn, args, cfg):
    key = auth.revoke_key(conn, args.prefix, actor=ACTOR)
    print("revoked %s" % key.prefix)
    return 0


def cmd_export_invoices(conn, args, cfg):
    if args.out and args.out != "-":
        # newline="" so the csv module controls line endings on Windows too
        with open(args.out, "w", encoding="utf-8", newline="") as fh:
            count = export.export_invoices(conn, fh, date_from=args.date_from, date_to=args.date_to)
        print("wrote %d invoices to %s" % (count, args.out))
    else:
        export.export_invoices(conn, sys.stdout, date_from=args.date_from, date_to=args.date_to)
    return 0


def cmd_serve(conn, args, cfg):
    from ledgerly import http_server

    conn.close()
    overrides = {"db_path": args.db}
    if args.host:
        overrides["host"] = args.host
    if args.port:
        overrides["port"] = args.port
    http_server.serve(config_mod.load(**overrides))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="ledgerly", description="Ledgerly invoicing")
    parser.add_argument("--db", help="SQLite database path (default: $LEDGERLY_DB or ledgerly.sqlite3)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="create / migrate the database")
    p.set_defaults(func=cmd_init)

    cust = sub.add_parser("customers").add_subparsers(dest="action", required=True)
    p = cust.add_parser("add")
    p.add_argument("name")
    p.add_argument("--email")
    p.add_argument("--notes")
    p.set_defaults(func=cmd_customers_add)
    p = cust.add_parser("list")
    p.add_argument("--limit", type=int, default=100)
    p.set_defaults(func=cmd_customers_list)

    inv = sub.add_parser("invoices").add_subparsers(dest="action", required=True)
    p = inv.add_parser("create")
    p.add_argument("customer_id", type=int)
    p.add_argument("--line", action="append", required=True,
                   help="DESCRIPTION:QTY:UNIT_PRICE, repeatable")
    p.add_argument("--tax-bps", type=int, dest="tax_bps")
    p.add_argument("--notes")
    p.set_defaults(func=cmd_invoices_create)
    p = inv.add_parser("issue")
    p.add_argument("number")
    p.set_defaults(func=cmd_invoices_issue)
    p = inv.add_parser("void")
    p.add_argument("number")
    p.add_argument("--reason")
    p.set_defaults(func=cmd_invoices_void)
    p = inv.add_parser("show")
    p.add_argument("number")
    p.set_defaults(func=cmd_invoices_show)
    p = inv.add_parser("list")
    p.add_argument("--status")
    p.add_argument("--from", dest="date_from")
    p.add_argument("--to", dest="date_to")
    p.set_defaults(func=cmd_invoices_list)

    pay = sub.add_parser("payments").add_subparsers(dest="action", required=True)
    p = pay.add_parser("add")
    p.add_argument("number")
    p.add_argument("amount", help="e.g. 1500 or 1,499.50")
    p.add_argument("--method", default="bank")
    p.add_argument("--reference")
    p.set_defaults(func=cmd_payments_add)

    keys = sub.add_parser("keys").add_subparsers(dest="action", required=True)
    p = keys.add_parser("create")
    p.add_argument("name")
    p.add_argument("--role", default="member", choices=auth.ROLES)
    p.set_defaults(func=cmd_keys_create)
    p = keys.add_parser("revoke")
    p.add_argument("prefix")
    p.set_defaults(func=cmd_keys_revoke)

    exp = sub.add_parser("export").add_subparsers(dest="what", required=True)
    p = exp.add_parser("invoices")
    p.add_argument("--from", dest="date_from")
    p.add_argument("--to", dest="date_to")
    p.add_argument("--out", help="file to write (default: stdout)")
    p.set_defaults(func=cmd_export_invoices)

    p = sub.add_parser("serve", help="run the HTTP API")
    p.add_argument("--host")
    p.add_argument("--port", type=int)
    p.set_defaults(func=cmd_serve)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    cfg = config_mod.load()
    args.db = args.db or cfg.db_path
    conn = db.open_db(args.db)
    try:
        return args.func(conn, args, cfg)
    except LedgerlyError as exc:
        print("error: %s" % exc.message, file=sys.stderr)
        return 2
    finally:
        try:
            conn.close()
        except Exception:
            pass
