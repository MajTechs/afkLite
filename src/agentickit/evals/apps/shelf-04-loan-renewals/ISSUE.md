# Let members renew their loans

Members keep calling or coming to the desk just to extend a loan. Can we let them renew from the app themselves? Something like `POST /loans/:id/renew`.

What the branch managers agreed on:

- a renewal gives another full loan period (14 days), counted from the **current due date**, not from today
- at most 2 renewals per loan
- no renewal if someone else is waiting for the book (has a hold on it), or if the loan is already overdue — they need to come in for that
- members can only renew their own loans; librarians should be able to renew any loan from the desk
- renewals should show up in the activity log like checkouts and returns do, so we can see what happened when there's a dispute
