# Add due dates to invoices

Customers keep asking "by when do I need to pay?" and I want to start chasing
late payers. Invoices need a due date:

- settable when creating an invoice - API: `"due_date": "2026-11-30"` in the
  POST /invoices body; CLI: `invoices create ... --due 2026-11-30`
- if it isn't given, default to 30 days after the invoice is created
- return it as `due_date` in the invoice JSON and show it in `invoices show`

I'll want an "overdue" filter later but just the date for now. Would like
to have this live this week.
