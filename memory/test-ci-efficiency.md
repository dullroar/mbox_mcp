---
gist: "Read me when: you change test setup, CI coverage or merge evidence."
---

# Test and CI efficiency

Keep synthetic mail, private exports and receipts in temporary test folders.

- Profile the complete path before you remove work or claim a speedup. Separate
  local samples from hosted results and note changes in test coverage.
- Reuse immutable setup once per meaningful scope. Copy mutable state for each
  case. Check that refs, files and fake service state cannot leak between cases.
- Preserve assertions when you replace a test command. Map retired checks to
  their retained assertions. Keep gates that have distinct inputs or producers.
- Require successful evidence from the trusted workflow and named jobs for the
  current revision. Reject missing, stale, skipped or failed evidence. Recheck
  the candidate before merge. Do not reuse cached passes for a new revision.
- The CI step `Run all tests` runs `python3 -m unittest discover -s tests`
  for repository controls. Run `.venv/bin/python -m unittest -v test_mail`
  separately for mailbox behavior and real stdio. See the
  [local gate](../AGENTS.md#local-and-hosted-verification) for setup.
- Run `python3 scripts/check_context.py` and `python3 scripts/plan_preflight.py --all`
  for context and plan checks. Use `python3 scripts/secret_guard.py --tracked`
  for tracked files. The PR commit-range scan has a different input.
- The `full` level of `test-levels.toml` equals the local gate in `AGENTS.md`.
  `tests/test_levels_parity.py` compares it with the workflow. Run it after any
  change to the workflow or the declaration.
- A step gate is focused. The full suite runs at acceptance. Do not add the
  full suite to the gate of each step.
- The old-copy test in `tests/test_template_smoke.py` needs the adoption
  history. Report a history skip separately from the mailbox stdio result.
