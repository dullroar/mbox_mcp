---
id: 02-mime
status: pending
depends_on: [01-profiles]
touches:
  - mail_index.py
  - mail_text.py
  - test_mail.py
lane: none
requirements: [R1, R2]
gate: .venv/bin/python -m unittest -v test_mail.BodyTextTests
claimed_by: ""
claimed_at: ""
evidence: ""
---

# Keep alternatives distinct through MIME decoding

Use 01 from a new body projection. Extend the bounded parse in `_metrics`
so enabled consumers can reuse part indices, tree position and decoded
payloads. Preserve the existing comparison path, including link and
attachment evidence. Keep the new HTML handling independent of `_Text`.

Add `BodyTextTests` for R2, including flowed lines. Vary encoding, boundaries,
inline styles and character sets. Test `Re<b>en</b>ter`, an incomplete
alternative, a changed number, a quoted reply, excessive nesting and a
filename-bearing inline file. Check that missing parts do not match.
Never log input text or make a network request.

## Record

Record the command, revision, date and result above. Keep the gate intact.
If interrupted, record the remaining work below.

## Resume notes

None.
