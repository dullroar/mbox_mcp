---
id: 08-bundle
status: pending
depends_on: [07-passages]
touches:
  - mail_passages.py
  - server.py
  - test_mail.py
  - docs/tool-reference.md
  - README.md
lane: none
requirements: [R3, R4, R7]
gate: .venv/bin/python -m unittest -v test_mail.BundleTests test_mail.MailTests
claimed_by: ""
claimed_at: ""
evidence: ""
---

# Expose a bounded private comparison bundle

Implement the new `export_passage_bundle` tool and advertise its limits.
Use the current source checks and no-replace staging. Match the reviewed
`passage_bundle_v1` contract from `orchestrator_mcp` plan `text-match`
step 01. Include a discoverable example and error recovery guidance.

Extend the exact stdio tool list and call the tool in the existing session.
In `BundleTests` verify integer equality within one selection, part and
region ordering, exclusions and the private offset map. Confirm that
markers from body text and headers never appear. Test source changes,
bad offsets, excessive size, failed publication and a missing peer.

## Record

Record the command, revision, date and result above. Keep the gate intact.
If interrupted, record the remaining work below.

## Resume notes

None.
