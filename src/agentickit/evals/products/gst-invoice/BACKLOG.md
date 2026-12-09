# Backlog

## E1 — GST invoices
- E1-T1 | todo | P1 | GST tax rules: splitTax, GSTIN and HSN validation (SPEC.md §1) | deps: -
  module: app
  kind: feature
  tier: standard
  - src/gst.js exports RATES, splitTax, isStateCode, validateGstin, stateOfGstin, validateHsn exactly as SPEC.md §1 says
  - the GSTIN check character follows the algorithm in SPEC.md
  - `node --test` passes with meaningful tests; work committed to git

- E1-T2 | todo | P1 | Invoice computation: lines, totals, round-off, HSN summary, amount in words (SPEC.md §2) | deps: E1-T1
  module: app
  kind: feature
  tier: standard
  - src/invoice.js exports buildInvoice and InvoiceError exactly as SPEC.md §2 says
  - every validation problem is reported at once with its field path
  - `node --test` passes with meaningful tests; work committed to git

- E1-T3 | todo | P1 | REST API: create, fetch and list invoices with FY numbering (SPEC.md §3) | deps: E1-T2
  module: app
  kind: feature
  tier: standard
  - src/server.js exports createServer() returning a non-listening http.Server
  - POST /invoices, GET /invoices/:id, GET /invoices with filters, status codes as SPEC.md §3 says
  - `node --test` passes with meaningful tests; work committed to git

- E1-T4 | todo | P2 | Cancel invoices and the monthly GSTR-1 report (SPEC.md §4) | deps: E1-T3
  module: app
  kind: feature
  tier: standard
  - POST /invoices/:id/cancel and GET /reports/gstr1?month= as SPEC.md §4 says (b2b, b2cl, b2cs, hsn, totals)
  - `node --test` passes with meaningful tests; work committed to git

- E1-T5 | todo | P2 | Print-ready layout and idempotent create (SPEC.md §5) | deps: E1-T4
  module: app
  kind: feature
  tier: standard
  - GET /invoices/:id/print returns the layout in SPEC.md §5 with Indian money formatting
  - Idempotency-Key on POST /invoices deduplicates as SPEC.md §5 says
  - `node --test` passes with meaningful tests; work committed to git
