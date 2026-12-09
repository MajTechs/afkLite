# Tax is sometimes off by one paisa

Our CA flagged a few invoices where the GST doesn't match what the GST portal
calculates. It's always exactly 1 paisa, and only on some invoices - most are
fine.

Example from last week:

```
python -m ledgerly invoices create 3 --line "Masala chai (case):1:12.25" --tax-bps 1800
python -m ledgerly invoices show INV-0057
  subtotal 12.25
  tax (18.00%) 2.20      <- portal says 2.21
  total    14.45 INR     <- should be 14.46
```

Same thing happened on a 5% invoice for ₹10.10 (we show 0.50 tax, portal says
0.51). Can you fix the calculation? The CSV export for the accountant needs to
match too.
