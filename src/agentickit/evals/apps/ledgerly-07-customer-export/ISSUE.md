# Export customers to CSV

I need my customer list in a spreadsheet - my accountant wants it for the
year-end, and I want to go through the notes and clean them up.

Same idea as `ledgerly export invoices`, just for customers:

```
python -m ledgerly export customers --out customers.csv
```

One row per customer with: id, name, email, the notes field, and how much
they currently owe us (outstanding balance across their invoices). A header
row please, I open it in Google Sheets / Excel.
