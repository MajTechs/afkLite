# GST invoice service

A small REST API that issues Indian GST tax invoices, with the tax split (CGST + SGST inside a state, IGST across
states), an HSN summary, a monthly GSTR-1 style report and a print-ready JSON layout. Node 20+, ES modules, **no
dependencies** (only Node's built-in modules). Everything is kept in memory.

## Files
- `src/gst.js` — tax rules (ticket 1).
- `src/invoice.js` — invoice computation (ticket 2).
- `src/server.js` — exports `createServer()` returning a Node `http.Server` that is **not** listening yet (tickets 3–5).
  The caller calls `.listen(port)`. Each server has its own empty store.
- `tests/*.test.js` — your own tests, runnable with `node --test`.

## Money
All amounts are **integer paise** (₹1 = 100 paise) in code and in the API. "Round" in this spec always means
round half up to the nearest integer (`Math.round` works for the non-negative values here; for negatives round half
away from zero).

## 1. `src/gst.js`
- `RATES` — the array `[0, 0.25, 3, 5, 12, 18, 28]`.
- `splitTax(taxable, rate, intraState)` → `{ cgst, sgst, igst }` (paise).
  - intra-state: `cgst = sgst = round(taxable × rate / 200)`, `igst = 0`.
  - inter-state: `igst = round(taxable × rate / 100)`, `cgst = sgst = 0`.
  - `taxable` must be a non-negative safe integer (else `TypeError`); `rate` must be one of `RATES` (else `RangeError`).
  - Example: `splitTax(10050, 18, true)` → `{ cgst: 905, sgst: 905, igst: 0 }`; `splitTax(10050, 18, false)` → `{ cgst: 0, sgst: 0, igst: 1809 }`.
- `isStateCode(code)` → true for a two-character string `"01"`–`"38"` or `"97"`; false otherwise (including numbers).
- `validateGstin(gstin)` → boolean. A GSTIN is 15 characters:
  1. two characters: a state code (`isStateCode`);
  2. ten characters: a PAN — 5 uppercase letters, 4 digits, 1 uppercase letter;
  3. one character `1`–`9` or `A`–`Z` (entity number);
  4. the letter `Z`;
  5. a check character. Using the alphabet `0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ` (value = index), for each of the
     first 14 characters at zero-based position `i`: `p = value × (i even ? 1 : 2)`, `sum += floor(p / 36) + p % 36`.
     The check character is the alphabet character at `(36 − sum % 36) % 36`.
  Lowercase input is invalid. Non-strings → false. Example valid GSTINs: `27AAPFU0939F1ZV`, `29AAGCB7383J1Z4`.
- `stateOfGstin(gstin)` → its first two characters (no validation).
- `validateHsn(code)` → true for a string of exactly 4, 6 or 8 digits; false otherwise.

## 2. `src/invoice.js`
- `class InvoiceError extends Error` with `errors`: an array of `{ field, message }`.
- `buildInvoice(input)` → the computed invoice (a new object; `input` is not modified). Input:

```json
{ "date": "2026-10-27",
  "supplier": { "name": "Acme Traders", "gstin": "27AAPFU0939F1ZV" },
  "buyer": { "name": "Bharat Stores", "gstin": "29AAGCB7383J1Z4", "stateCode": "29" },
  "placeOfSupply": "29",
  "items": [ { "description": "Steel bolts", "hsn": "7318", "qty": 10, "unitPrice": 1250, "discount": 0, "rate": 18 } ] }
```

- Validation — collect **every** problem, then throw one `InvoiceError` if there are any. `field` is the path shown:
  - `date`: a real calendar date `YYYY-MM-DD`.
  - `supplier.name`, `buyer.name`: non-empty strings after trimming.
  - `supplier.gstin`: required, `validateGstin`.
  - `buyer.gstin`: optional; when present (non-empty) must pass `validateGstin`.
  - `buyer.stateCode`: optional; when present must pass `isStateCode`.
  - `placeOfSupply`: optional; when present must pass `isStateCode`. When absent it is the buyer GSTIN's state, else
    `buyer.stateCode`; if none of the three is available → error on field `placeOfSupply`.
  - `items`: a non-empty array (else error on `items`). For each item `i`: `items[i].description` non-empty,
    `items[i].hsn` passes `validateHsn`, `items[i].qty` a positive integer, `items[i].unitPrice` a non-negative safe
    integer, `items[i].discount` (optional, default 0) a non-negative integer no larger than `qty × unitPrice`,
    `items[i].rate` one of `RATES`.
- Computation:
  - `supplierState` = `stateOfGstin(supplier.gstin)`; `intraState` = `supplierState === placeOfSupply`.
  - Each line: `gross = qty × unitPrice`, `taxable = gross − discount`, then `splitTax(taxable, rate, intraState)`,
    `tax = cgst + sgst + igst`, `total = taxable + tax`.
  - Totals: `taxable`, `cgst`, `sgst`, `igst`, `tax`, `total` — sums over the lines.
  - `grandTotal` = `total` rounded to whole rupees (a multiple of 100, half up: 50 paise rounds up);
    `roundOff = grandTotal − total` (may be negative).
  - `hsnSummary`: one row per distinct `(hsn, rate)` pair, sorted by `hsn` (string order) then `rate` ascending:
    `{ hsn, rate, qty, taxable, cgst, sgst, igst }` — sums of the lines in the group.
  - `amountInWords`: `grandTotal` in rupees in words, Indian system (crore, lakh, thousand, hundred), each word
    capitalised, single spaces, no "and", no hyphens, framed as `Rupees … Only`. Examples: 0 → `Rupees Zero Only`;
    ₹21 → `Rupees Twenty One Only`; ₹1,23,456 → `Rupees One Lakh Twenty Three Thousand Four Hundred Fifty Six Only`;
    ₹10,05,00,000 → `Rupees Ten Crore Five Lakh Only`; ₹1,25,00,00,000 → `Rupees One Hundred Twenty Five Crore Only`
    (the crore count is written the same way as any number below 1,000).
- Output shape (extra fields are allowed):

```json
{ "date": "2026-10-27", "supplier": {...}, "buyer": {...}, "supplierState": "27", "placeOfSupply": "29",
  "intraState": false,
  "lines": [ { "description": "Steel bolts", "hsn": "7318", "qty": 10, "unitPrice": 1250, "discount": 0, "rate": 18,
               "gross": 12500, "taxable": 12500, "cgst": 0, "sgst": 0, "igst": 2250, "tax": 2250, "total": 14750 } ],
  "totals": { "taxable": 12500, "cgst": 0, "sgst": 0, "igst": 2250, "tax": 2250, "total": 14750,
              "roundOff": 50, "grandTotal": 14800 },
  "hsnSummary": [ { "hsn": "7318", "rate": 18, "qty": 10, "taxable": 12500, "cgst": 0, "sgst": 0, "igst": 2250 } ],
  "amountInWords": "Rupees One Hundred Forty Eight Only" }
```

## 3. API (`src/server.js`)
All responses are JSON (`Content-Type: application/json`). Errors are `{ "error": "<message>" }` unless stated.
- `POST /invoices` — body is the `buildInvoice` input.
  - Malformed JSON → `400`. Validation errors → `422` with `{ "errors": [ { field, message } ] }`.
  - Success → `201` with the invoice plus `id`, `number` and `status: "issued"`.
  - `number` is `<FY>/<seq>`: the Indian financial year of `date` (1 April – 31 March) written `2026-27` (the first year, a hyphen, the last two digits of the next year: `2099-00`), and a
    4-digit sequence starting at `0001` for each financial year, in order of creation. `id` is `number` with `/`
    replaced by `-` (e.g. `2026-27/0001` → `2026-27-0001`).
- `GET /invoices/:id` → `200` with the invoice, or `404`.
- `GET /invoices` → `200` `{ "invoices": [...] }` sorted by `number` (financial year, then sequence). Optional query
  filters, all combined with AND: `from` and `to` (inclusive `YYYY-MM-DD` on `date`), `gstin` (matches the buyer's
  GSTIN), `status` (`issued` or `cancelled`; default: both). A bad `from` / `to` / `status` → `400`.
- Any other path → `404`; a known path with a method it doesn't support → `405`.

## 4. Cancellation and the GSTR-1 report
- `POST /invoices/:id/cancel` → `200` with the invoice now `status: "cancelled"`; already cancelled → `409`;
  unknown → `404`. A cancelled invoice keeps its number (numbers are never reused).
- `GET /reports/gstr1?month=YYYY-MM` → `200` with the month's **issued** invoices (cancelled ones are left out),
  by invoice `date`. A missing or bad `month` → `400`.

```json
{ "month": "2026-10",
  "b2b":  [ { "gstin": "29AAGCB7383J1Z4", "invoices": 2, "taxable": 0, "cgst": 0, "sgst": 0, "igst": 0 } ],
  "b2cl": [ { "number": "2026-27/0003", "placeOfSupply": "07", "taxable": 0, "igst": 0, "grandTotal": 0 } ],
  "b2cs": [ { "placeOfSupply": "27", "rate": 18, "taxable": 0, "cgst": 0, "sgst": 0, "igst": 0 } ],
  "hsn":  [ { "hsn": "7318", "rate": 18, "qty": 0, "taxable": 0, "cgst": 0, "sgst": 0, "igst": 0 } ],
  "totals": { "invoices": 0, "taxable": 0, "cgst": 0, "sgst": 0, "igst": 0, "tax": 0 } }
```

  - `b2b`: invoices whose buyer has a GSTIN, one row per buyer GSTIN (sorted by GSTIN), summing invoice totals.
  - `b2cl`: invoices without a buyer GSTIN that are inter-state **and** have `grandTotal` greater than ₹1,00,000
    (10000000 paise), one row each, sorted by number.
  - `b2cs`: every other invoice without a buyer GSTIN, summed per `(placeOfSupply, rate)` from their lines, sorted
    by place of supply then rate.
  - `hsn`: every reported invoice's lines summed per `(hsn, rate)`, sorted like `hsnSummary`.
  - `totals`: the number of reported invoices and the sums of their totals (`tax = cgst + sgst + igst`).

## 5. Print layout and idempotent create
- `GET /invoices/:id/print` → `200` with a print-ready layout (all money as display strings):

```json
{ "title": "Tax Invoice",            // "Tax Invoice (Cancelled)" when cancelled
  "number": "2026-27/0001", "date": "27-10-2026",
  "supplier": { "name": "...", "gstin": "...", "state": "27" },
  "buyer": { "name": "...", "gstin": "...", "state": "29" },        // gstin "" when absent; state = place of supply
  "columns": ["#", "Description", "HSN", "Qty", "Rate", "Taxable", "IGST", "Total"],
  "rows": [ ["1", "Steel bolts", "7318", "10", "₹12.50", "₹125.00", "₹22.50", "₹147.50"] ],
  "totals": [ ["Taxable value", "₹125.00"], ["IGST", "₹22.50"], ["Round off", "₹0.50"], ["Grand total", "₹148.00"] ],
  "amountInWords": "Rupees One Hundred Forty Eight Only" }
```

  - Intra-state invoices have `"CGST", "SGST"` in place of `"IGST"` in `columns` and in each row, and `totals` rows
    `["CGST", …], ["SGST", …]` in place of `["IGST", …]`.
  - The `Rate` column is the unit price; `Total` is the line total.
  - Money format: `₹` then rupees with Indian digit grouping (last three digits, then groups of two:
    `₹1,23,45,678.90`) and exactly two decimals; negatives as `-₹0.50`.
  - Unknown id → `404`.
- `POST /invoices` with an `Idempotency-Key` header: the first request with a key behaves as usual and remembers
  the result. A later request with the same key and the same JSON body (compared after parsing, key order
  ignored) returns `200` with the same invoice and creates nothing. The same key with a different body → `409`.
  Requests without the header are never deduplicated.

## Acceptance (every ticket)
- Behaves exactly as above; `node --test` passes with meaningful tests of your own; work committed to git.
