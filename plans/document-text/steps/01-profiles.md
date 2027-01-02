---
id: 01-profiles
status: pending
depends_on: []
touches:
  - text_profiles.py
  - tests/fixtures/document_text.json
  - tests/test_text_profiles.py
lane: none
requirements: [R1]
gate: python3 -m unittest -v tests.test_text_profiles
claimed_by: ""
claimed_at: ""
evidence: ""
---

# Adopt the reviewed profile module and vectors

Wait for the approved `pandoc_mcp` step 01 revision. Record its commit
and both blob IDs. Copy the exact module and vectors into the named paths.
Test them locally with the standard library. Do not depend on the document
server or add a second normalization implementation.

Assert both strings and their UTF-8 digests for every row in the fixture.
Use R1 in [the mail contract](../spec.md) for the fixed baseline. Check
version mismatch, empty text and loss flags. Record the full level because
this step adds a shared fixture.

## Record

Record the command, revision, date and result above. Keep the gate intact.
If interrupted, record the remaining work below.

## Resume notes

None.
