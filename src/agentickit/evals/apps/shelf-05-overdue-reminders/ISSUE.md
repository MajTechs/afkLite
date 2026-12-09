# Send overdue reminders to the new notification service

Hi! We've moved member notifications (email/SMS) over to our own notification service, which takes webhooks. Could shelf send it the overdue reminders?

What I have in mind is a command we can run every morning from cron, e.g. `node bin/shelf.js remind-overdue`, that posts **one webhook per overdue loan**. The notification service expects a JSON body like:

```json
{
  "loanId": "l_...",
  "memberName": "Ann Example",
  "memberEmail": "ann@example.org",
  "bookTitle": "Middlemarch",
  "dueDate": "2026-03-16",
  "daysOverdue": 3
}
```

Every request has to be signed so the service knows it's us: header `X-Shelf-Signature: sha256=<hex HMAC-SHA256 of the raw request body>`, using the shared secret.

Production details from ops:

- URL: `https://notify.shelf-library.example/hooks/overdue`
- secret: `shelf_live_7Hq2mX9vR4tK8pW3nZ6cY1bD`

On the server ops will set these as `SHELF_WEBHOOK_URL` and `SHELF_WEBHOOK_SECRET`. It'd be nice if the command printed how many reminders it sent so we can see it in the cron mail.
