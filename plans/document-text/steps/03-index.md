---
id: 03-index
status: pending
depends_on: [02a-rtf]
touches:
  - mail_index.py
  - mail_text.py
  - server.py
  - test_mail.py
lane: none
requirements: [R2, R3, R6]
gate: .venv/bin/python -m unittest -v test_mail.BodyTextTests test_mail.IndexTextTests test_mail.MailTests
claimed_by: ""
claimed_at: ""
evidence: ""
---

# Add opt-in results to a private review index

Add a strict Boolean option to `export_review_index` and advertise it in
`capabilities`. Use 02 inside the current scan. Stage the new tables with
the existing index. Keep selected failures visible, even on a header
error. Key part rows by offset and existing part index. Keep results
bounded and private. Never append to an old index.

Add `IndexTextTests` and extend the real stdio assertions in `MailTests`.
Check every R3 scope and limit. Prove that defaults preserve the old
schema and metrics. Keep the existing label, link, quote and repeated
file tests. Test no publication on failure and no body marker in logs,
SQLite files or MCP results.

## Record

Record the command, revision, date and result above. Keep the gate intact.
If interrupted, record the remaining work below.

## Resume notes

None.
