# Invoice numbers should include the year and restart every January

Our CA wants invoice numbers that carry the year and start again from 1 each
year, e.g. `INV-2026-0001`, `INV-2026-0002`, ... then `INV-2027-0001` for the
first invoice of 2027. (Calendar year is fine - we're not doing April-March.)

The year is the year the invoice was created in. Old invoices keep the
numbers they already have (`INV-0001` etc.) - they've been sent to customers
and we can't renumber them, and looking them up must keep working.
