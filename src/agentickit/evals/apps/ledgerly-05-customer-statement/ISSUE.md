# Customer statement ("what do I owe you?")

Customers regularly ask how much they owe in total and for which invoices.
Today I open each invoice one by one and add it up.

Could we get a statement per customer from the API? Something like
`GET /customers/<id>/statement` that gives me:

- their invoices with total, paid and still-open amount for each (same
  `total_cents` / `paid_cents` / `balance_cents` naming as the invoice
  endpoints), and
- the total they owe overall (`balance_cents` at the top level).

Drafts haven't been sent to the customer, so leave them out. Voided invoices
shouldn't count towards what they owe. Members should be able to pull this,
not just admins.

Bonus: `python -m ledgerly customers statement <id>` printing the same thing
would be handy for me.
