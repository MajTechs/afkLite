# Support page: show a member's loan history

When a member calls about a fine or an "I already returned that!" dispute, the librarian on the support page has no way to see what that member borrowed. `/me/loans` only works for the logged-in member themselves.

Please add an endpoint the support page can call with a member's id, something like `GET /members/:id/loans`, returning the member's whole loan history — current loans **and** returned ones, with due dates, return dates and fines.
