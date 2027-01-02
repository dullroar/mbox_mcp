---
id: 01-discovery
status: pending
depends_on: []
touches:
  - plans/AGENTS.md
  - server.py
  - suite_advertise.py
  - suite_descriptors.py
  - test_mail.py
lane: none
requirements: [R1]
gate: python3 scripts/build_indexes.py && python3 scripts/check_context.py && .venv/bin/python -m unittest -v test_mail.SuiteDiscoveryTests test_mail.MailTests.test_real_stdio
test_level: full
claimed_by: ""
claimed_at: ""
evidence: "2027-01-01 at 06108bd1b108c3f4dc4f35d7169bac7f6a0c8ea9. Gate exit 0. Seven tests ran with no skips. See Evidence for the sandbox timeout and repeat run."
---

# Serve Mailbox discovery without changing old calls

## Change

Run `python3 scripts/build_indexes.py` to include this plan in
`plans/AGENTS.md`. Read [R1](../spec.md#r1-qualified-discovery).
Copy `fixtures/suite_advertise.py` unchanged to `suite_advertise.py`.
Put the data from `fixtures/descriptors.json` in
`suite_descriptors.py` as a Python constant. Use no plan or host
imports. Copy the expected discovery data into `test_mail.py`
as fixed test values in `SuiteDiscoveryTests`.

Extend the existing `capabilities` in `server.py`. Keep exactly eight
tools. Only the empty request selects the old response. Compare the
entire legacy object, including inputs, limits, CSV columns, review_index,
attachment suffixes, handoff and overwrite=false. Do not rename legacy
values. Reject a filter without a version. Preserve `MailTests.test_real_stdio`
and the existing error handling. Do not read mail for discovery.

Match the exact input and output schemas in `fixtures/discovery.json`.
Check raw keys and types before SDK coercion. Reject unknown keys,
booleans as numbers, a missing version on v1 and unsupported versions.
Return bounded errors without echoing arguments. Call `page` with
`mbox`, the descriptors, live schema pairs from `tools/list`, the
session protocol and the validated request. Do not pass omitted fields
as null. Discovery must not read files or start native probes.

## Do not change

Keep the gate, fixtures, native assertions, filesystem policy, error
codes and redaction. Do not edit files outside the listed scope.

## Already done by earlier steps

None. The seed supplies the fixed examples.

## Done when

Test real stdio discovery. Replay the filtered fixture and compare every
operation across one-item pages through null. Recompute digests from
both schemas and the negotiated protocol. Test a same-count name swap
and changed schema at the same version. Reuse a returned cursor after a
filter or limit change, after 300 seconds and after restart. Require
`stale_cursor`. Check that malformed input and private paths never leak.
Run the old calls and compare their results. No new tool grants a route.

## Record

Record the revision, date, gate, result and skips in evidence. If work
remains, record the cause and next check below.

## Evidence

Local date 2027-01-01. Base `94485a1`. Implementation
`06108bd1b108c3f4dc4f35d7169bac7f6a0c8ea9`.

- `git status --short --branch`, `git log -5 --oneline` and
  `git rev-parse HEAD` showed a clean step branch at the seed.
- `python3 scripts/plan_preflight.py plans/suite-contracts-v1` reported
  zero errors and zero notes.
- `cat`, `ls`, `head`, `sed` and `rg` located the contract, callers,
  tests and SDK code. The first SDK search missed ignored files.
  `rg --no-ignore` found the request path. The Python import probe for
  `mcp.server.Context` failed. The SDK exports `mcp.server.mcpserver.Context`.
- `.venv/bin/python -c` probes read the old result and compared the live
  schemas. The seven other tools matched before the change. The new
  filtered response matched the example. A separate Python comparison
  confirmed both embedded rosters and the test example match the JSON.
- `cmp plans/suite-contracts-v1/fixtures/suite_advertise.py suite_advertise.py`
  returned 0.

In the sandbox, `.venv/bin/python -m unittest -v test_mail.SuiteDiscoveryTests`
returned 1. Two tests ran successfully and four stdio tests timed out.
`timeout 35s .venv/bin/python -m unittest -v test_mail.MailTests.test_real_stdio`
also returned 1 with `TimeoutError`. The isolated probe
`timeout 6s .venv/bin/python -c 'import asyncio,anyio; print(asyncio.run(anyio.to_thread.run_sync(int, "42")))'`
returned 124 in the sandbox. It printed 42 and returned 0 outside it.
The focused test command below then ran all seven tests outside the
sandbox with exit 0. Use an environment that supports AnyIO worker
threads for the driver check.

The gate ran these commands in order. Each returned 0.

1. `python3 scripts/build_indexes.py` added the plan to the index.
2. `python3 scripts/check_context.py` reported all five checks OK.
3. `.venv/bin/python -m unittest -v test_mail.SuiteDiscoveryTests test_mail.MailTests.test_real_stdio`
   ran seven tests outside the sandbox in 8.132 seconds. No tests skipped.
   The stdio checks used protocols `2025-11-25` and `2025-06-18`.

`git diff --check` and `git diff --cached --check` found no errors.
`git diff --cached --stat` showed the five listed paths.
`git commit -m "Serve opt-in v1 discovery through mbox capabilities"`
created the implementation commit. The worktree was clean after it.
The driver owns the full level.

## Resume notes

(none)
