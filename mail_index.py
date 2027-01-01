"""Build a private, closed SQLite snapshot. Never store body text or payloads."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date
from email.errors import MessageError
from email.message import Message
from email.parser import BytesParser
from email.policy import compat32
from html.parser import HTMLParser
from pathlib import Path

import mail_scan as mail

INDEX_BYTES = 64 << 30
INDEX_MESSAGES = 1_000_000
IDENTITY_BYTES = 1 << 20
MIME_BYTES = 64 << 20
MIME_PARTS = 128
DATABASE_BYTES = 2 << 30
COMPARE_BYTES = 1 << 20


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def identities(data):
    """Use data only. No code, expressions, wildcards or secondary file paths."""
    try:
        rules = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique)
        if not isinstance(rules, dict) or rules.keys() - {"addresses", "catch_all_domains"}:
            raise ValueError
        entries = rules.get("addresses", {})
        domains = rules.get("catch_all_domains", [])
        if not isinstance(entries, dict) or not isinstance(domains, list):
            raise ValueError
        if any(not isinstance(d, str) or not re.fullmatch(r"[a-zA-Z0-9.-]{1,253}", d) for d in domains):
            raise ValueError
        exact = {}
        for key, info in entries.items():
            address = key.casefold()
            if (not re.fullmatch(r"[^\s@]+@[^\s@]+", address) or len(address) > 320
                    or address in exact or not isinstance(info, dict) or info.keys() - {"role", "name"}
                    or info.get("role") not in ("owner", "alias", "list", "person")):
                raise ValueError
            name = info.get("name", "")
            if not isinstance(name, str) or len(name) > 256:
                raise ValueError
            (address + name).encode("utf-8")
            exact[address] = (info["role"], name)
        return exact, {d.casefold() for d in domains}
    except (ValueError, RecursionError):
        raise mail.MailError("invalid_identities") from None


def is_attachment(part):
    return part.get_content_disposition() == "attachment" or bool(part.get_filename())


def _digest(values):
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode("ascii")).hexdigest()


class _Text(HTMLParser):
    """A review hint, not a renderer. Never load a link or omit a quote."""

    def __init__(self):
        super().__init__()
        self.data = []
        self.links = []
        self.quote = False

    def handle_data(self, data):
        self.data.append(data)

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key in ("href", "src", "alt", "title", "action", "srcset", "poster", "data"):
                self.links.append((tag, key, value))
            if key == "class" and "gmail_quote" in (value or ""):
                self.quote = True
        if tag == "blockquote":
            self.quote = True


def _fingerprint(message, bodies, attachments):
    """Keep exact part evidence separate from the lossy text comparison."""
    exact = []
    normalized = []
    quote = False
    for kind, charset, data in bodies:
        exact.append((kind, charset, hashlib.sha256(data).hexdigest()))
        if kind not in ("text/plain", "text/html"):
            normalized.append(exact[-1])
            continue
        text = data.decode(charset)
        links = []
        if kind == "text/html":
            parser = _Text()
            parser.feed(text)
            parser.close()
            quote |= parser.quote
            text = " ".join(parser.data)
            links = parser.links
        quote |= bool(re.search(r"(?im)^[ \t]*>|-{2,}\s*(?:forwarded message|original message)|\bwrote:", text))
        normalized.append((kind, " ".join(text.split()), links))
    # Sort only the attachment list. Keep repeated files and all body alternatives.
    files = sorted(part[1:] for part in attachments)
    refs = message.get_all("References", [])
    parents = message.get_all("In-Reply-To", [])
    direct = len(parents) == 1 and (not refs or (
        len(refs) == 1 and str(refs[0]).strip() == str(parents[0]).strip()))
    return (_digest(exact), _digest(normalized), _digest(files), int(quote), int(bool(refs)), int(direct))


def _metrics(stream, start, size, issues, *, compare):
    """Measure one bounded message. Unknown measurements stay null."""
    unknown = (None, None, None, None, None), [], None
    if size > MIME_BYTES:
        issues.add("mime_too_large")
        return unknown
    stream.seek(start)
    raw = stream.read(size)
    if len(raw) != size:
        raise mail.MailError("source_changed")
    count = 0

    def factory(**kwargs):
        nonlocal count
        count += 1
        if count > MIME_PARTS:
            raise mail.MailError("part_limit")
        return Message(**kwargs)

    try:
        # Passing _class directly makes the parser construct an extra probe object.
        message = BytesParser(policy=compat32.clone(message_factory=factory)).parsebytes(raw)
        text_bytes = words = html_bytes = attachment_bytes = 0
        attachments = []
        bodies = []
        body_bytes = 0
        for index, part in enumerate(message.walk()):
            attached = is_attachment(part)
            if part.defects or (part.is_multipart() and attached):
                raise mail.MailError("invalid_mime")
            if part.is_multipart():
                continue
            kind = part.get_content_type()
            if not compare and not attached and kind not in ("text/plain", "text/html"):
                continue
            data = part.get_payload(decode=True)
            if data is None or part.defects:
                raise mail.MailError("invalid_mime")
            if not attached and compare:
                body_bytes += len(data)
                if body_bytes <= COMPARE_BYTES:
                    bodies.append((kind, part.get_content_charset() or "utf-8", data))
            if attached:
                name = str(part.get_filename() or "")
                (name + kind).encode("utf-8")
                if len(name) > mail.FIELD_BYTES or len(kind) > 256:
                    raise mail.MailError("large_mime_field")
                attachments.append((index, name, kind, len(data), hashlib.sha256(data).hexdigest()))
                attachment_bytes += len(data)
            elif kind == "text/html":
                html_bytes += len(data)
            elif kind == "text/plain":
                text = data.decode(part.get_content_charset() or "utf-8", "replace")
                text_bytes += len(text.encode("utf-8"))
                words += len(text.split())
        comparison = None
        if compare:
            if body_bytes > COMPARE_BYTES:
                issues.add("comparison_limit")
            else:
                try:
                    comparison = _fingerprint(message, bodies, attachments)
                except (LookupError, TypeError, ValueError, RecursionError, OverflowError, AssertionError):
                    issues.add("invalid_comparison")
        return (text_bytes, words, html_bytes, len(attachments), attachment_bytes), attachments, comparison
    except mail.MailError as exc:
        issues.add(str(exc))
    except (MessageError, LookupError, TypeError, ValueError, RecursionError, OverflowError, AssertionError):
        issues.add("invalid_mime")
    return unknown


_SCHEMA = """
CREATE TABLE source(source_id TEXT, mbox_sha256 TEXT, size_bytes INTEGER, messages INTEGER,
                    include_mime INTEGER, as_of TEXT, identities_sha256 TEXT, compare_label TEXT);
