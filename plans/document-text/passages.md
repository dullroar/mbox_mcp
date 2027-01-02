# Follow a passage through a reply chain

A full body hash changes with each reply. To see what survived, compare
ordered ranges in individual parts. Keep the original body profiles intact.
The message parser supplies structure. The proposed `text_match` peer finds
repeated and edited text. Neither service infers authorship from similarity.

## Find the messages

Add `export_passage_bundle(path, source_id, offsets, output_path, expand_thread=false)`.
Accept 1–64 distinct verified envelope offsets in one unchanged mailbox.
Allow explicit selection of a forward with no links to the other messages.
Take the mailbox ID from the existing inspection or review index.
The [orchestrator project](https://github.com/dullroar/orchestrator_mcp)
owns plan `text-match` and the shared workflow contract.

If requested, expand from the seeds in one bounded header scan. Use
[Message-ID, In-Reply-To and References](https://www.rfc-editor.org/rfc/rfc5322.html#section-3.6.4).
Keep the direction and order of explicit edges. Use a unique parent ID
for a declared reply. Retain references as ancestry evidence. Flag duplicates,
missing IDs, cycles, contradictory dates and multiple possible parents.
Do not join on subject, recipient list, date or repeated words alone.
Follow replies in both directions for selection. Stop at 64 messages.
Report overflow and ask for narrower seeds. Never silently sample a chain.

## Keep quote boundaries

- Apply [flowed text rules](https://www.rfc-editor.org/rfc/rfc3676.html)
  to declared `format=flowed` plain text. Honor stuffing, `delsp`, quote
  depth and fixed signature separators. Test both kinds of soft break.
  Keep unmarked hard wraps as whitespace. Never join across depth changes.
- Preserve an ordered map of plain `>` levels, HTML block quotes, cite
  markers, forwarded headers, signatures and visible RTF paragraphs. Flag
  Outlook separators, Thunderbird citations, Apple Mail quote blocks and
  Gmail quote containers as clues. Do not require a particular client,
  English attribution or preserved CSS. Uncertain boundaries stay unknown.
- For passage search only, take quote prefixes out of the word stream.
  Keep attribution lines, attached messages and signatures in separate
  regions. Preserve interleaved answers. No candidate may bridge a region,
  part or message boundary. Keep all MIME alternatives with their group.
  Do not count the same quoted span in three alternatives as three replies.

## Private handoff

For each region use the shared `semantically_stripped_v1` tokens. Map equal
tokens across this one selection to equal positive integers in first-seen
order. Discard the dictionary. Do not use a persistent word ID or publish
a reverse map. The IDs reveal patterns. Treat the artifact as private.

Write a new `passage_bundle_v1` JSON under the granted private output root.
Bind the source ID and each selected message's byte SHA-256 to its local
ordinal. Include the profile, Unicode version, part indices, alternative
groups, region roles, depths and token ID arrays. Use zero-based half-open
positions within each region. Express edges as local ordinals. Keep the
ordinal-to-offset map in the private receipt. No headers, raw markup, words,
addresses, filenames or body excerpts. Never mix two bundle dictionaries.

Apply R3 limits, a total of 100,000 tokens and 16 MiB output. Fail closed
on overflow, stale source, invalid offsets or unsafe output. Require at
least two eligible messages. Stage, verify and publish once. Return counts
and artifact identity. Report skipped parts. Use `$file` to bind this exact
file to `text_match.match_passage_bundle`. Require a private route for both.
Only the mail reviewer can resolve a range to its source.

## Acceptance chain

| Message | Synthetic change | Expected evidence |
| --- | --- | --- |
| Outlook | RTF with a plain alternative, two paragraphs | One occurrence with two representations |
| Thunderbird | HTML reply, top note and nested citation | Quote range plus unmatched top note |
| Pine | Rewrap with `>` and insert one answer in the middle | Two matches with an unmatched gap |
| Apple Mail | Forward a subset without reply headers | Shared passage, unknown parent |
| Gmail | Reply all, change a number and retain earlier text | Declared parent plus a separate edit |

Require the same ranges after line ending, transfer encoding and style
changes. Include a second unrelated chain with an identical footer,
a one-word acknowledgment, a duplicate ID and a missing ancestor.
Reject false parents and duplicated counts. Label unmatched words
`unmatched_in_selection`. They can come from missing mail.
