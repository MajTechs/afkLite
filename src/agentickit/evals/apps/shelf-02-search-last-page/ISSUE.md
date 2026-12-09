# Book search never shows the last page

Searching the catalogue for "history" says **page 1 of 2**, and page 2 ends with History 20. We have 23 history books — the last three never show up in the search screen. If I edit the URL by hand to `page=3` they're there, so the data is fine, it's the page count that's wrong.

It seems to happen whenever the number of results isn't a round number. With exactly 20 results it's correct.

I think the member list on the admin page has the same problem (we've got members we can only find by searching their name).