CREATE TABLE messages(
    offset INTEGER PRIMARY KEY, message_bytes INTEGER, date_utc TEXT,
    message_id TEXT, sender TEXT, from_name TEXT, subject TEXT,
    in_reply_to TEXT, is_reply INTEGER, list_id TEXT,
    text_bytes INTEGER, text_words INTEGER, html_bytes INTEGER,
    attachment_count INTEGER, attachment_bytes INTEGER, issues TEXT);
CREATE TABLE participants(offset INTEGER, field TEXT, address TEXT, appearances INTEGER);
CREATE TABLE labels(offset INTEGER, label TEXT);
CREATE TABLE attachments(offset INTEGER, part_index INTEGER, filename TEXT, content_type TEXT,
                         decoded_bytes INTEGER, sha256 TEXT);
CREATE TABLE fingerprints(offset INTEGER PRIMARY KEY, body_sha256 TEXT, text_sha256 TEXT,
                          files_sha256 TEXT, has_quote INTEGER, has_references INTEGER,
                          direct_parent INTEGER);
CREATE TABLE activity(
    address TEXT PRIMARY KEY, role TEXT, name TEXT, appearances INTEGER, messages INTEGER,
    from_messages INTEGER, to_messages INTEGER, sender_hits INTEGER, recipient_hits INTEGER,
    first_utc TEXT, last_utc TEXT, months_since INTEGER, status TEXT);
