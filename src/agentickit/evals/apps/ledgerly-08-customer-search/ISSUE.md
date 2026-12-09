# Search customers by name in the API

We're at 300+ customers now. The little shortcut on my phone that looks up a
customer calls `GET /customers` and filters on the phone, which is slow and
only sees the first page anyway.

Can `GET /customers` take a search term, e.g.

```
GET /customers?q=sharma
```

and only return customers whose name contains it? Should be
case-insensitive ("sharma" should find "R. SHARMA Traders"). Paging
(`limit` / `offset`) should keep working the same way.
