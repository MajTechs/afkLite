# Book goes back on the shelf when someone cancels a hold that's ready for pickup

Holds queue problem reported by our circulation team:

1. "The Thursday Murder Club" is out, three members (A, B, C) place holds in that order
2. the copy comes back, A gets the "ready for pickup" notice — so far so good
3. A cancels the hold in the app (already bought the book)
4. the copy shows as **available** on the shelf and a walk-in borrowed it the same afternoon. B, who was next in line, is still "waiting" and is not happy.

Same thing happens when the pickup window runs out: after the nightly `shelf expire-holds` the copy just becomes available instead of going to the next person waiting.

Expected: the copy should go to whoever is next in the queue, and only go back on the shelf if nobody else is waiting.
