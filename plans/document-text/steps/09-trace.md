---
id: 09-trace
status: pending
depends_on: [08-bundle]
touches:
  - tests/fixtures/mail_passages.json
  - test_mail.py
  - docs/tool-reference.md
lane: none
requirements: [R5, R6, R7]
gate: .venv/bin/python -m unittest -v test_mail.ChainTests && python3 scripts/check_context.py
claimed_by: ""
claimed_at: ""
evidence: ""
---

# Test the five-client chain and verify the live workflow

Use only the synthetic chain in [the contract](../passages.md).
Record expected offsets, roles and ties in the fixture. Test the mail
side offline in `ChainTests`. Check accepted and ambiguous links, false
positives and incomplete evidence. Document the two-step workflow.

With the reviewed host policy and matcher from the suite plan, run the
saved workflow over stdio. Compare direct and orchestrated evidence,
including the changed number. Test rejection of a modified artifact.
Record exact revisions, full local level and hosted results. A skipped
paired trial keeps this step open.

## Record

Record the command, revision, date and result above. Keep the gate intact.
If interrupted, record the remaining work below.

## Resume notes

None.
