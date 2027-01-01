"""Synthetic mail only. Each test owns its sources and export folder."""

import asyncio
import csv
import hashlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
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
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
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
