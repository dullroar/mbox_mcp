---
id: 02-handoff
status: done
depends_on: [01-discovery]
touches:
  - test_mail.py
lane: none
requirements: [R2, R3]
gate: .venv/bin/python -m unittest -v test_mail.SuiteHandoffTests test_mail.MailTests.test_page_and_resume test_mail.MailTests.test_eml_attachment test_mail.MailTests.test_source_change_during_export_discards_staged_file test_mail.MailTests.test_no_overwrite_including_publish_race test_mail.MailTests.test_index_is_global_private_and_uses_explicit_rules_before_the_catch_all
test_level: full
claimed_by: codex cli-default
claimed_at: "2027-01-02T02:45:00Z"
evidence: gate passed 2027-01-02 at tree 06dde75cde02 (driver-verified)
---

# Check mailbox pages and review indexes

## Change

Implement all [R2 and R3 cases](../spec.md#requirements) in
`test_mail.py` under `SuiteHandoffTests`. Add tests only. Keep the discovery tests.
Use the existing synthetic setup and native calls. Copy the fixed
`fixtures/handoff.json` values into the test. Compare the producer
arguments with the role mapping. Run the producer on a private source
and check its result and the actual derivative independently.

Use the fixed consumer as a test double. Bind the exact `$file` path
and producer ID to a receipt for the final size and digest. Compare
the qualified consumer and its native arguments with the fixture.
Require a single input root and both grants. Check rejection before
any consumer call for a stale digest, missing receipt, changed path,
wrong producer, failed item, partial result or denied grant. Never
derive a path from returned text. Keep the host logic out of production.

## Do not change

Keep the gate, fixtures, native assertions, filesystem policy, error
codes and redaction. Do not edit files outside the listed scope.

## Already done by earlier steps

01-discovery supplies the reviewed roster and the portable helper.

## Done when

The domain cases and exact handoff pass with no peer installed.
Check that failure leaves the source unchanged and sends no consumer
call. Keep raw results, paths and diagnostic text private. Retain only
counts and bounded codes in public evidence.

## Record

Record the revision, date, gate, result and skips in evidence. If work
remains, record the cause and next check below.

## Evidence

Local date 2027-01-01. Base `55ca259caf01ba6eb915906dc12d76f75f0f9dc0`.
Test commit `415fb36b114ee3e8ba07e4796f04d26125e5077a`.

- `git status --short --branch`, `git log -5 --oneline` and
  `git rev-parse HEAD` showed a clean step branch at the discovery merge.
  `date +%F` gave the local date.
- `cat`, `ls`, `head`, `rg` and `sed` located the plan, fixtures, test
  setup, role map, native calls, grant checks and publication code.
- `python3 scripts/plan_preflight.py plans/suite-contracts-v1` reported
  zero errors and zero notes.
- `.venv/bin/python -m unittest -v test_mail.SuiteHandoffTests` returned
  0 on each run. The runs covered 3, 6 and 7 tests. No tests skipped.
- `.venv/bin/python -c 'import json, pathlib, test_mail; assert test_mail.SuiteHandoffTests.HANDOFF == json.loads(pathlib.Path("plans/suite-contracts-v1/fixtures/handoff.json").read_text())'`
  returned 0. The embedded example matched the fixed fixture.
- `rg "^gate: " plans/suite-contracts-v1/steps/02-handoff.md` supplied
  the unchanged gate. It ran once before the test commit.
  `.venv/bin/python -m unittest -v test_mail.SuiteHandoffTests test_mail.MailTests.test_page_and_resume test_mail.MailTests.test_eml_attachment test_mail.MailTests.test_source_change_during_export_discards_staged_file test_mail.MailTests.test_no_overwrite_including_publish_race test_mail.MailTests.test_index_is_global_private_and_uses_explicit_rules_before_the_catch_all`
  returned 0. All 12 tests ran in 1.296 seconds. No tests skipped.
  The producer and read-only query each counted 2 messages.
  Rejected handoffs made 0 consumer calls.
- `git diff --stat` and `git diff --check` showed only the test addition
  and no whitespace errors. `git add -- test_mail.py` staged the tests.
  `git diff --cached --check` found no errors.
  `git diff --cached --stat` showed one file.
  `git commit -m "Test mailbox paging, message identities and verified review index handoff"`
  created the test commit. The worktree was clean after it.
- `python3 scripts/build_indexes.py` left the indexes unchanged.
  `python3 scripts/check_context.py` reported all five checks OK.
  `git status --short --branch` showed only this evidence file.

The driver owns the full level. The parent owns live peer checks.

## Resume notes

(none)
