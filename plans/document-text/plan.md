---
gist: "Read me when: comparing plain, HTML and RTF mail or tracing passages through replies and forwards."
---

# Compare mail bodies with published text

**Proposed.** Add opt-in text evidence to `export_review_index` and
`inspect_eml`. Keep the existing defaults. Start with the [mail contract](./spec.md).

A message can carry plain text, HTML and RTF. A document can match one,
several or none. Fingerprint each version once. If they disagree,
show the disagreement. Joining them would double the words. Choosing
one silently could hide a changed price or a different instruction.

## Approach

The current `mail_index._fingerprint` deliberately includes part types,
order and link information. Keep it. Its existing `text_sha256` cannot
answer whether a single plain alternative matches a Markdown article.
The new profiles compare body text. The old three digests keep their
separate meanings. See the [index reference](../../docs/tool-reference.md#review-a-whole-mailbox).

[Pandoc plan #28](https://github.com/dullroar/pandoc_mcp/pull/28) defines the shared
`document-text` specification and the two profiles. Copy the reviewed
standard-library module and fixed vectors at a recorded revision. RTF
alone needs the shared sandboxed Pandoc reader. Keep MIME parsing, part
selection, private storage and message identity here. A request to trace
a chain can give `text_match_mcp` a [private token bundle](./passages.md).
Normal indexing requires no peer calls or network access.

## Steps

| Step | Result | Needs |
| --- | --- | --- |
| [01](./steps/01-profiles.md) | Pin the reviewed profiles and independent examples. | Document step 01 |
| [02](./steps/02-mime.md) | Extract each eligible body part exactly once. | 01 |
| [02a](./steps/02a-rtf.md) | Read direct RTF bodies and flag Outlook containers. | 02 and document step 02 |
| [03](./steps/03-index.md) | Store private results in the review index. | 02a |
| [04](./steps/04-eml.md) | Give standalone EML the same opt-in results. | 03 |
| [05](./steps/05-handoff.md) | Test mail, documents and attachments together. | 04 and document step 06 |
| [06](./steps/06-outlook.md) | Recover compressed RTF from Outlook mail. | 05 |
| [07](./steps/07-passages.md) | Preserve quote depth and thread evidence. | 06 |
| [08](./steps/08-bundle.md) | Export bounded passage inputs for the matcher. | 07 |
| [09](./steps/09-trace.md) | Verify a five-client chain through the orchestrator. | 08 and suite integration |

## Parallelism and test schedule

Run the mail steps in order. The repositories can work independently
between handoffs. Check each external prerequisite before claiming a
step. Run `python3 scripts/plan_preflight.py plans/document-text`
before execution.

- Use each step's focused gate. Steps 01, 05 and 09 add shared fixtures and
  owe the full level in `test-levels.toml` before merge.
- Run the [complete local and hosted checks](../../AGENTS.md#local-and-hosted-verification)
  on the plan head. Keep `test_mail` separate from test discovery.
- Record the independent two-server run in step 05. Never use real mail
  as a fixture. A missing peer cannot count as a passing integration.

## Risks

Short replies cause many hits. Show the short-text flag and retain sender,
date, quote, thread and attachment evidence in the private review. A shared
body never proves that two messages or their destinations are identical.
