# Show the actual error message in API responses

From the frontend team: when something goes wrong, the API very often just answers `500 {"error":{"code":"internal","message":"Internal server error"}}` and users have no idea what to do about it. Could the API return the real error message so the frontend can display it?

The one that hurts most is the CSV import. Librarians upload a spreadsheet, one row has a mistake, and all they get is "Internal server error" — they end up deleting rows until it works. Repro:

```
POST /books/import
Content-Type: text/csv

title,author
Dune,Frank Herbert
,Unknown Author
```

→ `500 Internal server error`. We'd want something like `400` "line 3: title is required" so they can go and fix line 3.
