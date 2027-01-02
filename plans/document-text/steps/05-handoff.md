---
id: 05-handoff
status: pending
depends_on: [04-eml]
touches:
  - README.md
  - docs/tool-reference.md
  - tests/fixtures/document_handoff.json
  - test_mail.py
lane: none
requirements: [R1, R3, R4, R5]
gate: .venv/bin/python -m unittest -v test_mail.HandoffTests && python3 scripts/check_context.py
claimed_by: ""
claimed_at: ""
evidence: ""
---

# Prove the document and email results agree

Pin and copy the document step 06 fixture. Add offline `HandoffTests`
for R5. Verify the expected bytes independently. Include links that
change under the same label, an encoded text attachment with a neutral
suffix, an RTF attachment and three alternatives. Change only the HTML
in a second case and check the conflict flag.

Document the option, SQL for distinct message hits, exclusions, privacy
and the independent review signals. Describe the verified attachment
path. In a separate release check run both stdio servers on the same
synthetic cases, including the DOCX and attachment. Use matching Unicode
versions. Check fresh discovery. Verify the closed index and each handoff
before comparing. Keep the trial independent of normal CI.

Record both revisions, results and the full gate in evidence. Leave this
step open if the paired trial has not passed.

## Record

Record the command, revision, date and result above. Keep the gate intact.
If interrupted, record the remaining work below.

## Resume notes

None.
