"""Per-request grants, durable shared outputs and the real sandbox bridge."""

import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import sandbox_runner
from errors import ReaderError
from workspace import Workspace


def response(name="none", code="", **fields):
    return dict(
        answer="操作结果",
        tool=dict(
            name=name, code=json.dumps(fields, ensure_ascii=False) if fields else code
        ),
        canvasAction=dict(op="none", text="", query="", color=""),
    )


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        provider = patch("model_catalog.default_model", return_value="codex")
        provider.start()
        self.addCleanup(provider.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "sample.md"
        self.source.write_text("公开部分。其余未选段", encoding="utf-8")
        self.folder = self.root / "共享 文件"
        self.folder.mkdir()
        self.output = self.folder / "summary.md"
        self.start()
        cli = patch("codex_client.run_codex")
        self.model = cli.start()
        self.addCleanup(cli.stop)

    def start(self):
        self.w = Workspace([self.source], self.root / "state")
        self.addCleanup(self.w.close)
        self.key = self.doc()["documentId"]

    def doc(self):
        return self.w.view()["documents"][0]

    def action(self, action, **fields):
        d = self.doc()
        return self.w.action(
            dict(
                action=action,
                documentId=self.key,
                opened=d["opened"],
                view="preview",
                base=d["version"],
                **fields,
            )
        )

    def configure(
        self, *, pick=True, shared=True, web=False, python=False, session=False
    ):
        if pick:
            with patch("workspace.choose_shared_folder", return_value=self.folder):
                selected = self.action("pickShared")["pickedSharedPath"]
            self.assertEqual(selected, str(self.folder))
        self.action(
            "agentSettings",
            sharedPath=str(self.folder),
            revision=self.doc()["agent"]["revision"],
            shared=shared,
            web=web,
            session=session,
            python=python,
            bash=False,
            autoMarks=False,
        )

    def submit(self, job, mode="act"):
        self.action(
            "send",
            job=job,
            message="处理共享文件",
            mode=mode,
            writeAccess="view",
            scope="visible",
            visible="公开部分",
        )

    def send(self, job, mode="act", expected="done"):
        self.submit(job, mode)
        for _ in range(800):
            v = self.w.view()
            item = next(j for j in v["chat"] + v["jobs"] if j["id"] == job)
            if item["status"] not in ("queued", "running"):
                self.assertEqual(item["status"], expected, item)
                return item
            time.sleep(0.01)
        self.fail("worker did not finish")

    def events(self, job):
        return self.w.agent_log("documentId=" + self.key + "&after=0&job=" + job)[
            "events"
        ]

    def test_old_config_defaults_and_explicit_grants_across_restart(self):
        old = dict(
            session=True, id="old", python=False, bash=False, autoMarks=True, revision=2
        )
        self.w.journal.save(self.key, old)
        self.w.close()
        self.start()
        config = self.doc()["agent"]
        self.assertTrue(config["autoMarks"] and config["connected"])
        self.assertFalse(config["shared"] or config["web"])
        with self.assertRaises(ReaderError):
            self.configure(pick=False)
        self.configure(web=True, session=True)
        self.assertFalse(self.doc()["agent"]["connected"])
        self.w.close()
        self.start()
        cfg = self.doc()["agent"]
        self.assertEqual(cfg["sharedPath"], str(self.folder))
        self.assertTrue(cfg["shared"] and cfg["web"])
        self.folder.rename(self.root / "old")
        self.folder.mkdir()
        with self.assertRaises(ReaderError):
            self.submit("changed")
        self.model.assert_not_called()
        self.configure(shared=False, web=False, pick=False)

    def test_read_in_ask_and_revocation(self):
        self.w.backend = ""
        self.configure(web=True)
        self.output.write_text("来自文件的回答", encoding="utf-8")
        self.model.side_effect = [
            response("shared_list", path=""),
            response("shared_read", path="summary.md"),
            response(),
        ]
        self.send("read", "ask")
        request = self.model.call_args
        self.assertEqual(request.kwargs["tools"], ("shared_list", "shared_read"))
        self.assertTrue(request.kwargs["web"])
        self.assertIn("来自文件的回答", request.args[0])
        self.assertNotIn(str(self.folder), request.args[0])
        self.assertNotIn("其余未选段", request.args[0])
        self.configure(pick=False, shared=False)
        self.model.side_effect = [response()]
        self.send("off")
        self.assertFalse(self.model.call_args.kwargs.get("web"))
        self.assertFalse(self.model.call_args.kwargs["tools"])

    def test_web_alone_does_not_promise_a_sandbox(self):
        self.configure(web=True, shared=False)
        self.model.side_effect = [response()]
        self.send("web", "ask")
        self.assertTrue(self.model.call_args.kwargs["web"])
        self.assertNotIn("source.txt", self.model.call_args.args[0])
        self.assertNotIn("Do not use tools", self.model.call_args.args[0])
        self.action("edit", text="a" * 110000)
        with self.assertRaisesRegex(ReaderError, "10 万"):
            self.action(
                "send", job="too-long", mode="ask", scope="document", message="read"
            )

    def test_ask_cannot_write_even_when_model_requests_it(self):
        self.configure()
        self.model.side_effect = [
            response("shared_write", path="summary.md", text="no")
        ]
        self.send("ask", "ask", "error")
        self.assertFalse(self.output.exists())

    def test_receipt_remains_after_next_model_call_fails(self):
        self.configure()
        self.model.side_effect = [
            response("shared_write", path="summary.md", text="摘要"),
            ReaderError("failed"),
        ]
        item = self.send("late", expected="error")
        self.assertTrue(item["sharedWrites"][0]["created"])
        self.assertEqual(self.output.read_text(encoding="utf-8"), "摘要")
        events = self.events("late")
        self.assertEqual(
            [e["kind"] for e in events if e["kind"].startswith("shared.")],
            ["shared.request", "shared.result"],
        )
        log = self.w.agent_log("documentId=" + self.key)
        self.assertIn("summary.md", Path(log["logPath"]).read_text(encoding="utf-8"))

    def test_write_requires_prior_read_in_same_request_and_checks_version(self):
        self.configure()
        self.output.write_text("original", encoding="utf-8")
        write = response(
            "shared_write", path="summary.md", text="updated", overwrite=True
        )
        read = response("shared_read", path="summary.md")
        self.model.side_effect = [read, response(), write]
        self.send("one", "ask")
        self.send("two", expected="error")
        self.assertEqual(self.output.read_text(encoding="utf-8"), "original")
        self.model.side_effect = [read, write, response()]
        item = self.send("three")
        self.assertFalse(item["sharedWrites"][0]["created"])
        self.assertEqual(self.output.read_text(encoding="utf-8"), "updated")
        self.assertIsNone(self.doc()["agent"]["continueId"])

        def external_update(*args, **kwargs):
            self.output.write_text("external", encoding="utf-8")
            self.model.side_effect = [response()]
            return write

        def first(*args, **kwargs):
            self.model.side_effect = external_update
            return read

        self.model.side_effect = first
        self.send("stale", expected="error")
        self.assertEqual(self.output.read_text(encoding="utf-8"), "external")
        self.assertEqual(
            [
                e["data"]["status"]
                for e in self.events("stale")
                if e["kind"] == "shared.result"
            ],
            ["ok", "error"],
        )

    def test_files_opened_in_another_tab_are_protected(self):
        self.configure()
        self.output.write_text("protected", encoding="utf-8")
        self.w.open_file(self.output)
        self.model.side_effect = [response("shared_read", path="summary.md")]
        self.send("protected", expected="error")
        self.assertEqual(self.model.call_count, 1)

    def test_reject_malformed_parameters_and_unlogged_writes(self):
        self.configure()
        for number, code in enumerate(
            [
                '{"path":"summary.md","text":"a","text":"b"}',
                '{"path":"../summary.md","text":"a"}',
                '{"path":"summary.md","text":"a","other":"b"}',
            ]
        ):
            self.model.side_effect = [response("shared_write", code)]
            self.send("bad" + str(number), expected="error")
        append = self.w.journal.append

        def reject(*args):
            if args[2] == "shared.request":
                raise sqlite3.OperationalError()
            append(*args)

        with patch.object(self.w.journal, "append", side_effect=reject):
            self.model.side_effect = [
                response("shared_write", path="summary.md", text="no")
            ]
            self.send("nolog", expected="error")
        self.assertFalse(self.output.exists())

    @unittest.skipUnless(sandbox_runner.backend(), "Need a real sandbox")
    def test_program_import_export_with_no_host_paths_or_mount(self):
        self.configure(python=True)
        (self.folder / "in.csv").write_text("12,50", encoding="utf-8")
        self.model.side_effect = [
            response("shared_read", path="in.csv", toSandbox="input.csv"),
            response(
                "python",
                "from pathlib import Path\ns = Path('input.csv').read_text()\nPath('out.md').write_text(str(sum(map(int,s.split(',')))))",
            ),
            response("shared_write", path="summary.md", fromSandbox="out.md"),
            response(),
        ]
        self.send("bridge")
        self.assertEqual(self.output.read_text(), "62")
        self.assertNotIn(str(self.folder), self.model.call_args.args[0])
        self.assertNotIn("12,50", self.model.call_args.args[0])
        with sandbox_runner.Sandbox(
            {"source.txt": "unchanged"}, python=True, bash=False
        ) as box:
            for name in ("../file", "actions.jsonl", "source.txt", "canvas.py"):
                with self.assertRaises(ReaderError):
                    box.import_text(name, "not allowed")
            self.assertEqual(box.read("source.txt", 1024), "unchanged")
