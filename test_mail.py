"""Synthetic mail only. Each test owns its sources and export folder."""

import asyncio
import csv
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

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
                                         "export_metadata_csv", "export_eml", "inspect_eml", "export_attachment"})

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
