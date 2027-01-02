"""Local stdio tools for bounded inspection and selective export of Takeout mail."""

from __future__ import annotations

import csv
import hashlib
import os
import stat
import tempfile
from contextlib import contextmanager
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field, StrictBool, ValidationError

import mail_index
import mail_scan as mail
import mcp_fs_policy as fs
import suite_advertise
from suite_descriptors import DESCRIPTORS

FilePath = Annotated[str, Field(min_length=1, max_length=4096)]
Source = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Cursor = Annotated[str, Field(pattern=r"^[0-9a-f]{64}:[0-9]{1,20}$")]
Page = Annotated[int, Field(strict=True, ge=1, le=mail.MAX_MESSAGES)]
Top = Annotated[int, Field(strict=True, ge=0, le=mail.MAX_TOP)]
Offset = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]


class MailServer(MCPServer):
    """Reject unrecognized options and keep argument values out of errors."""

    async def call_tool(self, name, arguments, context=None):
        tool = self._tool_manager.get_tool(name)
        args = arguments or {}
        # Only the empty call is legacy. Check raw values before SDK coercion.
        if name == "capabilities" and arguments != {} and not suite_advertise.valid_request(arguments):
            raise ToolError("invalid_argument")
        if tool is None or set(args) - set(tool.parameters.get("properties", {})):
            raise ToolError("invalid_argument")
        for key, spec in fs.properties().items():
            if key in args and spec["type"] == "boolean" and type(args[key]) is not bool:
                raise ToolError("invalid_argument")
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as exc:
            cause = exc.__cause__
            if isinstance(cause, (fs.Denied, mail.MailError)):
                raise ToolError(str(cause)) from None
            if isinstance(cause, ValidationError):
                raise ToolError("invalid_argument") from None
            raise ToolError("operation_failed") from None


mcp = MailServer("mbox_mcp", version=version("mcp"))


def _roots(output=False):
    key = "MBOX_MCP_OUTPUT_ROOTS" if output else "MBOX_MCP_INPUT_ROOTS"
    if key not in os.environ:
        return None
    roots = [Path(item) for item in os.environ[key].split(os.pathsep) if item.strip()]
    if not roots or not all(root.is_absolute() for root in roots):
        raise fs.Denied()
    return roots


@mcp.tool()
def list_roots() -> dict[str, Any]:
    """List permitted input and output folders and verified removable storage."""
    return fs.list_roots(inputs=_roots(), outputs=_roots(True))


@mcp.tool(name="capabilities")
async def _capabilities(
    ctx: Context,
    contract_version: Literal[1] = None,
    tool: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")] = None,
    limit: Annotated[int, Field(ge=1, le=100)] = 20,
    cursor: Annotated[str, Field(min_length=1, max_length=4096)] = None,
) -> dict[str, Any]:
    """Report mailbox limits and CSV columns. Set contract_version to 1 for tool discovery."""
    if contract_version is None:
        return capabilities()
    query: dict[str, Any] = dict(contract_version=contract_version, limit=limit)
    if tool is not None:
        query["tool"] = tool
    if cursor is not None:
        query["cursor"] = cursor
    schemas = {item.name: (item.input_schema, item.output_schema)
               for item in await ctx.mcp_server.list_tools()}
    protocol = ctx.protocol_version or suite_advertise.REVIEWED_PROTOCOL
    return suite_advertise.page("mbox", DESCRIPTORS, schemas, protocol, query)


def capabilities() -> dict[str, Any]:
    """Report the mailbox format, limits and CSV columns. Reads no mail."""
    return dict(inputs=1, format="mbox", max_messages=mail.MAX_MESSAGES,
                page_bytes=mail.PAGE_BYTES, max_message_bytes=mail.MESSAGE_BYTES,
                max_header_bytes=mail.HEADER_BYTES, max_field_bytes=mail.FIELD_BYTES,
                max_top_n=mail.MAX_TOP, page_unique_keys=mail.UNIQUE_KEYS,
                csv_columns=list(mail.COLUMNS), overwrite=False, eml_bytes=_MESSAGE_LIMIT,
                review_index=dict(max_bytes=mail_index.INDEX_BYTES, max_messages=mail_index.INDEX_MESSAGES,
                                  database_bytes=mail_index.DATABASE_BYTES, identity_bytes=mail_index.IDENTITY_BYTES,
                                  mime_bytes=mail_index.MIME_BYTES, mime_parts=mail_index.MIME_PARTS,
                                  comparison_body_bytes=mail_index.COMPARE_BYTES,
                                  address_fields=list(mail.ADDRESS_FIELDS)),
                attachment_suffixes=sorted(set(_TYPES.values()) | {".bin"}),
                handoff=["export_eml", "inspect_eml", "export_attachment", "metadata.inspect_file"])