"""


def _summarize(db, rules, as_of):
    exact, domains = rules
    db.execute("CREATE INDEX by_address ON participants(address, offset)")
    db.execute("CREATE INDEX by_message ON participants(offset)")
    db.execute("CREATE INDEX by_label ON labels(label, offset)")
    db.execute("CREATE INDEX by_digest ON attachments(sha256, offset)")
    db.execute("CREATE INDEX by_id ON messages(message_id)")

    def add(address, hits=0, messages=0, sent=0, received=0, sender_hits=0, first=None, last=None):
        fallback = "catch_all" if address.rpartition("@")[2] in domains else "unknown"
        role, name = exact.get(address, (fallback, ""))
        months = None
        status = "undated" if hits else "unseen"
        if last:
            months = (as_of.year - int(last[:4])) * 12 + as_of.month - int(last[5:7])
            status = "future" if last[:10] > as_of.isoformat() else (
                "active" if months <= 12 else "stale" if months <= 36 else "inactive")
        db.execute("INSERT INTO activity VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (address, role, name, hits, messages, sent, received, sender_hits,
                    hits - sender_hits, first, last, months, status))

    for row in db.execute("""
        SELECT address, sum(appearances), count(DISTINCT offset), sum(field='from'), sum(field='to'),
               sum(CASE WHEN field IN ('from','reply-to') THEN appearances ELSE 0 END),
               min(date_utc), max(date_utc)
        FROM participants JOIN messages USING(offset) GROUP BY address ORDER BY address
    """):
        add(*row)
    for address in sorted(exact):
        if not db.execute("SELECT 1 FROM activity WHERE address=?", (address,)).fetchone():
            add(address)
    db.execute("""
        CREATE TABLE one_offs AS
        SELECT p.offset, p.field, p.address FROM participants p JOIN activity a USING(address)
        WHERE role NOT IN ('owner','alias','catch_all')
        AND ((field='from' AND from_messages=1) OR (field='to' AND to_messages=1))
    """)


def build(stream, size, source_id, destination, identity_data, include_mime, as_of, compare_label=None):
    """Use one read of the source. The caller owns staging and publication."""
    if size > INDEX_BYTES:
        raise mail.MailError("index_limit")
    rules = identities(identity_data) if identity_data is not None else ({}, set())
    digest = hashlib.sha256(identity_data).hexdigest() if identity_data is not None else None
    try:
        reference = date.fromisoformat(as_of) if as_of else None
    except ValueError:
        raise mail.MailError("invalid_date") from None
    with closing(sqlite3.connect(Path(destination).as_uri() + "?mode=rw", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA page_size=4096")
        db.execute(f"PRAGMA max_page_count={DATABASE_BYTES // 4096}")
        db.executescript(_SCHEMA)
        first = last = None
        warnings = Counter()
        total = 0
        checksum = hashlib.sha256()
        for offset, start, end in mail.records(stream, 0, size, digest=checksum):
            if total >= INDEX_MESSAGES:
                raise mail.MailError("index_limit")
            issues = set()
            headers = mail.read_headers(stream, start, end, issues)
            fields = {key: mail.field(headers, key, issues) for key in headers}
            stamp = mail.utc(fields.get("date", ""), issues)
            if stamp:
                first = min(first or stamp, stamp)
                last = max(last or stamp, stamp)
            sender = name = ""
            for key in mail.ADDRESS_FIELDS:
                if not fields.get(key):
                    continue
                pairs = list(mail.address_pairs([fields[key]], issues))
                if key == "from" and pairs:
                    name, sender = pairs[0]
                counts = Counter(addr for _, addr in pairs)
                db.executemany("INSERT INTO participants VALUES (?,?,?,?)",
                               ((offset, key, a, n) for a, n in counts.items()))
            labels = mail.labels_from(fields.get("x-gmail-labels", ""), issues)
            db.executemany("INSERT INTO labels VALUES (?,?)", ((offset, label) for label in labels))
            subject = fields.get("subject", "")
            reply = fields.get("in-reply-to", "")
            is_reply = bool(reply or re.match(r"re\s*:", subject, re.I))
            metrics = (None,) * 5
            compare = compare_label is not None and compare_label in labels
            if (include_mime or compare) and not issues.intersection({"large_header", "missing_header_end"}):
                metrics, parts, comparison = _metrics(stream, start, end - start, issues, compare=compare)
                if comparison is not None:
                    db.execute("INSERT INTO fingerprints VALUES (?,?,?,?,?,?,?)", (offset, *comparison))
                db.executemany("INSERT INTO attachments VALUES (?,?,?,?,?,?)",
                               ((offset, *part) for part in parts))
            db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (offset, end - start, stamp, fields.get("message-id", ""), sender, name, subject,
                        reply, is_reply, fields.get("list-id", ""), *metrics, ",".join(sorted(issues))))
            warnings.update(issues)
            total += 1
        if reference is None and last:
            reference = date.fromisoformat(last[:10])
        _summarize(db, rules, reference)
        db.execute("INSERT INTO source VALUES (?,?,?,?,?,?,?,?)",
                   (source_id, checksum.hexdigest(), size, total, include_mime,
                    reference.isoformat() if reference else None, digest, compare_label))
        db.commit()
        return dict(source_id=source_id, mbox_sha256=checksum.hexdigest(), size_bytes=size, messages=total,
                    first_utc=first, last_utc=last, issues=dict(warnings), include_mime=include_mime,
                    fingerprints=db.execute("SELECT count(*) FROM fingerprints").fetchone()[0],
                    addresses=db.execute("SELECT count(*) FROM activity WHERE messages>0").fetchone()[0],
                    one_off_messages=db.execute("SELECT count(DISTINCT offset) FROM one_offs").fetchone()[0])
