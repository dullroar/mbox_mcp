# mbox_mcp

Inspect a local Google Takeout mailbox without loading the whole archive into
memory. Count messages, review dates and scan issues, export a private CSV of
headers, build a private SQLite index, or copy one message to an EML file.
Inspect local EML files and
export selected attachments to new files. The server uses MCP over stdio.
It has no Gmail login and cannot send, delete or modify messages.

## Register the server

Use Python 3.11 or later. In the checkout, run these commands.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Create separate local folders for mail and derivatives. Add this entry to the
MCP host alongside the other archive tools. Replace the example paths with
absolute paths on the machine that runs the server. On Windows, use
`.venv/Scripts/python.exe` and Windows paths. Restart the client and check
`tools/list` for the eight tools below.

```json
{
  "mcpServers": {
    "mbox": {
      "command": "/opt/mbox_mcp/.venv/bin/python",
      "args": ["/opt/mbox_mcp/server.py"],
      "env": {
        "MBOX_MCP_INPUT_ROOTS": "/data/takeout",
        "MBOX_MCP_OUTPUT_ROOTS": "/data/private/mail-review"
      }
    }
  }
}
```

Use `mbox.list_roots` to check grants and `mbox.capabilities` to check limits.
For a whole mailbox index, check that the client lists
`mbox.export_review_index` and the server reports `review_index` limits.
If either is missing, check the registered interpreter and server paths,
restart the server and refresh discovery.

For multiple directories use the native path separator, a colon on Unix or a
semicolon on Windows. For a container, build with `docker build -t mbox-mcp .`
and run with `docker run --rm -i --network none -v /data/takeout:/input:ro -v /data/private/mail-review:/output mbox-mcp`.
The container user needs read access to the input and write access to the output.

## From a Takeout ZIP to a selected message

1. Review the ZIP extraction plan with `archive`. Verify the selected mailbox
   against the extraction ledger. Keep the ZIP, the ledger and the extracted
   mailbox. Supply the verified local path to `mbox`.
2. Call `mbox.inspect_mbox` with the arguments below. The default response
   excludes subjects and addresses. Set `top_n` only if the user wants to
   share frequent addresses and labels with the client.
3. To continue, pass the returned `next_cursor` as `cursor`. Stop at null.
   Counts and rankings describe one page. Do not add page rankings to infer
   a global ranking. If the source changes, restart the review.
4. For a private inventory, start `mbox.export_metadata_csv` at the beginning
   and follow its cursors. Give each page a new local `output_path`. The CSV
   includes sensitive headers such as Bcc. Keep it outside Git and shared logs.
5. Select an offset and source ID from the CSV. Call `mbox.export_eml` with
   those values, the original path and a new local EML destination. Check the
   byte count and SHA-256 of the saved file. Treat message text and attachments
   as untrusted. Keep the mailbox as the preservation copy.
6. For an EML of up to 8 MiB, check that the export folder has an input
   grant. Call `mbox.inspect_eml`. Its `source_id` must match the `sha256`
   from `mbox.export_eml`. Follow the [attachment handoff](docs/tool-reference.md#private-attachment-handoff)
   to export and check the selected part.

```json
{"path":"Mail.mbox","input_root":"/data/takeout","max_messages":1000}
```

See the [tool reference](docs/tool-reference.md) for envelope support, page
limits and failure cases. Use the pair of server and tool names when routing.
Use `mbox.export_metadata_csv` for mail. The separate
`file_metadata.export_metadata_csv` tool works with file metadata.

## Review a complete mailbox

Call `mbox.export_review_index` once for a local `.sqlite` file. It counts addresses
across the whole mailbox, including addresses that occur on different pages.
It records labels, list and reply headers, one-time correspondents and exact
message sizes. You can supply private JSON identity rules for owners, aliases,
people and mailing lists. Keep them outside the checkout.

Set `include_mime` to true to measure text and hash decoded attachments.
To compare messages with one exact label, set `compare_label` to that label.
For example, use `Sent` to compare outgoing messages. This measures the
selected messages even when `include_mime` is false. The index stores separate
hashes for bodies, normalized text with links and sets of attached files.
This reads full messages and can take several minutes. The index contains
private headers and attachment names. It contains no body text or attachment
data. On the closed file, call `file_metadata.inspect_file` and then
`file_metadata.query_sqlite` without `sql` to check the schema. See the
[limits, rules and sample queries](docs/tool-reference.md#review-a-whole-mailbox).

## The local archive suite

Register these servers as separate stdio entries in one host. Use local
OneDrive files, Google Docs exports and Google Photos or Gmail Takeout
archives. Cloud downloads and account sync happen separately. Give the
next server read access only to the verified files it needs. Keep the
originals, extraction workspace and review copies separate.

| Server | Role |
| --- | --- |
| [archive_mcp](https://github.com/dullroar/archive_mcp) | Inspect ZIP files, verify extraction and coordinate the handoff. |
| mbox_mcp | Page through mail and select messages for local review. |
| [metadata_mcp](https://github.com/dullroar/metadata_mcp) | Inspect source files and compare metadata on derivatives. |
| [pandoc_mcp](https://github.com/dullroar/pandoc_mcp) | Convert an exported Google Doc to a local reading copy. |
| [vips_mcp](https://github.com/dullroar/vips_mcp) | Make image previews and verify dimensions and orientation. |
| [ffmpeg_mcp](https://github.com/dullroar/ffmpeg_mcp) | Probe audio and video and produce review copies. |
| [gpx_mcp](https://github.com/dullroar/gpx_mcp) | Validate tracks and summarize travel times and distances. |

The [archive host](https://github.com/dullroar/archive_mcp/blob/main/HANDOFF.md#takeout-mail)
uses the key `mbox`. It checks grants before a handoff. It can retry a read.
It does not automatically retry mail exports.

## Development

Run `.venv/bin/python -m unittest -v test_mail` for
the mailbox tests, including real stdio. Use synthetic fixtures only.
See [AGENTS.md](AGENTS.md) for the full gate and [docs](docs/README.md)
for project guides. Distributed under the [MIT license](LICENSE).
