---
id: 04-eml
status: pending
depends_on: [03-index]
touches:
  - server.py
  - mail_text.py
  - test_mail.py
lane: none
requirements: [R2, R4]
gate: .venv/bin/python -m unittest -v test_mail.EmlTextTests test_mail.MailTests
claimed_by: ""
claimed_at: ""
evidence: ""
---

# Match an EML to the source mailbox offset

Expose the R4 flag on `inspect_eml`. Share the bounded message handling
from 02. Preserve the stricter EML cap and all `_parts` checks. Keep
`export_attachment` independent of body processing. Extend capabilities
and existing stdio tests without removing registration checks.

In `EmlTextTests` export a synthetic message, verify both identities and
check each part against the index from 03. Include an escaped envelope
line, a changed source, a damaged body, a standalone EML and an oversized
message. Test both old and opt-in response shapes. Verify every saved
attachment against its selected part.

## Record

Record the command, revision, date and result above. Keep the gate intact.
If interrupted, record the remaining work below.

## Resume notes

None.
