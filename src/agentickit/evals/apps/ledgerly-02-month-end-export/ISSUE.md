# March export is missing invoices from 31 March

Did the monthly export for my accountant:

```
python -m ledgerly export invoices --from 2026-03-01 --to 2026-03-31 --out march.csv
```

It has 41 rows but I issued 44 invoices in March. The three missing ones were
all issued on the 31st (afternoon). They're also missing when I filter the
list with `invoices list --from 2026-03-01 --to 2026-03-31`, and the
dashboard script that calls `/invoices?from=...&to=...` has the same gap.

If I put `--to 2026-04-01` they show up, but then I'd get April's invoices
too. Pretty sure this used to work?
