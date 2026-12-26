"""Exercise shared chat, permission boundaries and writes with a deterministic CLI."""

import json
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from errors import ReaderError
from reader import parse_args
from tests.codex_workspace import ManualCodexWorkspace


def suggestion(text, scope="selection"):
    return {"answer": "建议稿", "edits": [{"id": scope, "text": text}]}


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.a = root / "报告.md"
        self.b = root / "证据.html"
        self.a.write_text("🧪 ABC 与 ABC", encoding="utf-8")
        self.b.write_text("<p>private</p>", encoding="utf-8")
        self.home = root / "工作台"
        self.open()
        model = patch("codex_client.run_codex", return_value=suggestion("DEF"))
        self.model = model.start()
        self.addCleanup(model.stop)

    def open(self):
        self.w = ManualCodexWorkspace([self.a, self.b], self.home)
        self.addCleanup(self.w.close)
        self.first, self.second = list(self.w.docs)

    def send(self, job="test", **kwargs):
        args = dict(
            job=job,
            action="send",
            documentId=self.first,
            base=0,
            message="Revise: 改写",
            scope="selection",
            selection=dict(start=8, end=11, text="ABC"),
        )
        return self.w.action(dict(args, **kwargs))

    def settle(self):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = self.w.view()
            if not any(j["status"] in ("running", "queued") for j in state["jobs"]):
                return state
            time.sleep(0.01)
        self.fail("unfinished job")

    def test_workspace_templates_do_not_overwrite_slide_prompts(self):
        from templates import Templates

        slides = Templates(self.home / "prompts")
        original = slides.entries()
        for item in self.w.templates.entries():
            if item["name"] not in ("common", "revision"):
                continue
            request = dict(action="template", name=item["name"], rev=item["rev"])
            updated = self.w.action(dict(request, text="请统一使用中文标点"))
            self.assertTrue(updated["custom"])
            self.assertEqual(updated["text"], "请统一使用中文标点")
            self.assertEqual(slides.entries(), original)
            reset = self.w.action(dict(request, rev=updated["rev"], reset=True))
            self.assertEqual(reset, item)

    def test_close_releases_lease_hides_history_and_rejects_stale_handles(self):
        self.send()
        doc = self.settle()["documents"][0]
        request = dict(
            action="close", documentId=self.first, base=1, opened=doc["opened"]
        )
        with self.assertRaises(ReaderError):
            self.w.action(dict(request, base=0))
        view = self.w.action(request)
        self.assertEqual([d["documentId"] for d in view["documents"]], [self.second])
        self.assertEqual(view["chat"], [])
        with self.assertRaises(ReaderError):
            self.send("stale", base=1)
        # Another process can now acquire this lease and see the persisted state.
        other = ManualCodexWorkspace([self.a], self.home)
        try:
            self.assertEqual(other.view()["chat"][0]["id"], "test")
            self.assertEqual(other.view()["documents"][0]["version"], 1)
        finally:
            other.close()
        with patch("workspace.choose_files", return_value=[self.a]):
            reopened = self.w.action({"action": "open"})
        self.assertEqual([j["id"] for j in reopened["chat"]], ["test"])
        with self.assertRaises(ReaderError):
            self.w.action(request)
        with self.assertRaises(ReaderError):
            self.w.action(dict(request, action="edit", text="stale"))
        with self.assertRaises(ReaderError):
            self.send(
                "stale-reference",
                message="为何？",
                documentId=self.second,
                selection=dict(start=3, end=10, text="private"),
                refs=[dict(documentId=self.first, opened=doc["opened"], version=1)],
            )
        self.assertEqual(self.a.read_text(encoding="utf-8"), "🧪 ABC 与 DEF")

    def test_close_blocks_active_jobs_and_previews_but_removes_error_cards(self):
        doc = self.w.view()["documents"][0]
        request = dict(
            action="close", documentId=self.first, base=0, opened=doc["opened"]
        )
        gate = threading.Event()
        self.addCleanup(gate.set)

        def respond(*args):
            gate.wait(5)
            return {"answer": "继续"}

        self.model.side_effect = respond
        self.send(message="为什么？")
        with self.assertRaisesRegex(ReaderError, "任务"):
            self.w.action(request)
        gate.set()
        self.settle()
        self.model.side_effect = None
        self.w.action({"action": "policy", "policy": "always"})
        self.send("preview")
        self.settle()
        with self.assertRaisesRegex(ReaderError, "确认"):
            self.w.action(request)
        self.w.action({"action": "discard", "job": "preview"})
        self.model.side_effect = ReaderError("模拟错误")
        self.send("failure")
        self.assertEqual(self.settle()["jobs"][0]["status"], "error")
        self.assertEqual(self.w.action(request)["jobs"], [])

    def test_whole_permission_is_not_inherited_by_followups(self):
        self.model.return_value = {"answer": "已读原文"}
        self.send(message="请概括", scope="document", selection=None)
        self.settle()
        self.send("again", message="为什么", answerId="test", answerQuote="已读")
        self.settle()
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertNotIn("document", payload)
        self.assertNotIn("ABC", str(payload))
        self.assertEqual(payload["answerExcerpt"], "已读")
        with self.assertRaises(ReaderError):
            self.send("rewrite", answerId="again")

    def test_independent_previews_can_be_confirmed_out_of_order(self):
        self.w.action({"action": "policy", "policy": "always"})
        self.model.return_value = suggestion("DEF")
        self.send()
        self.settle()
        self.model.return_value = suggestion("LONGER")
        self.send("left", selection=dict(start=2, end=5, text="ABC"))
        self.assertEqual(len(self.settle()["jobs"]), 2)
        for job in ("left", "test"):
            self.w.action({"action": "confirm", "job": job})
        self.assertEqual(self.a.read_text(encoding="utf-8"), "🧪 LONGER 与 DEF")

    def test_nearby_cannot_modify_only_the_two_margins(self):
        self.w.action({"action": "policy", "policy": "never"})
        self.model.return_value = suggestion("前 ABC 后", "nearby")
        self.send(selection=dict(start=2, end=5, text="ABC"))
        self.assertEqual(self.settle()["jobs"][0]["status"], "error")
        self.assertEqual(self.w.get(self.first).version, 0)

    def test_duplicate_names_and_ids_do_not_alias(self):
        other = self.home / self.a.name
        other.write_text("another document", encoding="utf-8")
        self.w.open_file(other)
        names = [d["name"] for d in self.w.view()["documents"]]
        self.assertEqual(len(set(names)), 3)
        self.send(message="提问")
        self.settle()
        self.w.close()
        self.w = ManualCodexWorkspace([other], self.home)
        self.addCleanup(self.w.close)
        self.first = next(iter(self.w.docs))
        with self.assertRaises(ReaderError):
            self.send(selection=dict(start=0, end=7, text="another"))
        self.assertEqual(self.w.get(self.first).version, 0)

    def test_chat_failure_does_not_reapply_a_saved_revision(self):
        import sqlite3

        self.w.action({"action": "policy", "policy": "always"})
        self.send()
        self.settle()
        with closing(sqlite3.connect(self.w.log)) as db, db:
            db.execute(
                "CREATE TRIGGER fail BEFORE INSERT ON messages BEGIN SELECT RAISE(ABORT, 'failure'); END"
            )
        state = self.w.action({"action": "confirm", "job": "test"})
        self.assertIn("warning", state["chat"][0])
        self.assertFalse(state["jobs"])
        self.assertEqual(self.w.get(self.first).version, 1)
        with self.assertRaises(ReaderError):
            self.w.action({"action": "confirm", "job": "test"})

    def test_launch(self):
        self.assertTrue(parse_args(["sample.md", "sample.html"]).workspace)
        self.assertTrue(parse_args(["--workspace"]).workspace)
        self.assertFalse(parse_args(["--demo"]).workspace)
        with patch("workspace.choose_files", return_value=[self.a]):
            self.assertEqual(len(self.w.action({"action": "open"})["documents"]), 2)

    def test_question_viewport_and_explicit_reference(self):
        self.send(
            message="问题一", scope="visible", selection=None, visible="only this"
        )
        state = self.settle()
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertEqual(payload["context"], "only this")
        self.assertNotIn("private", str(payload))
        self.assertNotIn("ABC", str(payload))
        self.assertEqual(state["documents"][0]["version"], 0)
        self.send(
            "next", message="问题二", refs=[{"documentId": self.second, "version": 0}]
        )
        state = self.settle()
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertEqual(
            payload["references"], [{"name": self.b.name, "text": "<p>private</p>"}]
        )
        self.assertEqual(payload["selected"], "ABC")
        self.assertEqual(payload["allowed"], [])
        self.assertEqual(len(state["chat"]), 2)
        self.assertEqual(self.b.read_text(encoding="utf-8"), "<p>private</p>")

    def test_local_chat_edits_are_not_agent_or_document_edits(self):
        self.model.return_value = {"answer": "original answer"}
        self.send(message="original question")
        entry = self.settle()["chat"][0]
        req = dict(
            action="editMessage",
            documentId=self.first,
            opened=self.w.opened[self.first],
            messageId=entry["id"],
            role="assistant",
            revision=0,
            text="**revised** answer",
        )
        for change in [
            dict(documentId=self.second, opened=self.w.opened[self.second]),
            dict(messageId="fake"),
            dict(role="system"),
            dict(text=""),
            dict(revision=True),
            dict(opened=0),
            dict(revision=1),
        ]:
            with self.subTest(change=change), self.assertRaises(ReaderError):
                self.w.action(dict(req, **change))
        self.w.action(req)
        self.w.action(dict(req, role="user", text="revised question"))
        with self.assertRaises(ReaderError):
            self.w.action(req)
        self.w.close()
        self.open()
        self.assertEqual(self.model.call_count, 1)
        state = self.w.view()
        self.assertEqual(state["documents"][0]["version"], 0)
        self.assertEqual(state["chat"][0]["instruction"], "revised question")
        self.assertEqual(state["chat"][0]["answer"], "**revised** answer")
        self.assertEqual(self.w.chat["test"]["answer"], "original answer")
        self.assertEqual(self.w.chat["test"]["instruction"], "original question")
        self.send("next", message="Why?", answerId="test", answerQuote="revised")
        self.settle()
        context = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertEqual(context["parentAnswer"], "**revised** answer")
        self.assertEqual(context["priorQuestion"], "revised question")
        restored = self.w.action(dict(req, revision=1, text=None))
        self.assertEqual(restored["chat"][0]["answer"], "original answer")
        self.assertEqual(
            restored["chat"][0]["messageEdits"]["assistant"],
            dict(edited=False, revision=2),
        )
        self.assertEqual(self.a.read_text(encoding="utf-8"), "🧪 ABC 与 ABC")
        with self.assertRaises(ReaderError):
            self.w.action(req)

    def test_shared_answer_selection_writes_only_original(self):
        self.model.return_value = {"answer": "DEF GHI"}
        self.send(message="推荐改法？")
        self.settle()
        self.send(
            "other",
            message="为什么？",
            documentId=self.second,
            selection=dict(start=3, end=10, text="private"),
        )
        self.settle()
        self.send("follow", message="换一种说法", answerId="test", answerQuote="GHI")
        state = self.settle()
        self.assertEqual(len(state["chat"]), 3)
        self.assertNotIn("private", self.model.call_args.args[0])
        replace = dict(action="replace", job="use", answerId="follow", text="GHI")
        with self.assertRaises(ReaderError):
            self.w.action(dict(replace, documentId=self.second))
        self.w.action(dict(replace, documentId=self.first))
        self.assertEqual(self.a.read_text(encoding="utf-8"), "🧪 ABC 与 GHI")
        self.assertEqual(self.b.read_text(encoding="utf-8"), "<p>private</p>")
        self.assertEqual(self.model.call_count, 3)
        self.w.close()
        self.open()
        self.assertEqual(len(self.w.view()["chat"]), 4)
        self.assertEqual(self.w.get(self.first).version, 1)
        self.assertIsNone(self.w.view()["chat"][0]["target"])
        self.w.action(dict(action="restore", documentId=self.first, base=1, version=0))
        self.assertEqual(self.a.read_text(encoding="utf-8"), "🧪 ABC 与 ABC")

    def test_selection_auto_whole_review_and_discard(self):
        self.send()
        state = self.settle()
        self.assertEqual(state["documents"][0]["text"], "🧪 ABC 与 DEF")
        self.assertEqual(self.a.read_text(encoding="utf-8"), "🧪 ABC 与 DEF")
        self.model.return_value = suggestion("全文", "document")
        self.send("whole", scope="document", selection=None, base=1)
        state = self.settle()
        self.assertEqual(state["jobs"][0]["preview"]["scope"], "document")
        self.assertEqual(self.a.read_text(encoding="utf-8"), "🧪 ABC 与 DEF")
        self.w.action({"action": "discard", "job": "whole"})
        with self.assertRaises(ReaderError):
            self.w.action({"action": "confirm", "job": "whole"})
        self.assertEqual(self.w.get(self.first).version, 1)

    def test_nearby_approval_and_policy_persists(self):
        self.model.return_value = suggestion("🧪 ABC 和 DEF", "nearby")
        self.send()
        state = self.settle()
        self.assertEqual(state["jobs"][0]["status"], "preview")
        self.assertEqual(self.w.get(self.first).version, 0)
        self.w.action({"action": "confirm", "job": "test"})
        self.assertEqual(self.a.read_text(encoding="utf-8"), "🧪 ABC 和 DEF")
        self.w.action({"action": "policy", "policy": "never"})
        self.w.close()
        self.open()
        self.model.return_value = suggestion("全篇重写", "document")
        self.send("whole", base=1, scope="document", selection=None)
        self.assertEqual(self.settle()["policy"], "never")
        self.assertEqual(self.a.read_text(encoding="utf-8"), "全篇重写")

    def test_policy_cannot_authorize_unknown_targets(self):
        self.w.action({"action": "policy", "policy": "never"})
        for i, scope in enumerate(("document", self.second, "../../other.md")):
            self.model.return_value = suggestion("bad", scope)
            self.send(str(i))
            state = self.settle()
            self.assertEqual(state["jobs"][-1]["status"], "error")
        self.assertEqual(self.w.get(self.first).version, 0)
        self.assertEqual(self.w.get(self.second).version, 0)
        with self.assertRaises(ReaderError):
            self.send("empty", scope="visible", selection=None, visible="visible")
        with self.assertRaises(ReaderError):
            self.send("unmapped", selection={"text": "ABC"})

    def test_external_change_blocks_confirm(self):
        self.w.action({"action": "policy", "policy": "always"})
        self.send()
        self.assertEqual(self.settle()["jobs"][0]["status"], "preview")
        self.a.write_text("外部编辑", encoding="utf-8")
        with self.assertRaises(ReaderError):
            self.w.action({"action": "confirm", "job": "test"})
        self.assertEqual(self.a.read_text(encoding="utf-8"), "外部编辑")

    def test_async_remap_and_overlap(self):
        gate = threading.Event()

        def respond(prompt, revision, learn, **options):
            if "slow" in prompt:
                gate.wait(5)
                return suggestion("DEF")
            return suggestion("XYZXYZ")

        self.model.side_effect = respond
        self.send("slow", message="Revise: slow")
        try:
            with self.assertRaises(ReaderError):
                self.send("overlap")
            self.send("question", message="为什么")
            self.send("fast", selection=dict(start=2, end=5, text="ABC"))
            for _ in range(300):
                if len(self.w.view()["chat"]) == 2:
                    break
                time.sleep(0.01)
            self.assertEqual(self.a.read_text(encoding="utf-8"), "🧪 XYZXYZ 与 ABC")
        finally:
            gate.set()
        self.assertFalse(self.settle()["jobs"])
        self.assertEqual(self.a.read_text(encoding="utf-8"), "🧪 XYZXYZ 与 DEF")

    def test_html_preview_is_literal_manual_source_is_explicit(self):
        self.model.return_value = suggestion("<foo> &")
        self.send(
            documentId=self.second, selection=dict(start=3, end=10, text="private")
        )
        self.settle()
        self.assertEqual(self.b.read_text(encoding="utf-8"), "<p>&lt;foo&gt; &amp;</p>")
        self.w.action(
            dict(action="edit", base=1, documentId=self.second, text="<h1>新标题</h1>")
        )
        self.assertEqual(self.b.read_text(encoding="utf-8"), "<h1>新标题</h1>")
        with self.assertRaises(ReaderError):
            self.w.action(
                dict(action="edit", base=1, documentId=self.second, text="stale")
            )
