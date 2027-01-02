# Compare mail bodies with documents

## Goal

Find a message that contains the same words as a document or another
message. Identify the matching MIME part and show when other parts differ.
Keep the mailbox, original message and attachments separate.

## Ralph loop prompt

> Work on `document-text` after approval. Read `AGENTS.md`, this goal,
> `plan.md`, `spec.md` and your step. Use only the assigned worktree and
> branch. Change only the files in `touches` and the step record.
> Keep gates intact. Use synthetic messages. Keep receipts outside Git.
> Record revision, date, command and result before marking the step done.
> Commit progress. If interrupted, set `in_progress` and write resume notes.
> If blocked, record why and set `blocked`. Never substitute a different
> profile when the approved peer revision is unavailable.

## Done when

- The private index and a standalone EML agree on the same body parts.
- A real document and the plain, HTML and RTF alternatives of an email produce
  matching versioned fingerprints. Different links, files and quoted
  replies remain visible as separate evidence.
- Reviewers can trace reused passages across clients and distinguish new
  material from quotes without exporting the raw message body.
- Existing fingerprints and default privacy behavior pass their original
  tests. The full local and hosted gates pass.

## Out of scope

No access to live mail, account changes, new retention rules, automatic
message grouping decisions, classification of people or body text exports.
