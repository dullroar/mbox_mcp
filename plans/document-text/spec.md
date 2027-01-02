# Mail text evidence

**Proposed.** The archive request asks for deterministic comparison with
other formats, including email. The additional fields, scope and decisions
below await implementation approval. Preserve the existing [mail contract](../../docs/tool-reference.md).
Use only synthetic fixtures and the files listed in each step.

## R1. One normalization contract

Take `text_profiles.py` and `tests/fixtures/document_text.json` from one
approved revision of [pandoc_mcp](https://github.com/dullroar/pandoc_mcp).
Record the revision and verify both Git blobs. The source proposal lives
in `plans/document-text/spec.md` and moves with its plan into `plans/archive/`.
Never import from a sibling checkout at runtime. Keep the mail install
independent of NLTK. Only the RTF path needs a Pandoc reader.

Pass the complete decoded text of each eligible part to the shared code.
`text_v1` preserves case and punctuation after NFC and whitespace collapse.
`semantically_stripped_v1` turns non-alphanumeric characters into word
boundaries. Neither includes headers, transfer encoding, reader name, MIME
type, URL targets or a part number in the digest. Keep that context outside
the key. Match only complete nonempty results on profile ID, Unicode
version, UTF-8 byte count and SHA-256. Never coalesce missing hashes.

**Check.** Run all 26 shared vectors and compare their canonical bytes.
`The red-kite 7.` and `The red — kite 7!` must match only after stripping.
`The red kite 7` hashes to
`3c6c1c715faf61fca5c29796d6ddf7cee7e824c02ddac5b7809c07be0a1139b0`.
Report short text and lost symbols, marks, controls or numeric punctuation.
A new rule gets a new profile ID. Rebuild a new index to adopt it.

## R2. Keep MIME structure

Use the same bounded parse and transfer-decoded bytes for the old and
new measurements. Preserve the index from `message.walk()` and record
the parent alternative group. Inspect the tree before flattening it.

- Decode quoted-printable and base64 once. For plain text and HTML,
  honor a declared character set
  strictly. With none, accept ASCII only. Flag unknown, damaged and lossy
  encodings. Reject undecoded transfer encodings. No replacement characters
  as a recovery strategy.
- Keep eligible plain, HTML and RTF leaves separate, including all parts
  of `multipart/alternative`. Preserve sibling order in mixed messages.
  For `multipart/related` follow its declared root, or the first child if
  unspecified. Do not count resources as body text. Flag ambiguous roots.
- Exclude anything under an attachment, a filename-bearing part or a nested
  `message/rfc822` from the parent body. Record exclusions. Flag encrypted
  bodies, signature parts and unsupported formats. Do not unwrap, execute,
  verify signatures or infer text from binary content.
- For HTML use a separate bounded `HTMLParser` projection. Decode entities,
  keep labels, join inline fragments and insert separators between blocks,
  breaks and table cells. Exclude head, script, style, comments and attributes.
  Never resolve URLs or fetch images. Keep the legacy `_Text` path unchanged.
- Preserve quotes, forwarded text in the body, signatures and disclaimers.
  Flag quotes and replies independently. Keep stored `>From ` lines.
  Apply the [flowed text and quote rules](./passages.md) before joining lines.

**Check.** Two equivalent alternatives give two traceable part results
and one message hit per search key. Divergent alternatives set a conflict
flag for the affected profile. A failed alternative makes group agreement
unknown. Keep successful part hits with that warning. No whole-message
claim follows from a part hit. Check nested mixed, related and alternative
trees, repeated attachments, HTML-only mail and an embedded forwarded EML.

## R3. An opt-in private index

Add `include_document_text=false` to `export_review_index`. When true,
evaluate the exact `compare_label` subset if supplied, otherwise the whole
mailbox. `include_mime` retains its existing independent scope. Leave
header-only calls, old schemas when disabled and existing `fingerprints`,
`attachments` and issue meanings unchanged. Never reuse `text_sha256`
as a cross-format key. Its inputs include the MIME type and link evidence.

In a new private snapshot add these tables only on request.

| Table | Key and evidence |
| --- | --- |
| `document_text_source` | Schema revision, selection, profile IDs, Unicode version, reader revision and module digest. |
| `document_text_messages` | One row per selected offset. Coverage, part count, alternative conflicts by profile, quote and reply flags, stable issue codes. |
| `document_text_parts` | Offset and part index. Parent group, MIME kind, charset, status, both digest/byte/run triples and loss flags. |

Use the existing `source.mbox_sha256` plus envelope offset for stable
occurrence provenance. Keep the mailbox `source_id` for change checks.
Index successful keys. Count distinct offsets per key within the snapshot.
Report selected, complete, incomplete and no-body counts plus aggregate
issues. Return no raw bodies, addresses, subjects, URLs, filenames,
normalized strings or per-message hashes in the job response or logs.

Respect the 64 MiB message parsing limit, 128 parts and 1 MiB combined
decoded non-attachment budget. Count all alternatives. On overflow produce
no partial key. Preserve the 2 GiB database cap and whole-job limits.
Never publish on source change, size failure or destination conflict.

**Check.** Compare old fields with the option off and on. Test a label,
no matching labels, all messages, broken headers, excessive parts and a
good message after a damaged one. No body or URL markers may appear in
SQLite, its journal, logs or results. Use a closed snapshot and verify its
schema with `file_metadata.query_sqlite` before using the new tables.

## R4. Standalone messages and attachments

Add the same false-by-default flag to `inspect_eml`. With explicit opt-in,
return private structured part results and coverage only alongside the
existing ID and attachment rows. Use the same R2 limits under the stricter
8 MiB EML cap. Keep existing default shapes, paths, part indices, no-replace
publication and source checks. Do not make mailbox indexing depend on
exporting EML. Advertise supported options and limits in `capabilities`.

**Check.** Verify `export_eml.sha256 == inspect_eml.source_id`. The
mailbox ID is a different value with a different job. Compare the exported
EML's results with the indexed offset. Check stale IDs, payload changes,
policy denials and old callers. Keep sensitive results private in the host.

For a selected attachment, use `export_attachment` with the verified EML
ID and index. Verify decoded size and SHA-256 against the attachment row
and saved file. Follow the [attachment handoff](../../docs/tool-reference.md#private-attachment-handoff).
A `.bin` suffix may hide a document. After independent type inspection
supply a supported reader hint only if it agrees with the contents.
Never trust the sender's filename or pass the mailbox to a document reader.

## R5. Prove the difference between a text match and a message match

Run offline fixture tests and one separate two-server trial. Compare
body alternatives with TXT, Markdown, HTML, RTF and DOCX. A changed link
destination must still change the existing link-aware fingerprint for
a selected label. Changing one attachment must change `files_sha256`
without changing the body profiles. Keep changed numbers, negation and
word order distinct. Test a neutral-suffix document attachment against
a loose file. Compare the verified byte evidence as well as both profiles.

**Check.** Record both revisions, Unicode versions, counts, gate results
and any missing coverage in the step. Use new private destinations and
temporary synthetic messages only. Preserve originals, earlier decisions
and independent occurrences. No digest grants authority to delete,
suppress, merge or contact anyone.

## R6. Direct and packaged Rich Text Format

Detect [text/rtf and application/rtf](https://www.iana.org/assignments/media-types/media-types.xhtml)
after transfer decoding. Check the RTF header. Send the original decoded
bytes to the pinned `pandoc_body.read_rtf` from the document plan. Only
this reader requires the reviewed Pandoc binary. Never decode RTF as
plain text, strip controls with a regular expression or run a field.
Keep [MIME richtext and enriched text](https://www.rfc-editor.org/info/rfc1896/)
distinct. A named file or attachment stays an attachment even when it is RTF.
Apply the same type checks to a neutral `.bin` export.

[Outlook TNEF](https://learn.microsoft.com/en-us/troubleshoot/outlook/message-body/how-tnef-affects-email-messages)
can package a formatted body and attachments alongside a plain fallback.
Recognize `application/ms-tnef` and verified TNEF bytes. A `winmail.dat`
filename alone is insufficient. Preserve the container and its existing
digest. In step 06 read only its message-level
[compressed RTF property](https://learn.microsoft.com/en-us/openspecs/exchange_server_protocols/ms-oxcmsg/fcb7ba29-c4d5-4298-bbf6-1182dc88c018).
Record the outer part index and property ID. Treat the recovered body
as another representation, never a second message. Preserve disagreement
with the plain fallback. Ignore nested objects and paths. Do not unbundle
attachments into the parent text.

**Check.** Cover both media types, quoted-printable and base64, Unicode
fallback, legacy code pages, a body plus an RTF attachment, conflicting
alternatives and damaged, encrypted or oversized data. Limit expanded
body bytes within R3. Unsupported encapsulation, malformed containers,
missing readers and unavailable decompression give explicit incomplete
coverage. No key for the failed representation. No partial output or
loss of valid siblings. Verify both mailbox and EML paths.

## R7. Trace reused passages across clients

Implement the [quote and passage contract](./passages.md). Whole-body
profiles keep their original input. Expose a private, opt-in bundle for
`text_match.match_passage_bundle`. Keep quote evidence distinct from
the message relationships in the review index. Never send body strings
to the matcher. Prove a five-client chain and its negative controls through
the orchestrator before advertising that route.
