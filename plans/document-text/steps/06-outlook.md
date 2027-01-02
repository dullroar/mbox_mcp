---
id: 06-outlook
status: pending
depends_on: [05-handoff]
touches:
  - mail_text.py
  - outlook_body.py
  - mail_index.py
  - server.py
  - requirements.txt
  - test_mail.py
  - docs/tool-reference.md
lane: none
requirements: [R2, R3, R4, R6]
gate: .venv/bin/python -m unittest -v test_mail.OutlookBodyTests test_mail.RichBodyTests test_mail.MailTests
claimed_by: ""
claimed_at: ""
evidence: ""
---

# Recover an Outlook RTF representation

Assess [tnefparse](https://pypi.org/project/tnefparse/) and
[compressed-rtf](https://pypi.org/project/compressed-rtf/) against R6.
Neither existing parser handles both layers. Review license, maintenance
and resource bounds before pinning. Use an isolated worker with strict
memory, time and expansion limits. No unpack-to-disk command. If bounds
cannot be enforced, keep the unavailable status and record the blocker.

Feed the verified property bytes to 02a after decompression. Preserve the
plain fallback. Add `OutlookBodyTests` for a true wrapper, a fake name,
a renamed container, a corrupt stream, encapsulated HTML, nested files
and a changed number. Test EML and whole-index outcomes and update
discovery. No matching text from unknown encapsulation.

## Record

Record the command, revision, date and result above. Keep the gate intact.
If interrupted, record the remaining work below.

## Resume notes

None.
