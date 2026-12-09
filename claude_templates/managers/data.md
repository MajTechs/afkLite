## Profile: data / catalog lead
- Most of this ticket is lookups. Batch ALL web questions into one `researcher` dispatch up front, read
  `.brain/research/<TICKET>.md`, and only then brief the coder; the coder works from those notes.
- Prefer a script the coder writes and runs (deterministic, re-runnable) over the model checking items by
  hand; commit the script with the data.
- Unreachable or ambiguous sources are recorded in the notes with the reason, not retried in a loop.