def _path(raw, suffix=".mbox", *, output=False):
    base, relative = fs.locate(raw, output=output, roots=_roots(output))
    path = base / relative
    if path.suffix.casefold() != suffix:
        raise mail.MailError("invalid_extension")
    if path.resolve() != path:
        raise fs.Denied("link")
    if output:
        if not path.parent.is_dir():
            raise mail.MailError("missing_folder")
        if path.exists() or (suffix == ".sqlite" and any(
                os.path.lexists(str(path) + sidecar) for sidecar in ("-wal", "-shm", "-journal"))):
            raise mail.MailError("conflict")
    elif not path.is_file():
        raise mail.MailError("missing_input")
    return path


def _identity(path, info):
    signature = (str(path), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return hashlib.sha256(os.fsencode(repr(signature))).hexdigest()


@contextmanager
def _source(raw, suffix=".mbox"):
    path = _path(raw, suffix)
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise fs.Denied("link")
        source_id = _identity(path, info)
        yield stream, info.st_size, source_id
        if (_identity(path, os.fstat(stream.fileno())) != source_id
                or _identity(_path(raw, suffix), path.stat()) != source_id):
            raise mail.MailError("source_changed")


@contextmanager
def _stage(raw, suffix):
    target = _path(raw, suffix, output=True)
    mode = dict(mode="w", encoding="utf-8", newline="") if suffix == ".csv" else dict(mode="wb")
    temp = tempfile.NamedTemporaryFile(dir=target.parent, prefix=".mbox-", delete=False, **mode)
    try:
        with temp:
            yield temp
        if _path(raw, suffix, output=True) != target:
            raise fs.Denied()
        try:
            fs.publish(temp.name, target)
        except FileExistsError:
            raise mail.MailError("conflict") from None
    finally:
        Path(temp.name).unlink(missing_ok=True)


def _page(path, cursor, max_messages, top_n=0, writer=None):
    with _source(path) as (stream, size, source_id):
        start = 0
        if cursor is not None:
            previous, _, offset = cursor.partition(":")
            if previous != source_id:
                raise mail.MailError("source_changed")
            start = int(offset)
        return mail.scan(stream, start, size, source_id, max_messages, top_n, writer)


@mcp.tool()
@fs.scoped
def inspect_mbox(path: FilePath, cursor: Cursor | None = None, max_messages: Page = 10000,
                 top_n: Top = 0) -> dict[str, Any]:
    """Count one page and report its UTC Date range and issues. Pass next_cursor
    until null. Only set top_n above zero to reveal frequent From addresses,
    recipients (To, Cc, Bcc) and Gmail labels in the response. No bodies."""
    return _page(path, cursor, max_messages, top_n)


@mcp.tool()
@fs.scoped
def export_metadata_csv(path: FilePath, output_path: FilePath, cursor: Cursor | None = None,
                        max_messages: Page = 10000) -> dict[str, Any]:
    """Write one page of private headers including Subject, Bcc, labels and byte
    offsets to a new local .csv. Use a new destination with each next_cursor.
    Returns counts and dates only, with no message text."""
    with _stage(output_path, ".csv") as dest:
        writer = csv.writer(dest)
        writer.writerow(mail.COLUMNS)
        result = _page(path, cursor, max_messages, writer=writer)
    return dict(result, rows=result["messages"], output_path=output_path)


@mcp.tool()
@fs.scoped
def export_review_index(path: FilePath, output_path: FilePath,
                        identities_path: FilePath | None = None, include_mime: StrictBool = False,
                        as_of: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")] | None = None,
                        compare_label: Annotated[str, Field(min_length=1, max_length=256)] | None = None
                        ) -> dict[str, Any]:
    """Build one private .sqlite snapshot of the whole mailbox for metadata.query_sqlite.
    Includes Subject, Bcc, labels, reply and list fields, address activity and one-offs.
    Optionally supply local identity rules (.json) and an ISO reference date. Set
    include_mime to measure all bodies and hash attachments. Set compare_label to
    measure and fingerprint mail with that exact label even if include_mime is false.
    Fingerprints are review hints. Large jobs can take minutes.
    Returns counts, dates and job details. No mail text, overwrites or Gmail actions."""
    rules = None
    if identities_path is not None:
        with _source(identities_path, ".json") as (config, length, _):
            if length > mail_index.IDENTITY_BYTES:
                raise mail.MailError("identity_limit")
            rules = config.read(length)
            if len(rules) != length:
                raise mail.MailError("source_changed")
    with _stage(output_path, ".sqlite") as dest, _source(path) as (stream, size, source_id):
        result = mail_index.build(stream, size, source_id, dest.name, rules, include_mime, as_of, compare_label)
    return dict(result, output_path=output_path)


@mcp.tool()
@fs.scoped
def export_eml(path: FilePath, output_path: FilePath, offset: Offset, source_id: Source) -> dict[str, Any]:
    """Copy one full private message, including body and attachments, to a new
    local .eml. Supply offset and source_id from the CSV. Preserves stored
    bytes after the envelope. Never returns message content."""
    with _stage(output_path, ".eml") as dest, _source(path) as (stream, size, current):
        if current != source_id:
            raise mail.MailError("source_changed")
        record = next(mail.records(stream, offset, size), None)
        if record is None:
            raise mail.MailError("invalid_offset")
        _, payload, end = record
        stream.seek(payload)
        remaining = end - payload
        digest = hashlib.sha256()
        while remaining:
            chunk = stream.read(min(mail.CHUNK, remaining))
            if not chunk:
                raise mail.MailError("source_changed")
            dest.write(chunk)
            digest.update(chunk)
            remaining -= len(chunk)
    return dict(source_id=current, offset=offset, output_path=output_path,
                bytes=end - payload, sha256=digest.hexdigest())


_MESSAGE_LIMIT = 8 << 20
_TYPES = {
    "application/pdf": ".pdf", "application/zip": ".zip", "image/jpeg": ".jpg",
    "image/png": ".png", "image/gif": ".gif", "image/heic": ".heic",
    "video/mp4": ".mp4", "audio/mpeg": ".mp3", "application/gpx+xml": ".gpx",
}


def _parts(path):
    from email.parser import BytesParser

    source = _path(path, ".eml")
    with source.open("rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise fs.Denied("link")
        raw = stream.read(_MESSAGE_LIMIT + 1)
    if len(raw) > _MESSAGE_LIMIT:
        raise mail.MailError("message_too_large")
    if _identity(source, info) != _identity(_path(path, ".eml"), source.stat()):
        raise mail.MailError("source_changed")
    try:
        message = BytesParser().parsebytes(raw)
        parts = []
        for index, part in enumerate(message.walk()):
            if index >= 128:
                raise mail.MailError("part_limit")
            if part.is_multipart() or not mail_index.is_attachment(part):
                continue
            data = part.get_payload(decode=True)
            if data is None or part.defects:
                raise mail.MailError("invalid_attachment")
            suffix = _TYPES.get(part.get_content_type(), ".bin")
            parts.append((dict(index=index, suffix=suffix, bytes=len(data),
                               sha256=hashlib.sha256(data).hexdigest()), data))
        if message.defects:
            raise mail.MailError("invalid_message")
        return hashlib.sha256(raw).hexdigest(), parts
    except (RecursionError, UnicodeError, TypeError) as exc:
        raise mail.MailError("invalid_message") from exc


@mcp.tool()
@fs.scoped
def inspect_eml(path: FilePath) -> dict[str, Any]:
    """Inspect an exported or standalone EML up to 8 MiB. Return attachment indices,
    suggested suffixes and hashes only. Pass source_id and index to export_attachment."""
    source_id, parts = _parts(path)
    return dict(source_id=source_id, attachments=[row for row, data in parts])


@mcp.tool()
@fs.scoped
def export_attachment(path: FilePath, output_path: FilePath, source_id: Source,
                      index: Annotated[int, Field(strict=True, ge=0, le=127)]) -> dict[str, Any]:
    """Write one decoded EML attachment to a new caller-named file with the reported suffix.
    Never trust MIME names or open the result automatically. Check with metadata.inspect_file."""
    current, parts = _parts(path)
    if current != source_id:
        raise mail.MailError("source_changed")
    for row, data in parts:
        if row["index"] == index:
            with _stage(output_path, row["suffix"]) as dest:
                dest.write(data)
            return dict(row, output_path=output_path)
    raise mail.MailError("invalid_index")


if __name__ == "__main__":
    mcp.run()
