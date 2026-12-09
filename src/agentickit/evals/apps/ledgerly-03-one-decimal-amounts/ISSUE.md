# Payment of 12.5 recorded as 12.05

Recorded a UPI payment from the CLI and typed the amount the way it was on
the bank SMS:

```
$ python -m ledgerly payments add INV-0112 12.5 --method upi
recorded 12.05 against INV-0112, balance 1167.95 (issued)
```

It should be 12.50. Now the customer's balance is wrong. I think I've done
this before with other amounts like `499.9`, so there may be more bad
payments in there - I'll fix those by hand, just need the CLI to stop doing it.
