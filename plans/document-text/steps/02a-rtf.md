---
id: 02a-rtf
status: pending
depends_on: [02-mime]
touches:
  - mail_text.py
  - pandoc_body.py
  - requirements.txt
  - test_mail.py
lane: none
requirements: [R2, R6]
gate: .venv/bin/python -m unittest -v test_mail.RichBodyTests test_mail.BodyTextTests
claimed_by: ""
claimed_at: ""
evidence: ""
---

# Read RTF from MIME without exposing the payload

Pin the exact module from document step 02 and its reviewed
`pypandoc_binary` version. Use the same RTF entry point on both media
types. Admit only bounded transfer-decoded RTF. Store the reader version.
Recognize TNEF but record incomplete coverage until step 06.

Add `RichBodyTests` for R6, the three-alternative case and named RTF
files. Include a malformed and an over-limit sibling. Require real Pandoc
in the success case. A missing dependency must not break plain mail.

## Record

Record the command, revision, date and result above. Keep the gate intact.
If interrupted, record the remaining work below.

## Resume notes

None.
