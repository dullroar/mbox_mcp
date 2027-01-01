"""Read bounded pages of uncompressed, ctime-delimited mailboxes."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from datetime import timezone
from email.errors import HeaderParseError
from email.header import decode_header
from email.parser import BytesHeaderParser
from email.utils import getaddresses, parsedate_to_datetime
from typing import BinaryIO

CHUNK = 1024 * 1024
PAGE_BYTES = 256 * CHUNK
MESSAGE_BYTES = 512 * CHUNK
HEADER_BYTES = 256 * 1024
FIELD_BYTES = 8192
UNIQUE_KEYS = 16384
MAX_MESSAGES = 100000
MAX_TOP = 50
COLUMNS = ("source_id", "offset", "message_bytes", "date_utc", "from", "to", "cc",
           "bcc", "labels", "message_id", "subject", "issues")
ADDRESS_FIELDS = ("from", "to", "cc", "bcc", "reply-to", "delivered-to",
                  "x-original-to", "x-forwarded-to", "x-forwarded-for")
HEADER_FIELDS = frozenset((*ADDRESS_FIELDS, "date", "subject", "message-id",
                           "x-gmail-labels", "in-reply-to", "list-id"))

# Accept both traditional Unix envelopes and the numeric UTC offset in Takeout.
# Search only after LF. Do not split on ordinary prose that starts with "From ".
_ENVELOPE = re.compile(
    rb"\nFrom [^\s]{1,384} +(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) +"
    rb"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) +"
    rb"\d{1,2} +\d\d:\d\d(?::\d\d)? +(?:(?:[+-]\d{4}|[A-Z]{1,5}) +)?"
    rb"\d{4}(?: +(?:[+-]\d{4}|[A-Z]{1,5}))? *\r?(?=\n)"
)
ENVELOPE_BYTES = 512


class MailError(ValueError):
    """A public, fixed error code without private paths or mail text."""


def records(stream: BinaryIO, start: int, size: int, *, digest=None):
    """Yield envelope start, content start and end. Only a full traversal completes the digest."""
    if not size and not start:
        return
    if not 0 <= start < size:
        raise MailError("invalid_offset")
    if start:
        stream.seek(start - 1)
        if stream.read(1) != b"\n":
            raise MailError("invalid_offset")
    stream.seek(start)
    line = stream.readline(ENVELOPE_BYTES)
    if not line.endswith(b"\n") or not _ENVELOPE.match(b"\n" + line):
        raise MailError("invalid_offset" if start else "invalid_mbox")
    if digest is not None:
        digest.update(line)
    payload = start + len(line)
    pos = payload
    tail = b"\n"
    while pos < size:
        stream.seek(pos)
        chunk = stream.read(min(CHUNK, size - pos))
        if not chunk:
            raise MailError("source_changed")
        if digest is not None:
            digest.update(chunk)  # Exclude the overlap and the caller's per-message reads.
        block = tail + chunk
        base = pos - len(tail)
        for match in _ENVELOPE.finditer(block):
            boundary = base + match.start() + 1
            if boundary < payload or match.end() - match.start() > ENVELOPE_BYTES:
                continue
            if boundary - payload > MESSAGE_BYTES:
                raise MailError("message_too_large")
            yield start, payload, boundary
            start, payload = boundary, base + match.end() + 1
        pos += len(chunk)
        tail = block[-ENVELOPE_BYTES:]
        if pos - payload > MESSAGE_BYTES + ENVELOPE_BYTES:
            raise MailError("message_too_large")
    if size - payload > MESSAGE_BYTES:
        raise MailError("message_too_large")
    yield start, payload, size


def read_headers(stream, payload, end, issues):
    stream.seek(payload)
    data = bytearray()
    while len(data) < HEADER_BYTES and payload + len(data) < end:
        line = stream.readline(min(HEADER_BYTES, end - payload) - len(data))
        if not line:
            raise MailError("source_changed")
        if line in (b"\n", b"\r\n"):
            break
        data.extend(line)
    else:
        issues.add("large_header" if len(data) >= HEADER_BYTES else "missing_header_end")
        return {}
    message = BytesHeaderParser().parsebytes(bytes(data))
    if message.defects:
        issues.add("malformed_header")
    values = {}
    for key, value in message.raw_items():
        name = key.lower()
        if name in HEADER_FIELDS:
            values.setdefault(name, []).append(value)
    return values


def _decode(value):
    # The compat32 parser represents unencoded UTF-8 bytes as surrogate escapes.
    value = value.encode("ascii", "surrogateescape").decode("utf-8", "replace")
    return "".join(part.decode(charset or "utf-8", "replace") if isinstance(part, bytes) else part
                   for part, charset in decode_header(value))


def field(headers, name, issues):
    value = ", ".join(headers.get(name, ()))
    if len(value) > FIELD_BYTES:
        issues.add("large_field")
        return ""
    try:
        decoded = _decode(value)
    except (HeaderParseError, LookupError, ValueError, AssertionError):
        issues.add("encoding")
        return ""
    # Keep every CSV record on one line, even after decoding encoded words.
    return " ".join(decoded.replace("\x00", "").split())


def utc(text, issues):
    try:
        stamp = parsedate_to_datetime(text)
        if stamp.tzinfo is not None:
            return stamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError, OverflowError):
        pass
    issues.add("undated")
    return None


def labels_from(value, issues):
    try:
        items = next(csv.reader([value], skipinitialspace=True, strict=True))
        if any(len(item) > 256 for item in items):
            issues.add("large_label")
        return list(dict.fromkeys(item.strip() for item in items if item.strip() and len(item) <= 256))
    except csv.Error:
        issues.add("invalid_labels")
        return []


def address_pairs(fields, issues):
    try:
        pairs = getaddresses([field for field in fields if field])
    except (ValueError, IndexError, RecursionError):
        issues.add("invalid_address")
        return
    for name, address in pairs:
        if "@" in address and len(address) <= 320:
            yield name, address.casefold()
        elif address or any(fields):
            issues.add("invalid_address")


def _addresses(fields, issues):
    return {address for _, address in address_pairs(fields, issues)}


def safe_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + value
    return value


def scan(stream, start, size, source_id, max_messages, top_n=0, writer=None):
    """Aggregate one page. Only parse participant fields on explicit request."""
    totals = {key: Counter() for key in ("senders", "recipients", "labels")}
    warnings = Counter()
    first = last = None
    count = 0
    end = start
    for offset, payload, end in records(stream, start, size):
        issues = set()
        headers = read_headers(stream, payload, end, issues)
        date = utc(field(headers, "date", issues), issues)
        if date:
            first = min(first or date, date)
            last = max(last or date, date)
        if top_n or writer:
            participants = [field(headers, key, issues) for key in ("from", "to", "cc", "bcc")]
            labels = labels_from(field(headers, "x-gmail-labels", issues), issues)
            if top_n:
                totals["senders"].update(_addresses(participants[:1], issues))
                totals["recipients"].update(_addresses(participants[1:], issues))
                totals["labels"].update(labels)
            if writer:
                message_id = field(headers, "message-id", issues)
                subject = field(headers, "subject", issues)
                row = [source_id, offset, end - payload, date, *participants,
                       json.dumps(labels, ensure_ascii=False), message_id, subject,
                       ",".join(sorted(issues))]
                writer.writerow(map(safe_cell, row))
        count += 1
        warnings.update(issues)
        if count >= max_messages or end - start >= PAGE_BYTES or (
                top_n and sum(map(len, totals.values())) >= UNIQUE_KEYS):
            break
    result = dict(source_id=source_id, size_bytes=size, scanned_bytes=end - start,
                  messages=count, first_utc=first, last_utc=last, issues=dict(warnings),
                  next_cursor=f"{source_id}:{end}" if end < size else None)
    if top_n:
        result["top"] = {
            key: [{"value": value, "messages": counts[value]}
                  for value in sorted(counts, key=lambda item: (-counts[item], item))[:top_n]]
            for key, counts in totals.items()
        }
    return result
