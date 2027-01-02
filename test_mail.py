"""Synthetic mail only. Each test owns its sources and export folder."""

import asyncio
import csv
import hashlib
import io
import json
import logging
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager, closing
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import mail_index
import mail_scan as mail
import mcp_fs_policy as fs
import server

TAKEOUT = b"From 123@example.invalid Tue Jan  2 04:15:16 +0000 2024\r\n"
UNIX = b"From MAILER-DAEMON Mon Jan  1 00:00:00 2024\n"
FIRST = (
    b"Date: Tue, 2 Jan 2024 04:15:16 +0200\r\n"
    b"From: Author <Author@example.invalid>\r\n"
    b"To: test@example.invalid\r\n"
    b'X-Gmail-Labels: Inbox,"Red, Blue",\r\n Important\r\n'
    b"Message-ID: <first@example.invalid>\r\n"
    b"Subject: =?utf-8?Q?=3D2=2B2_Caf=C3=A9?=\r\n\r\n"
    b"SECRET BODY\r\nFrom a sentence in the body\r\n>From escaped\r\n\r\n"
)
SECOND = (
    b"Date: Mon, 1 Jan 2024 00:00:00 -0700\n"
    b"From: author@example.invalid\nTo: TEST@example.invalid\n"
    b"Cc: test@example.invalid\nBcc: hidden@example.invalid\n"
    b"X-Gmail-Labels: Inbox,Inbox\nSubject: \t +SUM(1,2)\n\nsecond body"
)
MAILBOX = TAKEOUT + FIRST + UNIX + SECOND
OFFSET = len(TAKEOUT + FIRST)


# Keep client and server diagnostics out of the middle of unittest result lines.
# Replay them when the module finishes, even after a failure.
_diagnostics = sys.stderr


def setUpModule():
    global _diagnostics
    _diagnostics = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace", buffering=1)

    def replay():
        global _diagnostics
        with _diagnostics as log:
            _diagnostics = sys.stderr
            log.seek(0)
            for line in log:
                sys.stderr.write(line)

    unittest.addModuleCleanup(replay)
    for handler in logging.getLogger().handlers:
        if isinstance(handler, logging.StreamHandler) and handler.stream is sys.stderr:
            previous = handler.setStream(_diagnostics)
            unittest.addModuleCleanup(handler.setStream, previous)


class MailTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.inp = self.base / "input"
        self.out = self.base / "output"
        self.inp.mkdir()
        self.out.mkdir()
        self.path = self.inp / "sample.mbox"
        self.path.write_bytes(MAILBOX)
        self.roots = dict(MBOX_MCP_INPUT_ROOTS=str(self.inp), MBOX_MCP_OUTPUT_ROOTS=str(self.out))
        self.enterContext(patch.dict(os.environ, self.roots))

    def test_default_privacy_and_top_counts(self):
        result = server.inspect_mbox(self.path.name)
        self.assertEqual(result["messages"], 2)
        self.assertEqual(result["first_utc"], "2024-01-01T07:00:00Z")
        self.assertEqual(result["last_utc"], "2024-01-02T02:15:16Z")
        self.assertIsNone(result["next_cursor"])
        self.assertEqual(result["issues"], {})
        for private in ("top", "example.invalid", "Inbox", "BODY", "SUM", str(self.inp)):
            self.assertNotIn(private, json.dumps(result))
        result = server.inspect_mbox(self.path.name, top_n=5)
        self.assertEqual(result["issues"], {})
        self.assertEqual(result["top"]["senders"], [{"value": "author@example.invalid", "messages": 2}])
        self.assertEqual(result["top"]["recipients"], [
            {"value": "test@example.invalid", "messages": 2},
            {"value": "hidden@example.invalid", "messages": 1},
        ])
        self.assertEqual(result["top"]["labels"], [
            {"value": "Inbox", "messages": 2}, {"value": "Important", "messages": 1},
            {"value": "Red, Blue", "messages": 1},
        ])

    def test_page_and_resume(self):
        first = server.inspect_mbox(self.path.name, max_messages=1)
        self.assertEqual(first["scanned_bytes"], OFFSET)
        second = server.inspect_mbox(self.path.name, cursor=first["next_cursor"])
        self.assertEqual(second["messages"], 1)
        self.assertEqual(second["scanned_bytes"], len(MAILBOX) - OFFSET)
        self.assertIsNone(second["next_cursor"])
        with patch.object(mail, "PAGE_BYTES", 5), patch.object(mail, "CHUNK", 37):
            self.assertEqual(server.inspect_mbox(self.path.name), first)
        with patch.object(mail, "UNIQUE_KEYS", 2):
            self.assertEqual(server.inspect_mbox(self.path.name, top_n=1)["next_cursor"], first["next_cursor"])
        self.path.write_bytes(MAILBOX + b"changed")
        with self.assertRaisesRegex(mail.MailError, "source_changed"):
            server.export_metadata_csv(self.path.name, "bad.csv", first["next_cursor"])
        self.assertEqual(list(self.out.iterdir()), [])

    def test_csv_and_single_message_export(self):
        info = server.export_metadata_csv(self.path.name, "mail.csv")
        self.assertEqual(info["rows"], 2)
        with (self.out / "mail.csv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(list(rows[0]), list(mail.COLUMNS))
        self.assertEqual(rows[0]["subject"], "'=2+2 Café")
        self.assertEqual(rows[1]["subject"], "'+SUM(1,2)")
        self.assertEqual(rows[1]["bcc"], "hidden@example.invalid")
        self.assertEqual(json.loads(rows[0]["labels"]), ["Inbox", "Red, Blue", "Important"])
        self.assertNotIn("BODY", str(rows))
        for row, offset, data in zip(rows, (0, OFFSET), (FIRST, SECOND), strict=True):
            self.assertEqual(int(row["offset"]), offset)
            self.assertEqual(int(row["message_bytes"]), len(data))
            target = f"{offset}.eml"
            result = server.export_eml(self.path.name, target, offset, row["source_id"])
            self.assertEqual((self.out / target).read_bytes(), data)
            self.assertEqual(result["sha256"], hashlib.sha256(data).hexdigest())
            self.assertNotIn("BODY", str(result))
        self.assertEqual(self.path.read_bytes(), MAILBOX)
        for offset in (1, len(TAKEOUT), len(MAILBOX)):
            with self.assertRaisesRegex(mail.MailError, "invalid_offset"):
                server.export_eml(self.path.name, "bad.eml", offset, info["source_id"])
        with self.assertRaisesRegex(mail.MailError, "source_changed"):
            server.export_eml(self.path.name, "bad.eml", 0, "0" * 64)
        self.assertFalse((self.out / "bad.eml").exists())

    def test_empty_invalid_and_large_headers(self):
        self.path.write_bytes(b"")
        self.assertEqual(server.inspect_mbox(self.path.name)["messages"], 0)
        self.path.write_bytes(b"From this is plain text\n")
        with self.assertRaisesRegex(mail.MailError, "invalid_mbox"):
            server.inspect_mbox(self.path.name)
        self.path.write_bytes(UNIX + b"Subject: " + b"x" * mail.HEADER_BYTES + b"\n\n"
                              + UNIX + b"Date: cannot parse\nSubject: =?x-unknown?Q?abc?=\n\n")
        result = server.export_metadata_csv(self.path.name, "issues.csv")
        self.assertEqual(result["issues"], {"large_header": 1, "undated": 2, "encoding": 1})
        self.assertIsNone(result["first_utc"])

    def test_index_is_global_private_and_uses_explicit_rules_before_the_catch_all(self):
        rules = {
            "catch_all_domains": ["example.invalid"],
            "addresses": {
                "AUTHOR@example.invalid": {"role": "owner"},
                "test@example.invalid": {"role": "person", "name": "Reader"},
                "new@example.invalid": {"role": "alias"},
                "absent@example.invalid": {"role": "alias"},
                "group@example.invalid": {"role": "list"},
            },
        }
        data = json.dumps(rules).encode()
        (self.inp / "config.json").write_bytes(data)
        extra = (b"From: First <first@example.invalid>\nTo: group@example.invalid, new@example.invalid\n"
                 b"Cc: new@example.invalid\nDelivered-To: new@example.invalid\n"
                 b"Reply-To: Other <other@example.invalid>\nList-Id: <group.example.invalid>\n"
                 b"In-Reply-To: <first@example.invalid>\nSubject: reply\n\nhidden body")
        self.path.write_bytes(MAILBOX + b"\n" + UNIX + extra)
        with patch.object(mail, "PAGE_BYTES", 1), patch.object(mail, "CHUNK", 37):
            result = server.export_review_index(self.path.name, "out.sqlite", "config.json", as_of="2026-01-01")
        self.assertEqual(result["mbox_sha256"], hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertEqual(result["messages"], 3)
        self.assertEqual(result["one_off_messages"], 1)
        for text in ("Reader", "example.invalid", "hidden body", "Inbox", "Author", "SECRET"):
            self.assertNotIn(text, str(result))
        path = self.out / "out.sqlite"
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("SELECT * FROM source").fetchone(),
                             (result["source_id"], result["mbox_sha256"], self.path.stat().st_size, 3, 0, "2026-01-01",
                              hashlib.sha256(data).hexdigest(), None))
            self.assertEqual(db.execute("SELECT field,address FROM one_offs").fetchall(),
                             [("to", "group@example.invalid")])
            self.assertEqual(db.execute("SELECT role,name,to_messages,months_since,status FROM activity "
                                        "WHERE address='test@example.invalid'").fetchone(),
                             ("person", "Reader", 2, 24, "stale"))
            self.assertEqual(db.execute("SELECT appearances,messages,status FROM activity "
                                        "WHERE address='new@example.invalid'").fetchone(), (3, 1, "undated"))
            self.assertEqual(db.execute("SELECT role, status FROM activity WHERE messages=0").fetchall(),
                             [("alias", "unseen")])
            self.assertEqual(db.execute("SELECT count(*) FROM labels WHERE label='Inbox'").fetchone(), (2,))
            self.assertEqual(db.execute("SELECT offset,message_bytes,from_name,attachment_count "
                                        "FROM messages WHERE offset=0").fetchone(), (0, len(FIRST), "Author", None))
            self.assertEqual(db.execute("SELECT list_id FROM messages WHERE is_reply").fetchall(),
                             [("<group.example.invalid>",)])
        self.assertNotIn(b"hidden body", path.read_bytes())
        self.assertEqual(list(self.out.iterdir()), [path])

    def test_mime_index_measures_bodies_and_identifies_repeated_payloads(self):
        from email.message import EmailMessage
        message = EmailMessage()
        message["Subject"] = "Re: first"
        message.set_content("two words")
        message.add_alternative("<p>HTML</p>", subtype="html")
        message.add_attachment(b"secret data", maintype="application", subtype="pdf", filename="../a.pdf")
        raw = message.as_bytes()
        self.path.write_bytes((UNIX + raw) * 2)
        result = server.export_review_index(self.path.name, "out.sqlite", include_mime=True)
        self.assertEqual(result["issues"], {"undated": 2})
        path = self.out / "out.sqlite"
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("SELECT text_words,text_bytes,html_bytes,is_reply,"
                                        "attachment_count,attachment_bytes FROM messages").fetchall(),
                             [(2, 10, 12, 1, 1, 11)] * 2)
            self.assertEqual(db.execute("SELECT filename,content_type,decoded_bytes,sha256,count(*) "
                                        "FROM attachments GROUP BY sha256").fetchall(),
                             [("../a.pdf", "application/pdf", 11, hashlib.sha256(b"secret data").hexdigest(), 2)])
        for private in (b"secret data", b"two words", b"<p>HTML</p>"):
            self.assertNotIn(private, path.read_bytes())
        self.assertEqual(list(self.out.iterdir()), [path])
        self.assertFalse((self.base / "a.pdf").exists())

    def test_compare_only_one_label_and_retain_all_alternatives_links_and_files(self):
        from email.message import EmailMessage

        def sample(*, label="Sent", plain="private words", link="one", tag="p",
                   files=(b"a", b"b"), parent="", refs=""):
            item = EmailMessage()
            item["X-Gmail-Labels"] = label
            if parent:
                item["In-Reply-To"] = parent
            if refs:
                item["References"] = refs
            item.set_content(plain)
            item.add_alternative(f'<{tag}><a href="/{link}">private link</a></{tag}>', subtype="html")
            for data in files:
                item.add_attachment(data, maintype="application", subtype="pdf", filename="file.pdf")
            return UNIX + item.as_bytes()

        self.path.write_bytes(b"".join([
            sample(), sample(files=(b"b", b"a"), parent="<a>", refs="<a>"),
            sample(tag="div", parent="<a>", refs="<b> <a>"), sample(plain="private edits"),
            sample(link="two"), sample(files=(b"a", b"a", b"b")), sample(files=(b"a", b"c")),
            sample(tag="blockquote"), sample(plain="> quoted"), sample(label="sent"),
        ]))
        result = server.export_review_index(self.path.name, "out.sqlite", compare_label="Sent")
        self.assertEqual(result["fingerprints"], 9)
        path = self.out / "out.sqlite"
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("SELECT compare_label FROM source").fetchone(), ("Sent",))
            self.assertEqual(db.execute("SELECT count(attachment_count) FROM messages").fetchone(), (9,))
            rows = db.execute("SELECT body_sha256,text_sha256,files_sha256,has_quote,"
                              "has_references,direct_parent FROM fingerprints ORDER BY offset").fetchall()
        self.assertEqual(rows[0][:3], rows[1][:3])
        self.assertEqual([row[4:] for row in rows[:3]], [(0, 0), (1, 1), (1, 0)])
        self.assertNotEqual(rows[0][0], rows[2][0])
        self.assertEqual(rows[0][1], rows[2][1])
        self.assertEqual(len({rows[i][1] for i in (0, 3, 4)}), 3)
        self.assertEqual(len({rows[i][2] for i in (0, 5, 6)}), 3)
        self.assertEqual([row[3] for row in rows], [0] * 7 + [1, 1])
        for private in (b"private words", b"private link", b"/one"):
            self.assertNotIn(private, path.read_bytes())
            self.assertNotIn(private.decode(), json.dumps(result))

    def test_comparison_skips_bad_text_and_large_bodies_and_counts_unnamed_parts(self):
        prefix = UNIX + b"X-Gmail-Labels: Sent\n"
        self.path.write_bytes(prefix + b"Content-Type: text/html; charset=utf-8\n\n\xff\n"
                              + prefix + b"\nlong message\n" + prefix + b"Content-Type: image/png\n\nx\n"
                              + prefix + b"Content-Type: image/png\n\ny\n")
        with patch.object(mail_index, "COMPARE_BYTES", 8):
            result = server.export_review_index(self.path.name, "out.sqlite", compare_label="Sent")
        self.assertEqual(result["fingerprints"], 2)
        self.assertEqual(result["issues"], {"undated": 4, "invalid_comparison": 1, "comparison_limit": 1})
        with closing(sqlite3.connect(self.out / "out.sqlite")) as db:
            self.assertEqual(db.execute("SELECT count(DISTINCT text_sha256) FROM fingerprints").fetchone(), (2,))
            self.assertEqual(db.execute("SELECT count(attachment_count) FROM messages").fetchone(), (4,))

    def test_index_unknown_mime_metrics_and_local_errors(self):
        damaged = (b"Content-Type: application/pdf\nContent-Disposition: attachment\n"
                   b"Content-Transfer-Encoding: base64\n\nA\n")
        multipart = (b"Content-Type: multipart/mixed; boundary=x\n\n--x\n\nhello\n--x--\n")
        self.path.write_bytes(UNIX + damaged + UNIX + multipart + UNIX + b"\nsmall\n" + TAKEOUT + FIRST)
        with patch.object(mail_index, "MIME_BYTES", len(FIRST) - 1), patch.object(mail_index, "MIME_PARTS", 1):
            result = server.export_review_index(self.path.name, "issues.sqlite", include_mime=True)
        self.assertEqual(result["issues"], {"undated": 3, "invalid_mime": 1, "part_limit": 1, "mime_too_large": 1})
        with closing(sqlite3.connect(self.out / "issues.sqlite")) as db:
            self.assertEqual(db.execute("SELECT attachment_count FROM messages ORDER BY offset").fetchall(),
                             [(None,), (None,), (0,), (None,)])
            self.assertEqual(db.execute("SELECT as_of FROM source").fetchone(), ("2024-01-02",))
            self.assertEqual(db.execute("SELECT count(*) FROM attachments").fetchone(), (0,))

    def test_index_activity_windows_and_one_off_fields(self):
        self.path.write_bytes(b"".join(
            UNIX + b"From: sender@example.invalid\nTo: a" + str(i).encode() + b"@example.invalid\n"
            + b"Date: 1 " + stamp + b" 12:00:00 +0000\n\n"
            for i, stamp in enumerate((b"Jan 2025", b"Feb 2023", b"Jan 2023", b"Feb 2021", b"Jan 2021"))))
        result = server.export_review_index(self.path.name, "out.sqlite", as_of="2024-02-10")
        self.assertEqual(result["one_off_messages"], 5)
        with closing(sqlite3.connect(self.out / "out.sqlite")) as db:
            self.assertEqual(db.execute("SELECT months_since,status FROM activity WHERE to_messages=1 "
                                        "ORDER BY address").fetchall(), [
                (-11, "future"), (12, "active"), (13, "stale"), (36, "stale"), (37, "inactive")])
            self.assertEqual(db.execute("SELECT DISTINCT field FROM one_offs").fetchall(), [("to",)])

    def test_index_limits_bad_rules_and_no_partial_publication(self):
        def export(**kwargs):
            return server.export_review_index(self.path.name, "check.sqlite", **kwargs)

        rules = self.inp / "rules.json"
        for text in ('[]', '{"addresses": {}, "addresses": {}}', '{"unknown": []}',
                     '{"addresses":{"x@example.invalid":{"role":"invalid"}}}',
                     '{"addresses":{"X@example.invalid":{"role":"owner"},"x@example.invalid":{"role":"list"}}}',
                     '{"catch_all_domains":["*.example.invalid"]}'):
            rules.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(mail.MailError, "invalid_identities"):
                export(identities_path=rules.name)
        with patch.object(mail_index, "IDENTITY_BYTES", 1):
            with self.assertRaisesRegex(mail.MailError, "identity_limit"):
                export(identities_path=rules.name)
        with self.assertRaisesRegex(mail.MailError, "invalid_date"):
            export(as_of="2024-02-30")
        with self.assertRaises(fs.Denied):
            export(identities_path=str(self.out / "rules.json"))
        for limit in ("INDEX_BYTES", "INDEX_MESSAGES"):
            with patch.object(mail_index, limit, 1), self.assertRaisesRegex(mail.MailError, "index_limit"):
                export()
        original = mail_index.build

        def change(*args):
            result = original(*args)
            self.path.write_bytes(b"")
            return result

        with patch.object(mail_index, "build", side_effect=change):
            with self.assertRaisesRegex(mail.MailError, "source_changed"):
                export()
        self.assertEqual(list(self.out.iterdir()), [])
        for suffix in ("-journal", "-wal", "-shm"):
            stale = self.out / ("check.sqlite" + suffix)
            stale.write_bytes(b"held")
            with self.assertRaisesRegex(mail.MailError, "conflict"):
                export()
            self.assertEqual(stale.read_bytes(), b"held")
            stale.unlink()
        empty = export()
        self.assertEqual(empty["messages"], 0)
        self.assertEqual(empty["mbox_sha256"], hashlib.sha256(b"").hexdigest())
        with self.assertRaisesRegex(mail.MailError, "conflict"):
            export()

    def test_index_field_counts_and_bad_header(self):
        self.path.write_bytes(
            UNIX + b"From: reader@example.invalid\nReply-To: Reader@example.invalid\n"
            b"To: user@example.invalid, USER@example.invalid\nBcc: user@example.invalid\n"
            b"X-Forwarded-For: other@example.invalid\n\nbody\n"
            + UNIX + b"Subject: " + b"x" * mail.HEADER_BYTES + b"\n\nbody")
        report = server.export_review_index(self.path.name, "mail.sqlite", include_mime=True)
        self.assertEqual(report["one_off_messages"], 1)
        with closing(sqlite3.connect(self.out / "mail.sqlite")) as db:
            self.assertEqual(db.execute("SELECT appearances,messages,sender_hits,recipient_hits "
                                        "FROM activity ORDER BY address").fetchall(),
                             [(1, 1, 0, 1), (2, 1, 2, 0), (3, 1, 0, 3)])
            self.assertEqual(db.execute("SELECT field FROM one_offs ORDER BY field").fetchall(),
                             [("from",), ("to",)])
            self.assertEqual(db.execute("SELECT attachment_count FROM messages ORDER BY offset").fetchall(),
                             [(0,), (None,)])

    def test_damaged_headers_stay_local_to_one_record(self):
        self.path.write_bytes(
            UNIX + b"Subject: =?utf-8?b?A?=\nDate: Thu, 3 Jan 2002 12:00:00 -0000\n\n"
            + UNIX + b"Subject: " + b"x" * (mail.FIELD_BYTES + 1) + b"\n\n"
            + TAKEOUT + FIRST
        )
        summary = server.export_metadata_csv(self.path.name, "issues.csv")
        self.assertEqual(summary["issues"], {"undated": 2, "encoding": 1, "large_field": 1})
        self.assertEqual(summary["messages"], 3)
        self.assertEqual(summary["first_utc"], "2024-01-02T02:15:16Z")

    def test_source_change_during_export_discards_staged_file(self):
        original_scan = mail.scan

        def change_after_read(*args):
            result = original_scan(*args)
            self.path.write_bytes(MAILBOX + b"changed")
            return result

        with patch.object(mail, "scan", side_effect=change_after_read):
            with self.assertRaisesRegex(mail.MailError, "source_changed"):
                server.export_metadata_csv(self.path.name, "interrupted.csv")
        self.assertEqual(list(self.out.iterdir()), [])

    def test_no_overwrite_including_publish_race(self):
        target = self.out / "held.csv"
        target.write_bytes(b"keep")
        with self.assertRaisesRegex(mail.MailError, "conflict"):
            server.export_metadata_csv(self.path.name, "held.csv")
        self.assertEqual(target.read_bytes(), b"keep")
        with patch.object(fs, "publish", side_effect=FileExistsError):
            with self.assertRaisesRegex(mail.MailError, "conflict"):
                server.export_metadata_csv(self.path.name, "raced.csv")
        self.assertEqual(list(self.out.iterdir()), [target])

    def test_path_policy(self):
        for path in ("../input/sample.mbox", "//share/mail.mbox", "C:relative.mbox",
                     ".hidden.mbox", "mail*.mbox", str(self.out / "sample.mbox")):
            with self.subTest(path=path), self.assertRaises(fs.Denied):
                server.inspect_mbox(path)
        with self.assertRaisesRegex(fs.Denied, "protected_path"):
            server.inspect_mbox(".ssh/mail.mbox", include_hidden=True)
        with self.assertRaises(fs.Denied):
            server.inspect_mbox(self.path.name, input_root=str(self.base))
        with self.assertRaises(fs.Denied):
            server.export_metadata_csv(self.path.name, str(self.inp / "file.csv"))
        with self.assertRaisesRegex(mail.MailError, "invalid_extension"):
            server.export_metadata_csv(self.path.name, "file.txt")
        with patch.dict(os.environ, MBOX_MCP_INPUT_ROOTS=""):
            with self.assertRaises(fs.Denied):
                server.inspect_mbox(str(self.path))

    @unittest.skipIf(os.name == "nt", "Windows symlink creation requires a separate OS privilege")
    def test_reject_links(self):
        (self.inp / "linked.mbox").symlink_to(self.path)
        with self.assertRaises(fs.Denied):
            server.inspect_mbox("linked.mbox")
        (self.inp / "alias.mbox").hardlink_to(self.path)
        with self.assertRaises(fs.Denied):
            server.inspect_mbox("alias.mbox")

    def test_eml_attachment(self):
        from email.message import EmailMessage
        msg = EmailMessage()
        msg.set_content("SECRET BODY")
        msg.add_attachment(b"private data", maintype="application", subtype="pdf", filename="../secret.pdf")
        source = self.inp / "one.eml"
        source.write_bytes(msg.as_bytes())
        facts = server.inspect_eml(source.name)
        self.assertNotIn("secret", str(facts).lower())
        row, = facts["attachments"]
        args = dict(source_id=facts["source_id"], index=row["index"], path=source.name)
        with self.assertRaisesRegex(mail.MailError, "invalid_extension"):
            server.export_attachment(output_path="out.exe", **args)
        output = server.export_attachment(output_path="out.pdf", **args)
        self.assertEqual((self.out / "out.pdf").read_bytes(), b"private data")
        self.assertEqual(output["sha256"], hashlib.sha256(b"private data").hexdigest())
        with self.assertRaisesRegex(mail.MailError, "conflict"):
            server.export_attachment(output_path="out.pdf", **args)
        source.write_bytes(msg.as_bytes() + b"changed")
        with self.assertRaisesRegex(mail.MailError, "source_changed"):
            server.export_attachment(output_path="next.pdf", **args)
        self.assertFalse((self.out / "next.pdf").exists())

    def test_real_stdio(self):
        async def exercise():
            params = StdioServerParameters(command=sys.executable, args=[str(Path(server.__file__).resolve())],
                                           env=self.roots)
            async with stdio_client(params, errlog=_diagnostics) as streams, ClientSession(*streams) as client:
                info = await client.initialize()
                self.assertEqual(info.server_info.name, "mbox_mcp")
                names = {tool.name for tool in (await client.list_tools()).tools}
                self.assertEqual(names, {"list_roots", "capabilities", "inspect_mbox",
                                         "export_metadata_csv", "export_eml", "inspect_eml", "export_attachment",
                                         "export_review_index"})

                async def call(name, **args):
                    result = await client.call_tool(name, args)
                    self.assertFalse(result.is_error, result.content)
                    self.assertNotIn("SECRET BODY", str(result))
                    return result.structured_content or json.loads(result.content[0].text)

                roots = await call("list_roots")
                self.assertEqual(roots["input_roots"], [str(self.inp)])
                self.assertEqual((await call("capabilities"))["inputs"], 1)
                args = dict(path=self.path.name, input_root=str(self.inp), output_root=str(self.out))
                page = await call("inspect_mbox", **args, max_messages=1)
                report = await call("export_review_index", **args, output_path="mail.sqlite", include_mime=True,
                                    compare_label="Important")
                self.assertEqual(report["messages"], 2)
                self.assertEqual(report["fingerprints"], 1)
                self.assertEqual(report["source_id"], page["source_id"])
                self.assertNotIn("example.invalid", str(report))
                for invalid in (dict(include_mime="false"), dict(as_of="yesterday"), dict(overwrite=True),
                                dict(compare_label=""), dict(compare_label="x" * 257)):
                    error = await client.call_tool("export_review_index", {**args, "output_path": "bad.sqlite", **invalid})
                    self.assertTrue(error.is_error)
                    self.assertIn("invalid_argument", error.content[0].text)
                    self.assertFalse((self.out / "bad.sqlite").exists())
                rows = await call("export_metadata_csv", **args, cursor=page["next_cursor"], output_path="one.csv")
                self.assertEqual(rows["rows"], 1)
                await call("export_eml", **args, offset=OFFSET, source_id=page["source_id"], output_path="one.eml")
                self.assertEqual((self.out / "one.eml").read_bytes(), SECOND)
                for invalid in (dict(max_messages=0), dict(top_n=51), dict(include_hidden="true"),
                                dict(overwrite=True), dict(cursor="private text")):
                    error = await client.call_tool("inspect_mbox", {**args, **invalid})
                    self.assertTrue(error.is_error)
                    self.assertIn("invalid_argument", error.content[0].text)
                    self.assertNotIn("private text", str(error))
                denied = await client.call_tool("inspect_mbox", {"path": "../private.mbox"})
                self.assertTrue(denied.is_error)
                self.assertNotIn("private.mbox", str(denied))

        asyncio.run(asyncio.wait_for(exercise(), timeout=25))


class SuiteDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    # Keep these public examples independent of the server and its installation path.
    LEGACY = {
        "inputs": 1,
        "format": "mbox",
        "max_messages": 100000,
        "page_bytes": 268435456,
        "max_message_bytes": 536870912,
        "max_header_bytes": 262144,
        "max_field_bytes": 8192,
        "max_top_n": 50,
        "page_unique_keys": 16384,
        "csv_columns": [
            "source_id",
            "offset",
            "message_bytes",
            "date_utc",
            "from",
            "to",
            "cc",
            "bcc",
            "labels",
            "message_id",
            "subject",
            "issues",
        ],
        "overwrite": False,
        "eml_bytes": 8388608,
        "review_index": {
            "max_bytes": 68719476736,
            "max_messages": 1000000,
            "database_bytes": 2147483648,
            "identity_bytes": 1048576,
            "mime_bytes": 67108864,
            "mime_parts": 128,
            "comparison_body_bytes": 1048576,
            "address_fields": [
                "from",
                "to",
                "cc",
                "bcc",
                "reply-to",
                "delivered-to",
                "x-original-to",
                "x-forwarded-to",
                "x-forwarded-for",
            ],
        },
        "attachment_suffixes": [".bin", ".gif", ".gpx", ".heic", ".jpg", ".mp3", ".mp4", ".pdf", ".png", ".zip"],
        "handoff": ["export_eml", "inspect_eml", "export_attachment", "metadata.inspect_file"],
    }
    OPERATIONS = {
        "capabilities": {
            "tool": "capabilities",
            "action": "discover",
            "subject": "mail.capabilities",
            "meaning": "support",
            "inputs": [],
            "outputs": [],
            "schema_digest": "87ae336551c7b2413f5853b5a7d4608faa971171abaa2dd0c97a8d0a922710e7",
            "options": [
                {"field": "contract_version", "type": "integer", "required": False},
                {"field": "tool", "type": "string", "required": False},
                {"field": "limit", "type": "integer", "required": False},
                {"field": "cursor", "type": "string", "required": False},
            ],
            "units": {},
            "continuation": {
                "field": "cursor",
                "type": "string",
                "next": "next_cursor",
                "terminal": None,
                "query": "same_selection",
            },
            "approval": "none",
            "availability": "unknown",
            "reason": "not_probed",
            "effect": "read",
            "private": False,
            "probe": None,
            "proofs": ["native_status"],
            "limits": {"request_bytes": 524288, "timeout_seconds": 600},
            "native_only": None,
            "details": {},
        },
        "export_attachment": {
            "tool": "export_attachment",
            "action": "export",
            "subject": "mail.attachment",
            "meaning": "attachment_file",
            "inputs": [
                {
                    "many": False,
                    "glob": False,
                    "min_count": 1,
                    "max_resolved": 1,
                    "role": "source",
                    "field": "path",
                    "kind": "message",
                    "required": True,
                },
            ],
            "outputs": [
                {
                    "many": False,
                    "glob": False,
                    "min_count": 1,
                    "max_resolved": 1,
                    "role": "destination",
                    "field": "output_path",
                    "kind": "file",
                    "required": True,
                },
            ],
            "schema_digest": "09f42e41767a8efeaa987cba186037c2538a9fc33d470374d79022ead3e8aff6",
            "options": [
                {"field": "index", "type": "integer", "required": True},
                {"field": "source_id", "type": "string", "required": True},
            ],
            "units": {"index": "part_index"},
            "continuation": None,
            "approval": "none",
            "availability": "unknown",
            "reason": "not_probed",
            "effect": "write",
            "private": True,
            "probe": "capabilities",
            "proofs": ["native_status", "artifact_receipt_if_written"],
            "limits": {"request_bytes": 524288, "timeout_seconds": 3600},
            "native_only": None,
            "details": {},
        },
        "export_eml": {
            "tool": "export_eml",
            "action": "export",
            "subject": "mail.message",
            "meaning": "stored_message",
            "inputs": [
                {
                    "many": False,
                    "glob": False,
                    "min_count": 1,
                    "max_resolved": 1,
                    "role": "source",
                    "field": "path",
                    "kind": "mailbox",
                    "required": True,
                },
            ],
            "outputs": [
                {
                    "many": False,
                    "glob": False,
                    "min_count": 1,
                    "max_resolved": 1,
                    "role": "destination",
                    "field": "output_path",
                    "kind": "file",
                    "required": True,
                },
            ],
            "schema_digest": "1603d3b946f64b251204cad8ce66942a3c657196b08de43c0ce40876562c440b",
            "options": [
                {"field": "offset", "type": "integer", "required": True},
                {"field": "source_id", "type": "string", "required": True},
            ],
            "units": {"offset": "bytes"},
            "continuation": None,
            "approval": "none",
            "availability": "unknown",
            "reason": "not_probed",
            "effect": "write",
            "private": True,
            "probe": "capabilities",
            "proofs": ["native_status", "artifact_receipt_if_written"],
            "limits": {"request_bytes": 524288, "timeout_seconds": 3600},
            "native_only": None,
            "details": {},
        },
        "export_metadata_csv": {
            "tool": "export_metadata_csv",
            "action": "export",
            "subject": "mailbox.metadata_csv",
            "meaning": "header_csv_page",
            "inputs": [
                {
                    "many": False,
                    "glob": False,
                    "min_count": 1,
                    "max_resolved": 1,
                    "role": "source",
                    "field": "path",
                    "kind": "mailbox",
                    "required": True,
                },
            ],
            "outputs": [
                {
                    "many": False,
                    "glob": False,
                    "min_count": 1,
                    "max_resolved": 1,
                    "role": "destination",
                    "field": "output_path",
                    "kind": "file",
                    "required": True,
                },
            ],
            "schema_digest": "8750a90353ed87194e4b227d138d7e82b671429d883a513897c14c85ae22baa7",
            "options": [
                {"field": "cursor", "type": "string|null", "required": False},
                {"field": "max_messages", "type": "integer", "required": False},
            ],
            "units": {},
            "continuation": {
                "field": "cursor",
                "type": "string",
                "next": "next_cursor",
                "terminal": None,
                "query": "same_selection",
            },
            "approval": "none",
            "availability": "unknown",
            "reason": "not_probed",
            "effect": "write",
            "private": True,
            "probe": "capabilities",
            "proofs": ["native_status", "artifact_receipt_if_written"],
            "limits": {"request_bytes": 524288, "timeout_seconds": 3600},
            "native_only": None,
            "details": {},
        },
        "export_review_index": {
            "tool": "export_review_index",
            "action": "export",
            "subject": "mailbox.index",
            "meaning": "sqlite_snapshot",
            "inputs": [
                {
                    "many": False,
                    "glob": False,
                    "min_count": 1,
                    "max_resolved": 1,
                    "role": "source",
                    "field": "path",
                    "kind": "mailbox",
                    "required": True,
                },
                {
                    "many": False,
                    "glob": False,
                    "min_count": 1,
                    "max_resolved": 1,
                    "role": "identities",
                    "field": "identities_path",
                    "kind": "file",
                    "required": False,
                },
            ],
            "outputs": [
                {
                    "many": False,
                    "glob": False,
                    "min_count": 1,
                    "max_resolved": 1,
                    "role": "destination",
                    "field": "output_path",
                    "kind": "file",
                    "required": True,
                },
            ],
            "schema_digest": "15e8dc8ffe44db35b78e2fe985044a130166732376790ffd88775dfd72bd8c73",
            "options": [
                {"field": "as_of", "type": "string|null", "required": False},
                {"field": "compare_label", "type": "string|null", "required": False},
                {"field": "include_mime", "type": "boolean", "required": False},
            ],
            "units": {},
            "continuation": None,
            "approval": "none",
            "availability": "unknown",
            "reason": "not_probed",
            "effect": "write",
            "private": True,
            "probe": "capabilities",
            "proofs": ["native_status", "artifact_receipt_if_written"],
            "limits": {"request_bytes": 524288, "timeout_seconds": 86400},
            "native_only": None,
            "details": {},
        },
        "inspect_eml": {
            "tool": "inspect_eml",
            "action": "inspect",
            "subject": "mail.message",
            "meaning": "attachment_index",
            "inputs": [
                {
                    "many": False,
                    "glob": False,
                    "min_count": 1,
                    "max_resolved": 1,
                    "role": "source",
                    "field": "path",
                    "kind": "message",
                    "required": True,
                },
            ],
            "outputs": [],
            "schema_digest": "c7c59e18b78c3f48d5fc626a7977708a28a348b72662a75b000a69056d90b525",
            "options": [],
            "units": {},
            "continuation": None,
            "approval": "none",
            "availability": "unknown",
            "reason": "not_probed",
            "effect": "read",
            "private": True,
            "probe": "capabilities",
            "proofs": ["native_status"],
            "limits": {"request_bytes": 524288, "timeout_seconds": 3600},
            "native_only": None,
            "details": {},
        },
        "inspect_mbox": {
            "tool": "inspect_mbox",
            "action": "inspect",
            "subject": "mail.mailbox",
            "meaning": "page_summary",
            "inputs": [
                {
                    "many": False,
                    "glob": False,
                    "min_count": 1,
                    "max_resolved": 1,
                    "role": "source",
                    "field": "path",
                    "kind": "mailbox",
                    "required": True,
                },
            ],
            "outputs": [],
            "schema_digest": "e5a2b9a30e626fc9b6766218ad02b347defa6b3fc564d506aad69b100d155be7",
            "options": [
                {"field": "cursor", "type": "string|null", "required": False},
                {"field": "max_messages", "type": "integer", "required": False},
                {"field": "top_n", "type": "integer", "required": False},
            ],
            "units": {},
            "continuation": {
                "field": "cursor",
                "type": "string",
                "next": "next_cursor",
                "terminal": None,
                "query": "same_selection",
            },
            "approval": "none",
            "availability": "unknown",
            "reason": "not_probed",
            "effect": "read",
            "private": True,
            "probe": "capabilities",
            "proofs": ["native_status"],
            "limits": {"request_bytes": 524288, "timeout_seconds": 3600},
            "native_only": None,
            "details": {},
        },
        "list_roots": {
            "tool": "list_roots",
            "action": "discover",
            "subject": "mail.roots",
            "meaning": "root_grants",
            "inputs": [],
            "outputs": [],
            "schema_digest": "3eee68a994f38e2617d40afe093c2e6c5b15debdc3676f14eebf518678964ac1",
            "options": [],
            "units": {},
            "continuation": None,
            "approval": "none",
            "availability": "unknown",
            "reason": "not_probed",
            "effect": "read",
            "private": True,
            "probe": None,
            "proofs": ["native_status"],
            "limits": {"request_bytes": 524288, "timeout_seconds": 600},
            "native_only": None,
            "details": {},
        },
    }
    EXAMPLE = {
        "protocol": "2025-11-25",
        "input_schema": {
            "type": "object",
            "properties": {
                "contract_version": {"type": "integer", "const": 1, "default": None},
                "tool": {"type": "string", "pattern": "^[a-z][a-z0-9_-]{0,63}$", "default": None},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                "cursor": {"type": "string", "minLength": 1, "maxLength": 4096, "default": None},
            },
        },
        "output_schema": {"type": "object", "additionalProperties": True},
        "request": {"contract_version": 1, "tool": "capabilities", "limit": 20},
        "response": {
            "contract_version": 1,
            "server": "mbox",
            "status": "ok",
            "operations": [OPERATIONS["capabilities"]],
            "next_cursor": None,
            "warnings": [],
        },
        "pagination": {
            "request": {"contract_version": 1, "limit": 1},
            "order": [
                "capabilities",
                "export_attachment",
                "export_eml",
                "export_metadata_csv",
                "export_review_index",
                "inspect_eml",
                "inspect_mbox",
                "list_roots",
            ],
            "terminal": None,
            "expired": {
                "contract_version": 1,
                "server": "mbox",
                "status": "error",
                "operations": [],
                "next_cursor": None,
                "warnings": ["stale_cursor"],
            },
        },
    }

    @staticmethod
    def digest(tool, protocol):
        data = json.dumps([tool.input_schema, tool.output_schema, protocol],
                          sort_keys=True, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(data.encode()).hexdigest()

    @asynccontextmanager
    async def session(self):
        with tempfile.TemporaryDirectory() as root:
            params = StdioServerParameters(
                command=sys.executable, args=[str(Path(server.__file__).resolve())],
                env=dict(MBOX_MCP_INPUT_ROOTS=root, MBOX_MCP_OUTPUT_ROOTS=root),
            )
            async with asyncio.timeout(25), stdio_client(params, errlog=_diagnostics) as streams, ClientSession(*streams) as client:
                info = await client.initialize()
                yield client, info.protocol_version, root

    async def discover(self, client, request):
        result = await client.call_tool("capabilities", request)
        self.assertFalse(result.is_error, result.content)
        self.assertEqual(json.loads(result.content[0].text), result.structured_content)
        return result.structured_content

    async def test_stdio_contract_and_pages(self):
        example = self.EXAMPLE
        pages = example["pagination"]
        async with self.session() as (client, protocol, root):
            self.assertEqual(protocol, example["protocol"])
            listing = (await client.list_tools()).tools
            self.assertEqual(sorted(t.name for t in listing), pages["order"])
            tools = {t.name: t for t in listing}
            self.assertEqual(tools["capabilities"].input_schema, example["input_schema"])
            self.assertEqual(tools["capabilities"].output_schema, example["output_schema"])
            legacy = await self.discover(client, {})
            self.assertEqual(json.dumps(legacy, sort_keys=True), json.dumps(self.LEGACY, sort_keys=True))
            self.assertEqual(await self.discover(client, example["request"]), example["response"])

            query = pages["request"].copy()
            for index, name in enumerate(pages["order"]):
                reply = await self.discover(client, query)
                self.assertNotIn(root, str(reply))
                self.assertEqual(self.digest(tools[name], protocol), self.OPERATIONS[name]["schema_digest"])
                cursor = reply["next_cursor"]
                self.assertEqual(reply, dict(example["response"], operations=[self.OPERATIONS[name]],
                                             next_cursor=cursor))
                if index + 1 < len(tools):
                    self.assertIsInstance(cursor, str)
                    self.assertTrue(cursor)
                    query["cursor"] = cursor
            self.assertIs(cursor, pages["terminal"])

    async def test_negotiated_protocol(self):
        with patch("mcp.client.session.LATEST_HANDSHAKE_VERSION", "2025-06-18"):
            async with self.session() as (client, protocol, _):
                self.assertEqual(protocol, "2025-06-18")
                listing = (await client.list_tools()).tools
                reply = await self.discover(client, {"contract_version": 1})
                expected = [dict(self.OPERATIONS[t.name], schema_digest=self.digest(t, protocol))
                            for t in sorted(listing, key=lambda t: t.name)]
                self.assertEqual(reply, dict(self.EXAMPLE["response"], operations=expected))

    async def test_invalid_requests(self):
        async with self.session() as (client, _, root):
            private = str(Path(root) / "private.mbox")
            for args in ({"tool": "capabilities"}, {"limit": 20}, {"cursor": private},
                         *({"contract_version": value} for value in (None, True, 1.0, "1", 0, 2, private)),
                         *(dict(contract_version=1, limit=v) for v in (None, True, 1.0, "1", 0, 101)),
                         *(dict(contract_version=1, tool=v) for v in (None, False, private, "", "a" * 65)),
                         *(dict(contract_version=1, cursor=v) for v in (None, 1, "", "a" * 4097)),
                         {"contract_version": 1, private: private}):
                result = await client.call_tool("capabilities", args)
                self.assertTrue(result.is_error)
                self.assertIsNone(result.structured_content)
                self.assertEqual([item.text for item in result.content], ["invalid_argument"])
                self.assertNotIn(private, str(result))
            reply = await self.discover(client, dict(contract_version=1, cursor=private))
            self.assertEqual(reply, self.EXAMPLE["pagination"]["expired"])

    async def test_cursor_scope_and_restart(self):
        pages = self.EXAMPLE["pagination"]
        async with self.session() as (client, _, _):
            first = await self.discover(client, pages["request"])
            query = dict(pages["request"], cursor=first["next_cursor"])
            for change in ({"limit": 2}, {"tool": "export_attachment"}):
                self.assertEqual(await self.discover(client, query | change), pages["expired"])
            self.assertEqual((await self.discover(client, query))["operations"],
                             [self.OPERATIONS["export_attachment"]])
        async with self.session() as (client, _, _):
            self.assertEqual(await self.discover(client, query), pages["expired"])

    async def test_cursor_expires_without_native_probes(self):
        pages = self.EXAMPLE["pagination"]
        with (patch("suite_advertise.time") as clock, patch.object(server, "_path") as path,
              patch.object(fs, "list_roots") as roots):
            clock.monotonic.return_value = 100
            first = await server.mcp.call_tool("capabilities", pages["request"])
            query = dict(pages["request"], cursor=first.structured_content["next_cursor"])
            clock.monotonic.return_value = 399
            valid = await server.mcp.call_tool("capabilities", query)
            self.assertEqual(valid.structured_content["status"], "ok")
            clock.monotonic.return_value = 400
            expired = await server.mcp.call_tool("capabilities", query)
            self.assertEqual(expired.structured_content, pages["expired"])
            path.assert_not_called()
            roots.assert_not_called()

    async def test_live_listing_and_schema_changes(self):
        listing = await server.mcp.list_tools()
        for change, warning in (({"name": "replacement"}, "listing_changed"),
                                ({"input_schema": {"type": "string"}}, "contract_changed"),
                                ({"output_schema": {"type": "string"}}, "contract_changed")):
            changed = [t.model_copy(update=change) if t.name == "inspect_mbox" else t for t in listing]
            with patch.object(server.mcp, "list_tools", return_value=changed):
                result = await server.mcp.call_tool("capabilities", {"contract_version": 1})
                self.assertEqual(result.structured_content,
                                 dict(self.EXAMPLE["pagination"]["expired"], warnings=[warning]))


class SuiteHandoffTests(unittest.TestCase):
    # Keep the example usable without the plan folder or a metadata server.
    HANDOFF = {
        "producer": {
            "id": "make", "server": "mbox", "tool": "export_review_index",
            "request": {
                "contract_version": 1,
                "options": {},
                "inputs": {"source": {"path": "box.mbox"}},
                "outputs": {"destination": {"path": "review.sqlite"}},
            },
        },
        "arguments": {"path": "box.mbox", "output_path": "review.sqlite"},
        "verified_file": "review.sqlite",
        "consumer": {
            "id": "check", "server": "file_metadata", "tool": "query_sqlite",
            "request": {
                "contract_version": 1,
                "options": {"sql": "SELECT count(*) AS total FROM messages"},
                "inputs": {"source": {"$file": "make", "path": "review.sqlite"}},
            },
        },
        "consumer_arguments": {"sql": "SELECT count(*) AS total FROM messages", "path": "review.sqlite"},
        "consumer_schema_digest": "0458ac717e8a939435c3d14814bf05f8329a17dd35d88d099165e067f94fe6b8",
    }

    def setUp(self):
        MailTests.setUp(self)
        self.path = self.path.rename(self.inp / "box.mbox")
        self.index = self.out / self.HANDOFF["verified_file"]
        self.consumer_roots = [self.out]
        self.calls = []

    def _arguments(self, tool, request):
        descriptor = server.DESCRIPTORS[tool]
        self.assertEqual(descriptor, SuiteDiscoveryTests.OPERATIONS[tool])
        self.assertEqual(request["contract_version"], 1)
        args = request["options"].copy()
        self.assertTrue(args.keys() <= {option["field"] for option in descriptor["options"]})
        for group in ("inputs", "outputs"):
            roles = request.get(group, {})
            for binding in descriptor[group]:
                role = binding["role"]
                if binding["required"] or role in roles:
                    args[binding["field"]] = roles[role]["path"]
        return args

    def _pages(self, tool):
        continuation = server.DESCRIPTORS[tool]["continuation"]
        self.assertEqual(continuation["query"], "same_selection")
        request = {"contract_version": 1, "inputs": {"source": {"path": self.path.name}},
                   "options": {"max_messages": 1}}
        pages = []
        seen = set()
        for number in range(2):
            if tool == "export_metadata_csv":
                request["outputs"] = {"destination": {"path": f"page-{number}.csv"}}
                page = server.export_metadata_csv(**self._arguments(tool, request))
            else:
                page = server.inspect_mbox(**self._arguments(tool, request))
            if pages and page["source_id"] != pages[0]["source_id"]:
                raise ValueError("source_changed")
            pages.append(page)
            cursor = page[continuation["next"]]
            if cursor is None:
                return pages
            if cursor in seen:
                raise ValueError("repeated_cursor")
            seen.add(cursor)
            request["options"][continuation["field"]] = cursor
        self.fail("unexpected_continuation")

    def test_single_message_pages(self):
        summaries = self._pages("inspect_mbox")
        exports = self._pages("export_metadata_csv")
        self.assertEqual([p["messages"] for p in summaries], [1, 1])
        self.assertEqual([p["rows"] for p in exports], [1, 1])
        for i, (summary, page) in enumerate(zip(summaries, exports, strict=True)):
            name = f"page-{i}.csv"
            self.assertTrue(page == dict(summary, output_path=name, rows=1))
            with (self.out / name).open(encoding="utf-8", newline="") as stream:
                row, = csv.DictReader(stream)
            self.assertTrue(row["source_id"] == summary["source_id"])
            self.assertTrue(int(row["offset"]) == (0, OFFSET)[i])
        self.assertEqual(len(list(self.out.iterdir())), 2)
        self.assertTrue(self.path.read_bytes() == MAILBOX)

    def test_stop_on_bad_continuation(self):
        first = server.inspect_mbox(self.path.name, max_messages=1)
        self.assertTrue(bool(first["next_cursor"]))
        for code, second in (("repeated_cursor", first),
                             ("source_changed", dict(first, source_id="0" * 64, next_cursor=None))):
            with patch.object(server, "inspect_mbox", side_effect=[first, second]) as inspect:
                with self.assertRaisesRegex(ValueError, code):
                    self._pages("inspect_mbox")
                self.assertEqual(inspect.call_count, 2)
                self.assertTrue(inspect.call_args.kwargs == {
                    "path": self.path.name, "max_messages": 1, "cursor": first["next_cursor"]})
        other = self.inp / "other.mbox"
        other.write_bytes(MAILBOX)
        with self.assertRaisesRegex(mail.MailError, "source_changed"):
            server.export_metadata_csv(other.name, "stale.csv", cursor=first["next_cursor"], max_messages=1)
        self.assertFalse(any(self.out.iterdir()))
        self.assertTrue(self.path.read_bytes() == other.read_bytes() == MAILBOX)

    def test_message_and_part_use_distinct_identities(self):
        from email.message import EmailMessage

        message = EmailMessage()
        message.set_content("SECRET BODY")
        payload = b"private data"
        message.add_attachment(payload, maintype="application", subtype="pdf", filename="../secret.pdf")
        raw = message.as_bytes()
        source = TAKEOUT + FIRST + UNIX + raw
        self.path.write_bytes(source)
        self._pages("export_metadata_csv")
        with (self.out / "page-1.csv").open(encoding="utf-8", newline="") as stream:
            row, = csv.DictReader(stream)
        args = self._arguments("export_eml", {
            "contract_version": 1, "inputs": {"source": {"path": self.path.name}},
            "outputs": {"destination": {"path": "selected.eml"}},
            "options": {"source_id": row["source_id"], "offset": int(row["offset"])},
        })
        self.assertTrue(args["offset"] == OFFSET)
        with self.assertRaisesRegex(mail.MailError, "invalid_offset"):
            server.export_eml(**dict(args, offset=OFFSET + 1))
        with self.assertRaisesRegex(mail.MailError, "source_changed"):
            server.export_eml(**dict(args, source_id=hashlib.sha256(raw).hexdigest()))
        self.assertEqual(len(list(self.out.iterdir())), 2)
        exported = server.export_eml(**args)
        eml = self.out / args["output_path"]
        self.assertTrue(eml.read_bytes() == raw)
        self.assertTrue(exported["sha256"] == hashlib.sha256(raw).hexdigest())
        with patch.dict(os.environ, MBOX_MCP_INPUT_ROOTS=str(self.out)):
            facts = server.inspect_eml(**self._arguments("inspect_eml", {
                "contract_version": 1, "inputs": {"source": {"path": eml.name}}, "options": {},
            }))
            self.assertTrue(facts["source_id"] == exported["sha256"] != row["source_id"])
            self.assertFalse("secret" in str(facts).lower())
            part, = facts["attachments"]
            self.assertGreater(part["index"], 0)
            args = self._arguments("export_attachment", {
                "contract_version": 1, "inputs": {"source": {"path": eml.name}},
                "outputs": {"destination": {"path": "selected.pdf"}},
                "options": {"source_id": facts["source_id"], "index": part["index"]},
            })
            with self.assertRaisesRegex(mail.MailError, "source_changed"):
                server.export_attachment(**dict(args, source_id=row["source_id"]))
            with self.assertRaisesRegex(mail.MailError, "invalid_index"):
                server.export_attachment(**dict(args, index=127))
            self.assertEqual(len(list(self.out.iterdir())), 3)
            saved = server.export_attachment(**args)
        self.assertTrue(saved == dict(part, output_path="selected.pdf"))
        self.assertTrue((self.out / "selected.pdf").read_bytes() == payload)
        self.assertTrue(saved["sha256"] == hashlib.sha256(payload).hexdigest())
        self.assertTrue(eml.read_bytes() == raw and self.path.read_bytes() == source)

    def _check_grants(self):
        roots = server.list_roots()
        if (roots["input_roots"] != [str(self.inp)] or str(self.out) not in roots["output_roots"]
                or self.consumer_roots != [self.out]):
            raise ValueError("denied")

    def _inspect_index(self):
        if any(os.path.lexists(str(self.index) + suffix) for suffix in ("-wal", "-shm", "-journal")):
            raise ValueError("sidecar")
        if self.index.is_symlink() or not self.index.is_file() or self.index.stat().st_nlink != 1:
            raise ValueError("invalid_file")
        return {"producer": self.HANDOFF["producer"]["id"], "path": self.HANDOFF["verified_file"],
                "size": self.index.stat().st_size, "sha256": hashlib.sha256(self.index.read_bytes()).hexdigest()}

    def _produce(self):
        self._check_grants()
        producer = self.HANDOFF["producer"]
        self.assertEqual((producer["server"], producer["tool"]), ("mbox", "export_review_index"))
        self.assertIsNone(server.DESCRIPTORS[producer["tool"]]["continuation"])
        args = self._arguments(producer["tool"], producer["request"])
        self.assertEqual(args, self.HANDOFF["arguments"])
        self.assertEqual(args["output_path"], self.HANDOFF["verified_file"])
        self.assertFalse(os.path.lexists(self.index))

        # Hold the writer connection so garbage collection cannot hide a missing close.
        connections = []
        connect = sqlite3.connect

        def track_writer(*args, **kwargs):
            db = connect(*args, **kwargs)
            connections.append(db)
            return db

        with patch.object(sqlite3, "connect", side_effect=track_writer):
            result = server.export_review_index(**args)
        self.assertTrue(bool(connections))
        for db in connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                db.execute("SELECT 1")
        self.assertTrue(result["output_path"] == args["output_path"])
        self.assertTrue(result["mbox_sha256"] == hashlib.sha256(MAILBOX).hexdigest())
        self.assertEqual(result["size_bytes"], len(MAILBOX))
        self.assertEqual(result["messages"], 2)
        self.assertFalse("next_cursor" in result)
        self.assertTrue(list(self.out.iterdir()) == [self.index])
        return result, self._inspect_index()

    def _query_sqlite(self, route, arguments):
        self.calls.append((route, arguments))
        path = self.consumer_roots[0] / arguments["path"]
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            cursor = db.execute(arguments["sql"])
            self.assertEqual([column[0] for column in cursor.description], ["total"])
            (total,), = cursor.fetchall()
        return {"total": total}

    def _consume(self, receipt, *, schema_digest, status="ok", item="ok", consumer=None):
        self._check_grants()
        if status != "ok" or item != "ok":
            raise ValueError("incomplete")
        if consumer is None:
            consumer = self.HANDOFF["consumer"]
        route = (consumer["server"], consumer["tool"])
        request = consumer["request"]
        if (route != ("file_metadata", "query_sqlite") or request["contract_version"] != 1
                or schema_digest != self.HANDOFF["consumer_schema_digest"]):
            raise ValueError("contract_changed")
        if receipt is None:
            raise ValueError("missing_receipt")
        if request["inputs"] != {"source": {"$file": receipt["producer"], "path": receipt["path"]}}:
            raise ValueError("wrong_reference")
        if receipt != self._inspect_index():
            raise ValueError("stale_receipt")
        arguments = {"path": receipt["path"], **request["options"]}
        if arguments != self.HANDOFF["consumer_arguments"]:
            raise ValueError("wrong_arguments")
        return self._query_sqlite(route, arguments)

    def test_review_index_handoff(self):
        first = server.inspect_mbox(self.path.name, max_messages=1)
        self.assertEqual(first["messages"], 1)
        self.assertTrue(bool(first["next_cursor"]))
        result, receipt = self._produce()
        self.assertTrue(result["source_id"] == first["source_id"])
        counts = self._consume(receipt, schema_digest=self.HANDOFF["consumer_schema_digest"])
        self.assertEqual(counts, {"total": 2})
        self.assertEqual(counts["total"], result["messages"])
        expected = self.HANDOFF["consumer"]
        self.assertTrue(self.calls == [((expected["server"], expected["tool"]), self.HANDOFF["consumer_arguments"])])
        self.assertTrue(self._inspect_index() == receipt)
        self.assertTrue(self.path.read_bytes() == MAILBOX)

    def test_reject_unverified_index_before_query(self):
        _, receipt = self._produce()
        consumer = self.HANDOFF["consumer"]
        request = consumer["request"]
        reference = request["inputs"]["source"]

        def reject(code, proof=receipt, **changes):
            kwargs = {"schema_digest": self.HANDOFF["consumer_schema_digest"], **changes}
            with self.assertRaisesRegex(ValueError, f"^{code}$"):
                self._consume(proof, **kwargs)
            self.assertEqual(len(self.calls), 0)
            self.assertTrue(self.path.read_bytes() == MAILBOX)

        reject("missing_receipt", None)
        reject("incomplete", status="partial")
        reject("incomplete", item="failed")
        reject("contract_changed", schema_digest="0" * 64)
        reject("contract_changed", consumer=dict(consumer, server="mbox"))
        reject("contract_changed", consumer=dict(consumer, tool="inspect_file"))
        reject("wrong_arguments", consumer=dict(consumer, request=dict(request, options={"sql": "SELECT 1"})))
        options = dict(request["options"], path="other.sqlite")
        reject("wrong_arguments", consumer=dict(consumer, request=dict(request, options=options)))
        for change in ({"$file": "other"}, {"path": "other.sqlite"}):
            inputs = {"source": {**reference, **change}}
            reject("wrong_reference", consumer=dict(consumer, request=dict(request, inputs=inputs)))
        reject("stale_receipt", dict(receipt, size=receipt["size"] + 1))
        reject("stale_receipt", dict(receipt, sha256="0" * 64))
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = Path(str(self.index) + suffix)
            sidecar.touch()
            reject("sidecar")
            sidecar.unlink()
        with patch.dict(os.environ, MBOX_MCP_OUTPUT_ROOTS=str(self.inp)):
            reject("denied")
        for roots in ([], [self.inp], [self.out, self.inp]):
            with patch.object(self, "consumer_roots", roots):
                reject("denied")
        self.assertTrue(self._inspect_index() == receipt)
        # A same-size replacement must fail even with the original receipt.
        data = self.index.read_bytes()
        self.index.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        reject("stale_receipt")

    def test_require_grants_before_index_export(self):
        with patch.object(server, "export_review_index") as export:
            with patch.dict(os.environ, MBOX_MCP_INPUT_ROOTS=os.pathsep.join(map(str, (self.inp, self.out)))):
                with self.assertRaisesRegex(ValueError, "denied"):
                    self._produce()
            with patch.dict(os.environ, MBOX_MCP_OUTPUT_ROOTS=str(self.inp)):
                with self.assertRaisesRegex(ValueError, "denied"):
                    self._produce()
            with patch.object(self, "consumer_roots", []):
                with self.assertRaisesRegex(ValueError, "denied"):
                    self._produce()
            export.assert_not_called()
        self.assertEqual(len(self.calls), 0)
        self.assertFalse(any(self.out.iterdir()))
        self.assertTrue(self.path.read_bytes() == MAILBOX)

    def test_index_source_change_and_publication_race(self):
        # Simulate a new identity at the post-read check. Keep the mail intact.
        with patch.object(server, "_identity", side_effect=["1" * 64, "2" * 64]):
            with self.assertRaisesRegex(mail.MailError, "source_changed"):
                self._produce()
        self.assertFalse(any(self.out.iterdir()))
        self.assertTrue(self.path.read_bytes() == MAILBOX)
        publish = fs.publish

        def race(staged, target):
            target.write_bytes(b"keep")
            publish(staged, target)

        with patch.object(fs, "publish", side_effect=race):
            with self.assertRaisesRegex(mail.MailError, "conflict"):
                self._produce()
        self.assertTrue(list(self.out.iterdir()) == [self.index])
        self.assertTrue(self.index.read_bytes() == b"keep")
        self.assertTrue(self.path.read_bytes() == MAILBOX)
        self.assertEqual(len(self.calls), 0)


class StreamTests(unittest.TestCase):
    def test_chunk_seams_and_long_unbroken_body(self):
        for chunk_size in (32, 60, OFFSET, OFFSET + 5, OFFSET + len(UNIX) - 1, len(MAILBOX)):
            with self.subTest(chunk_size=chunk_size), patch.object(mail, "CHUNK", chunk_size):
                self.assertEqual(list(mail.records(io.BytesIO(MAILBOX), 0, len(MAILBOX))),
                                 [(0, len(TAKEOUT), OFFSET), (OFFSET, OFFSET + len(UNIX), len(MAILBOX))])
        raw = TAKEOUT + FIRST + b"x" * (2 * mail.CHUNK) + b"\n" + UNIX + SECOND
        result = mail.scan(io.BytesIO(raw), 0, len(raw), "test", 20)
        self.assertEqual(result["messages"], 2)
        with patch.object(mail, "MESSAGE_BYTES", 300):
            with self.assertRaisesRegex(mail.MailError, "message_too_large"):
                mail.scan(io.BytesIO(raw), 0, len(raw), "test", 20)

    def test_guard_formula_prefixes(self):
        for prefix in ("=", "+", "-", "@", "  =", "\t+", "\r@", "＝"):
            self.assertTrue(mail.safe_cell(prefix + "text").startswith("'"))
