"""Exercise real filesystem, SQLite and optional PDF transitions in isolation."""

import codecs
import os
import stat
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from errors import ReaderError
from file_store import StoredFile
from pdf_reflow import extract_pdf, reflow_pdf


class Files(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.data = self.root / "本机 数据"
        self.path = self.root / "讲稿 A.md"
        self.initial = codecs.BOM_UTF8 + "🧪 ABC 和 ABC\r\n题目\r\n".encode()
        self.path.write_bytes(self.initial)

    def open(self, path=None):
        file = StoredFile(path or self.path, self.data)
        self.addCleanup(file.close)
        return file

    def test_srt_is_editable_text_with_unchanged_timing(self):
        path = self.root / "example.srt"
        original = "1\r\n00:00:00,000 --> 00:00:01,500\r\n讲课\r\n"
        path.write_bytes(original.encode())
        captions = self.open(path)
        self.assertEqual(captions.format, "text")
        captions.commit(0, captions.text.replace("讲课", "试讲"), "revision")
        self.assertEqual(path.read_bytes(), original.replace("讲课", "试讲").encode())

    def test_reopen_and_restore_exact_bytes(self):
        if os.name != "nt":
            self.path.chmod(0o640)
        file = self.open()
        self.assertEqual(file.text, "🧪 ABC 和 ABC\n题目\n")
        span = dict(start=8, end=11, length=2)
        changed = file.text[:8] + "修改" + file.text[11:]
        with ThreadPoolExecutor() as pool:
            pool.submit(file.commit, 0, changed, "revision", span=span).result()
        self.assertEqual(
            self.path.read_bytes(),
            codecs.BOM_UTF8 + "🧪 ABC 和 修改\r\n题目\r\n".encode(),
        )
        self.assertEqual(
            (file.directory / "backups" / "v00000000.md").read_bytes(), self.initial
        )
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o640)
        file.close()
        other = self.open()
        self.assertEqual(
            (other.doc_id, other.version, other.text), (file.doc_id, 1, changed)
        )
        self.assertEqual(other.history()[1]["span"], span)
        other.commit(1, other.at(0), "restore")
        self.assertEqual(self.path.read_bytes(), self.initial)
        self.assertEqual(
            [e["kind"] for e in other.history()], ["initial", "revision", "restore"]
        )
        self.assertIsNone(other.history()[-1]["span"])
        self.assertEqual(other.at(1), changed)

    def test_mixed_newlines_outside_selection_are_untouched(self):
        original = b"A\r\nB\nC\rD\r\n"
        self.path.write_bytes(original)
        file = self.open()
        file.commit(
            0, "A\nB\nC\nE\nD\n", "revision", span=dict(start=4, end=5, length=3)
        )
        self.assertEqual(self.path.read_bytes(), original.replace(b"C", b"C\r\nE"))
        file.commit(1, "A\nB\nC\nD\n", "revision", span=dict(start=5, end=7, length=0))
        self.assertEqual(self.path.read_bytes(), original)

    def test_isolation_and_same_document_lease(self):
        file = self.open()
        with self.assertRaises(ReaderError):
            self.open()
        other = self.path.with_suffix(".html")
        other.write_bytes(self.initial)
        second = self.open(other)
        self.assertNotEqual(second.doc_id, file.doc_id)
        self.assertEqual(second.format, "html")
        second.commit(0, "<h1>文稿标题</h1>", "manual")
        self.assertEqual(file.version, 0)
        self.assertEqual(self.path.read_bytes(), self.initial)
        file.close()
        with self.assertRaises(ReaderError):
            file.commit(0, "stale", "manual")
        self.assertEqual(self.open().version, 0)

    def test_stale_and_invalid_edits_rejected(self):
        file = self.open()
        with self.assertRaises(ReaderError):
            file.commit(1, "new", "manual")
        with self.assertRaises(ReaderError):
            file.commit(0, "new", "manual", span=dict(start=2, end=5, length=3))
        for value in (False, -1, 1, 0.0, 2**100):
            with self.assertRaises(ReaderError):
                file.at(value)
        file.commit(0, file.text, "manual")
        self.assertEqual(file.version, 0)
        self.assertEqual(self.path.read_bytes(), self.initial)

    def test_external_edit_detected_and_reopened(self):
        file = self.open()
        self.path.write_bytes(b"<external>\n")
        with self.assertRaisesRegex(ReaderError, "工作台外"):
            file.commit(0, "ignored", "revision")
        self.assertEqual(file.version, 0)
        self.assertEqual(self.path.read_bytes(), b"<external>\n")
        file.close()
        current = self.open()
        self.assertEqual(current.version, 1)
        self.assertEqual(current.history()[-1]["kind"], "external")
        self.assertEqual(current.at(0), file.text)
        current.commit(1, "new\n", "manual")
        self.assertEqual(self.path.read_bytes(), b"new\n")

    def test_disk_error_and_recheck_before_swap(self):
        file = self.open()
        with patch("file_store.atomic_write", side_effect=OSError("disk full")):
            with self.assertRaises(ReaderError):
                file.commit(0, "never written", "revision")
        self.assertEqual(self.path.read_bytes(), self.initial)
        swap = file._swap

        def edit_during_save(encoded):
            self.path.write_bytes(b"changed by editor")
            swap(encoded)

        with patch.object(file, "_swap", side_effect=edit_during_save):
            with self.assertRaises(ReaderError):
                file.commit(0, "never written", "revision")
        self.assertEqual(self.path.read_bytes(), b"changed by editor")
        self.assertEqual(len(file.history()), 1)
        self.assertEqual(list(self.root.glob(".weiw-reader-*")), [])

    def test_crash_before_and_after_disk_swap(self):
        file = self.open()
        with patch.object(file, "_swap", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                file.commit(0, "draft", "manual")
        file.close()
        current = self.open()
        self.assertEqual(current.version, 0)
        drafts = list(current.directory.glob("unsaved-*.txt"))
        self.assertEqual([p.read_bytes() for p in drafts], [b"draft"])
        swap = current._swap

        def after_swap(encoded):
            swap(encoded)
            raise KeyboardInterrupt()

        with patch.object(current, "_swap", side_effect=after_swap):
            with self.assertRaises(KeyboardInterrupt):
                current.commit(0, "stored", "manual")
        current.close()
        reopened = self.open()
        self.assertEqual((reopened.version, reopened.text), (1, "stored"))
        self.assertEqual(reopened.history()[-1]["kind"], "manual")

    def test_bad_inputs(self):
        for name, contents in (
            ("fake.exe", b"ABC"),
            ("bad.txt", b"\xff"),
            ("binary.md", b"\x00"),
        ):
            path = self.root / name
            path.write_bytes(contents)
            with self.assertRaises(ReaderError):
                self.open(path)

    @unittest.skipIf(os.name == "nt", "Symlinks require special rights on Windows")
    def test_link_or_readonly_destination(self):
        symlink = self.root / "link.md"
        symlink.symlink_to(self.path)
        with self.assertRaises(ReaderError):
            self.open(symlink)
        file = self.open()
        self.path.chmod(0o444)
        with self.assertRaises(ReaderError):
            file.commit(0, "readonly", "revision")
        self.path.chmod(0o644)
        os.link(self.path, self.root / "alias.md")
        with self.assertRaises(ReaderError):
            file.commit(0, "linked", "revision")
        self.assertEqual(self.path.read_bytes(), self.initial)

    @unittest.skipUnless(find_spec("pymupdf"), "Optional PDF adapter not installed")
    def test_pdf_reflow_and_collision(self):
        path = self.root / "材料.pdf"
        original = reflow_pdf("两块样品，先测哪一块？")
        path.write_bytes(original)
        collision = self.root / "材料.revised.pdf"
        collision.write_bytes(b"owned by someone else")
        file = self.open(path)
        self.assertEqual(file.output.name, "材料.revised-2.pdf")
        self.assertIn("两块样品", file.text)
        new = "重排后的正文\n" * 60 + "ABC <b> DEF\n" + "W" * 400
        file.commit(0, new, "manual")
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(collision.read_bytes(), b"owned by someone else")
        actual = extract_pdf(file.output.read_bytes())
        self.assertEqual("".join(actual.split()), "".join(new.split()))
        file.close()
        current = self.open(path)
        self.assertEqual((current.version, current.text), (1, new))
        current.commit(1, current.at(0), "restore")
        self.assertIn("两块样品", extract_pdf(current.output.read_bytes()))
        current.output.write_bytes(b"external")
        with self.assertRaises(ReaderError):
            current.commit(2, new, "manual")
        self.assertEqual(current.output.read_bytes(), b"external")
        self.assertEqual(path.read_bytes(), original)
