"""Verify the plain-text journal against the SQLite history and actual CLI input."""

import os
import re
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from agent_journal import AgentJournal
from document import packed
from errors import ReaderError
from workspace import Workspace


class AgentLogFile(unittest.TestCase):
    key = "a" * 32

    def setUp(self):
        provider = patch("model_catalog.default_model", return_value="codex")
        provider.start()
        self.addCleanup(provider.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = self.root / "workspace.sqlite3"
        self.log = self.root / "files" / self.key / "agent.log"
        self.journal = AgentJournal(self.db)

    def read(self):
        return self.journal.read("documentId=" + self.key, {self.key})

    def test_full_raw_prompt_before_model_reply(self):
        source = self.root / "长文.md"
        source.write_text("可见内容。\n", encoding="utf-8")
        home = self.root / "private data"
        workspace = Workspace([source], home)
        self.addCleanup(workspace.close)
        doc = workspace.view()["documents"][0]
        key = doc["documentId"]
        query = "documentId=" + key
        log = Path(workspace.agent_log(query)["logPath"])
        self.assertEqual(log, home / "files" / key / "agent.log")
        self.assertFalse((source.parent / "agent.log").exists())
        if os.name != "nt":
            self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        observed = []

        def model(prompt, *args, **kwargs):
            observed.append((prompt, log.read_bytes()))
            return dict(answer="第一行\n第二行 <>&")

        with patch("codex_client.run_codex", side_effect=model):
            workspace.action(
                dict(
                    action="send",
                    job="task",
                    documentId=key,
                    opened=doc["opened"],
                    base=doc["version"],
                    view="preview",
                    message="解释内容",
                    scope="visible",
                    visible="原文🧪" * 23000 + " END",
                )
            )
            workspace.pool.shutdown(wait=True)
        ((prompt, before_reply),) = observed
        self.assertGreater(len(prompt), 65000)
        self.assertIn(("[prompt]\n" + prompt + "\n\n").encode(), before_reply)
        text = log.read_text(encoding="utf-8")
        self.assertIn("[answer]\n第一行\n第二行 <>&", text)
        self.assertNotIn(workspace.token, text)
        self.assertNotIn("logError", workspace.agent_log(query))
        workspace.action(
            dict(
                action="close",
                opened=doc["opened"],
                base=doc["version"],
                documentId=key,
            )
        )
        with self.assertRaises(ReaderError):
            workspace.agent_log(query)

    def test_upgrade_recovery_and_reopen_are_lossless(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            for kind, data in [
                ("queued", {}),
                ("request", dict(prompt="前一个请求\nEND")),
            ]:
                db.execute(
                    "INSERT INTO agent_events(document,job,time,kind,data) VALUES(?,?,?,?,?)",
                    (self.key, "first", "2026-06-02T00:00Z", kind, packed(data)),
                )
        self.journal.open(self.key)
        self.journal.append(
            self.key, "second", "tool", dict(name="python", code="x = 6\nprint(x)")
        )
        self.journal.append(
            self.key, "second", "output", dict(status=0, stdout="6\n", stderr="")
        )
        contents = self.log.read_bytes()
        self.assertIn("前一个请求\nEND".encode(), contents)
        self.assertIn(b"2026-06-02T00:00Z", contents)
        self.assertEqual(contents.count(b"interrupted"), 1)
        self.assertIn(b"[code]\nx = 6\nprint(x)", contents)
        self.assertIn(b"[stdout]\n6\n", contents)
        self.log.write_bytes(contents[:23])
        for _ in range(2):
            AgentJournal(self.db).open(self.key)
            self.assertEqual(self.log.read_bytes(), contents)

    def test_parallel_events_in_sql_order_across_pages_and_files(self):
        other = "b" * 32
        self.journal.open(self.key)
        self.journal.open(other)

        def append(n):
            self.journal.append(
                other if n % 5 == 0 else self.key,
                f"job-{n}",
                "request",
                dict(prompt=f"line-{n}"),
            )

        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(append, range(65)))
        self.assertTrue(self.read()["more"])
        for key in (other, self.key):
            result = self.journal.read(
                "documentId=" + key + "&job=job-1", {self.key, other}
            )
            path = Path(result["logPath"])
            with closing(sqlite3.connect(self.db)) as db:
                rows = db.execute(
                    "SELECT seq,job FROM agent_events WHERE document=? ORDER BY seq",
                    (key,),
                ).fetchall()
            self.assertEqual(
                re.findall(
                    r'^=== #(\d+) .*任务 "(job-\d+)" ===$',
                    path.read_text(encoding="utf-8"),
                    re.M,
                ),
                [(str(seq), job) for seq, job in rows],
            )

    def test_mirror_error_preserves_database_and_next_append_recovers(self):
        self.journal.open(self.key)
        with patch("agent_journal._record", side_effect=OSError("no space")):
            self.journal.append(self.key, "a", "request", dict(prompt="first"))
        result = self.read()
        self.assertTrue(result["logError"])
        self.assertEqual(result["events"][0]["data"]["prompt"], "first")
        self.journal.append(self.key, "b", "request", dict(prompt="second"))
        self.assertNotIn("logError", self.read())
        self.assertIn(b"first", self.log.read_bytes())
        self.assertIn(b"second", self.log.read_bytes())

    def test_do_not_append_to_hard_link(self):
        self.journal.open(self.key)
        extra = self.root / "private.txt"
        os.link(self.log, extra)
        self.journal.append(self.key, "a", "request", dict(prompt="secret"))
        self.assertEqual(extra.read_bytes(), b"")
        self.assertTrue(self.read()["logError"])

    @unittest.skipIf(
        os.name == "nt", "Creating symlinks may require privileges on Windows"
    )
    def test_refuse_linked_file_or_containing_directory(self):
        self.journal.open(self.key)
        self.log.unlink()
        target = self.root / "target"
        target.write_bytes(b"unchanged")
        self.log.symlink_to(target)
        self.journal.append(self.key, "a", "request", dict(prompt="secret"))
        self.assertTrue(self.read()["logError"])
        self.assertEqual(target.read_bytes(), b"unchanged")
        self.log.unlink()
        self.log.parent.rmdir()
        self.log.parent.symlink_to(self.root, target_is_directory=True)
        self.journal.open(self.key)
        self.assertTrue(self.read()["logError"])
        self.assertFalse((self.root / "agent.log").exists())
