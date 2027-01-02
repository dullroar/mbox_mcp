---
id: 07-passages
status: pending
depends_on: [06-outlook]
touches:
  - mail_scan.py
  - mail_text.py
  - mail_passages.py
  - test_mail.py
lane: none
requirements: [R2, R7]
gate: .venv/bin/python -m unittest -v test_mail.QuoteTests test_mail.BodyTextTests
claimed_by: ""
claimed_at: ""
evidence: ""
---

# Preserve quoted regions, reply headers and ambiguous links

Implement the [passage rules](../passages.md) on the parsed representations
from 02 and 06. Map region boundaries before whitespace normalization.
Keep the R2 flowed decoder. Add header expansion with bounds on visited
messages and edges. Keep header and passage evidence independent.

Add `QuoteTests` for nested plain prefixes, citation blocks, RTF paragraphs,
top and bottom posting, inline replies, a forwarded subset and an identical
footer. Test duplicate and cyclic IDs, invalid dates and a missing parent.
No change to the full-body projections.

## Record

Record the command, revision, date and result above. Keep the gate intact.
If interrupted, record the remaining work below.

## Resume notes

None.
