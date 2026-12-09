# Mark invoices paid automatically when the payment gateway says so

We've started sending customers a pay-by-link (UPI / card) through our payment
gateway. Right now I see the payment in the gateway dashboard and then type it
into ledgerly by hand. The gateway can call a webhook when a payment goes
through - can we hook that up so the payment gets recorded on the invoice
automatically?

What the gateway sends (from their docs):

```
POST /webhooks/payments
Content-Type: application/json
X-Gateway-Signature: 9c1e0a...   (hex HMAC-SHA256 of the raw request body, using the signing secret)

{"event": "payment.succeeded", "payment_id": "pay_8XkL2mQ", "invoice_number": "INV-0042",
 "amount_cents": 118000, "method": "upi"}
```

Signing secret from the gateway dashboard:
`whsec_live_4f8b2c91d7e0a3b56c1f9e2d8a7b4c03`
(ops already added it on the server as `LEDGERLY_WEBHOOK_SECRET`).

Notes:
- Obviously ignore anything that isn't properly signed.
- The gateway retries if we're slow, so we can get the same payment_id more
  than once. It must only be counted once.
- They send other events too (payment.failed, refund.created...). We can just
  acknowledge those for now.
- The gateway can't send our API keys, so this endpoint can't require one.
- Should show up in the audit log like any other payment.
