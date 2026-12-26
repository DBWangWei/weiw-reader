"""Exercise the actual queue, validation and journal without a network or Codex account."""

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from document import ROOT, load_document
from errors import ReaderError
from ranges import RangeConflict
from reader import Reader
from templates import DEFAULTS, Templates


def span(key="a", start=0, end=3):
    return dict(id=key, start=start, end=end)


def send(job, msg="Revise: 把选中的 ABC 改为 DEF", parts=None, **kwargs):
    return dict(
        action="send",
        job=job,
        message=msg,
        page=1,
        base=0,
        parts=[span()] if parts is None else parts,
        **kwargs,
    )


def draft(**updates):
    return {
        "answer": "答复",
        "edits": [{"id": k, "text": v} for k, v in updates.items()],
    }


class Workbench(unittest.TestCase):
    def setUp(self):
        provider = patch("model_catalog.default_model", return_value="codex")
        provider.start()
        self.addCleanup(provider.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.source = self.directory / "slides.json"
        self.info = {
            key: dict(page=page, label="讲稿", group=group, text=text)
            for key, page, group, text in [
                ("h", 1, "heading", "标题一"),
                ("i", 1, "heading", "标题二"),
                ("a", 1, "speech", "ABC 与 ABC"),
                ("b", 1, "speech", "相邻段"),
                ("c", 2, "speech", "ABC 和 ABCD"),
            ]
        }
        self.source.write_text(json.dumps(self.info), encoding="utf-8")
        self.reader = Reader(self.source, self.directory)
        self.addCleanup(self.reader.close)
        mock = patch("codex_client.run_codex", return_value=draft(a="DEF 与 ABC"))
        self.model = mock.start()
        self.addCleanup(mock.stop)

    def settle(self):
        limit = time.monotonic() + 4
        while time.monotonic() < limit:
            state = self.reader.view()
            if all(j["status"] == "error" for j in state["jobs"]):
                return state
            time.sleep(0.01)
        self.fail("worker did not complete")

    def test_all_slides_refused_before_model_and_learning(self):
        for i, text in enumerate(
            [
                "'ABC' should be translated into 'DEF' in all slides.",
                "把所有页的 ABC 都改成 DEF",
                "将每一张幻灯片中的 ABC 统一译为 DEF",
                "请把每一个页面里的 ABC 都改为 DEF",
                "请同时修订第 2 页",
                "全文统一替换",
                "Replace every occurrence of ABC in the entire deck",
            ]
        ):
            with self.subTest(text=text), self.assertRaisesRegex(ReaderError, "跨页"):
                self.reader.action(send(str(i), "Revise: " + text))
        self.model.assert_not_called()
        state = self.reader.view()
        self.assertEqual((state["version"], state["jobs"], state["chat"]), (0, [], []))
        self.assertEqual(state["preferences"]["items"], [])
        self.assertEqual(state["preferences"]["pending"], [])

    def test_question_does_not_apply_proposals(self):
        self.reader.action(send("q", "把所有页的 ABC 统一译为 DEF 合适吗？"))
        state = self.settle()
        self.assertEqual(state["version"], 0)
        self.assertEqual(state["preferences"]["items"], [])
        self.assertEqual(state["preferences"]["pending"], [])
        self.assertFalse(self.model.call_args.args[1])
        self.assertEqual(len(state["chat"]), 1)

    def test_outside_page_rejects_even_the_valid_half(self):
        self.model.return_value = draft(a="DEF 与 ABC", b="修订", c="不准写入")
        self.reader.action(send("x"))
        state = self.settle()
        self.assertIn("超出", state["jobs"][0]["error"])
        self.assertEqual(state["version"], 0)
        self.assertEqual(state["blocks"]["a"], "ABC 与 ABC")

    def test_wrong_occurrence_is_rejected(self):
        self.model.return_value = draft(a="ABC 与 DEF")
        self.reader.action(send("wrong"))
        state = self.settle()
        self.assertIn("位置", state["jobs"][0]["error"])
        self.assertEqual(state["version"], 0)

    def test_adjacent_change_commits_and_undoes_together(self):
        self.model.return_value = draft(a="DEF 与 ABC", b="衔接句")
        self.reader.action(send("a"))
        state = self.settle()
        self.assertEqual(len(state["history"][-1]["changes"]), 2)
        self.assertEqual(state["blocks"]["c"], "ABC 和 ABCD")
        self.assertEqual(load_document(self.reader.output)["a"]["text"], "DEF 与 ABC")
        self.assertEqual(load_document(self.source), self.info)
        content = self.reader.output.read_text(encoding="utf-8")
        self.assertNotIn(self.reader.token, content)
        self.assertNotIn("ABC 与 ABC", content)
        self.assertEqual(
            self.reader.action(dict(action="undo", base=1))["blocks"],
            {k: v["text"] for k, v in self.info.items()},
        )

    def test_async_question_and_disjoint_revision_during_lock(self):
        started = threading.Event()
        release = threading.Event()

        def reply(prompt, revision, learn):
            if not revision:
                return {"answer": "按原文解释"}
            if "慢任务" in prompt:
                started.set()
                if not release.wait(5):
                    raise RuntimeError("timeout")
                return draft(a="DEF 与 ABC")
            return draft(a="ABC 与 GHI")

        self.model.side_effect = reply
        try:
            self.reader.action(send("slow", "Revise: 慢任务"))
            self.assertTrue(started.wait(2))
            with self.assertRaisesRegex(ReaderError, "重叠"):
                self.reader.action(send("conflict"))
            self.reader.action(send("q", "这里有几处？"))
            self.reader.action(send("quick", parts=[span(start=6, end=9)]))
            for _ in range(200):
                state = self.reader.view()
                if len(state["chat"]) == 2:
                    break
                time.sleep(0.01)
            self.assertEqual(len(state["chat"]), 2)
            self.assertEqual(state["blocks"]["a"], "ABC 与 GHI")
        finally:
            release.set()
        done = self.settle()
        self.assertEqual(done["blocks"]["a"], "DEF 与 GHI")
        self.assertEqual(done["version"], 2)
        self.assertEqual(
            self.reader.action(dict(action="undo", base=2))["blocks"]["a"], "ABC 与 GHI"
        )

    def test_answer_selection_whole_draft_and_stale_target(self):
        self.model.return_value = {"answer": "DEF GHI"}
        self.reader.action(send("q", "如何解释？"))
        self.settle()
        follow = send(
            "q2",
            "再说具体些",
            [],
            answerRef=dict(index=0, start=4, end=7),
            selectedAnswer="GHI",
        )
        self.reader.action(follow)
        state = self.settle()
        self.assertEqual(state["chat"][1]["sourceText"], "ABC")
        self.assertIn("followup", state["chat"][1]["request"]["templates"])
        result = self.reader.action({**follow, "action": "replace", "job": "use"})
        self.assertEqual(result["blocks"]["a"], "GHI 与 ABC")
        whole = dict(
            action="replace",
            base=1,
            job="whole",
            answerRef=dict(index=1, start=0, end=7),
            selectedAnswer="DEF GHI",
            replacementText="edited",
        )
        with self.assertRaises(RangeConflict):
            self.reader.action(whole)
        self.reader.action(dict(action="undo", base=1))
        result = self.reader.action({**whole, "base": 2})
        self.assertEqual(result["blocks"]["a"], "edited 与 ABC")
        self.assertEqual(result["chat"][1]["answer"], "DEF GHI")
        self.assertEqual(self.model.call_count, 2)

    def test_direct_replace_cannot_empty_second_title(self):
        self.model.return_value = {"answer": "标题"}
        self.reader.action(send("q", "改标题", parts=[span("h"), span("i")]))
        self.settle()
        with self.assertRaisesRegex(ReaderError, "标题"):
            self.reader.action(
                dict(
                    action="replace",
                    base=0,
                    job="h",
                    answerRef=dict(index=0, start=0, end=2),
                    selectedAnswer="标题",
                )
            )
        self.assertEqual(self.reader.view()["version"], 0)

    def test_chat_edits_stay_out_of_history_and_references_use_visible_answer(self):
        self.reader.action(send("rev"))
        state = self.settle()
        edit = dict(action="editMessage", index=0, revision=0)
        self.reader.action(dict(edit, role="user", text="整理后的问题"))
        visible = self.reader.action(dict(edit, role="assistant", text="编辑后的说明"))
        self.assertEqual(visible["version"], 1)
        self.assertEqual(visible["history"], state["history"])
        self.assertEqual(visible["chat"][0]["request"]["message"], "整理后的问题")
        self.assertEqual(self.reader.journal.state()["chat"][0]["answer"], "答复")
        self.assertNotIn("整理后的问题", self.reader.output.read_text(encoding="utf-8"))
        self.assertEqual(self.model.call_count, 1)
        self.reader.close()
        reader = Reader(self.source, self.directory)
        self.addCleanup(reader.close)
        self.assertEqual(reader.view()["chat"][0]["answer"], "编辑后的说明")
        self.assertEqual(reader.action(dict(action="undo", base=1))["version"], 2)
        follow = dict(
            action="replace",
            base=2,
            job="reuse",
            answerRef=dict(index=0, start=4, end=6),
            selectedAnswer="说明",
        )
        with self.assertRaises(ReaderError):
            reader.action(follow)
        follow["answerRef"]["revision"] = 1
        applied = reader.action(follow)
        self.assertEqual(applied["blocks"]["a"], "说明 与 ABC")
        restored = reader.action(dict(edit, role="assistant", text=None, revision=1))
        self.assertEqual(restored["chat"][0]["answer"], "答复")
        self.assertEqual(restored["version"], 3)
        self.assertEqual(restored["blocks"], applied["blocks"])
        for wrong in (
            dict(index=1),
            dict(index=False),
            dict(index=-1),
            dict(revision=0),
        ):
            with self.assertRaises(ReaderError):
                reader.action({**edit, "role": "assistant", "text": "旧版", **wrong})

    def test_followup_uses_only_explicitly_cited_chat_edit(self):
        self.model.return_value = {"answer": "原答复"}
        for i, text in enumerate(["私下的备注", "回答乙"]):
            self.reader.action(send("question" + str(i), "为什么？"))
            self.settle()
            self.reader.action(
                dict(
                    action="editMessage",
                    index=i,
                    role="assistant",
                    text=text,
                    revision=0,
                )
            )
        self.reader.action(
            send(
                "follow",
                "请解释。",
                [],
                answerRef=dict(index=1, revision=1, start=0, end=3),
                selectedAnswer="回答乙",
            )
        )
        self.settle()
        prompt = self.model.call_args.args[0]
        self.assertIn("回答乙", prompt)
        self.assertNotIn("私下的备注", prompt)

    def test_old_question_rebased_or_labeled(self):
        self.model.return_value = draft(a="longer 与 ABC")
        self.reader.action(send("lengthen"))
        self.settle()
        self.reader.action(send("q1", "第二个词是什么意思？", [span(start=6, end=9)]))
        self.settle()
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertEqual(payload["selected"], [span(start=9, end=12)])
        self.reader.action(send("q2", "第一个词是什么意思？"))
        self.settle()
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertEqual(payload["selected"], [])
        self.assertEqual(payload["quote"], "ABC")
        self.assertTrue(payload["historicalQuote"])

    def test_no_automatic_replay_after_preferences_removed(self):
        self.model.return_value = {"answer": "好的"}
        self.reader.action(send("q", "以后请用英文回答。"))
        self.assertTrue(self.settle()["preferences"]["items"])
        self.reader.close()
        (self.directory / "preferences.json").unlink()
        new = Reader(self.source, self.directory)
        self.addCleanup(new.close)
        self.assertEqual(new.view()["preferences"]["items"], [])
        self.assertEqual(len(new.view()["chat"]), 1)

    def test_template_edit_reset_scope_and_stale_write(self):
        store = self.reader.templates
        original = next(e for e in store.entries() if e["name"] == "question")
        req = dict(
            action="template",
            name="question",
            rev=original["rev"],
            text="MY TEST TEMPLATE </script>",
        )
        updated = self.reader.action(req)
        self.assertTrue(updated["custom"])
        self.assertNotIn(b"MY TEST TEMPLATE </script>", self.reader.prompt_editor())
        with self.assertRaisesRegex(ReaderError, "别处"):
            self.reader.action(req)
        self.reader.action(send("q", "解释一下"))
        self.settle()
        self.assertIn(req["text"], self.model.call_args.args[0])
        self.assertNotIn(req["text"], store.capture("revision", False, True)[0])
        self.assertNotIn(
            "preference_extraction", store.capture("question", False, False)[1]
        )
        self.assertEqual(
            self.reader.action({**req, "rev": updated["rev"], "reset": True}), original
        )
        with self.assertRaises(ReaderError):
            store.edit({**req, "name": "../reader"})
        with self.assertRaises(ReaderError):
            Templates(DEFAULTS)

    def test_queued_job_keeps_template_from_submit_time(self):
        # Capture the queued callback, edit the template, then let the worker start.
        with patch.object(self.reader.pool, "submit") as submit:
            self.reader.action(send("frozen", "为什么？"))
        worker, *args = submit.call_args.args
        before = next(
            e for e in self.reader.templates.entries() if e["name"] == "question"
        )
        self.reader.action(
            dict(
                action="template",
                name="question",
                rev=before["rev"],
                text="UPDATED_TEMPLATE",
            )
        )
        worker(*args)
        self.assertNotIn("UPDATED_TEMPLATE", self.model.call_args.args[0])
        request = self.reader.view()["chat"][0]["request"]
        self.assertEqual(request["templates"]["question"], before["rev"])
        self.reader.action(send("fresh", "另一个问题"))
        self.settle()
        self.assertIn("UPDATED_TEMPLATE", self.model.call_args.args[0])

    def test_adjacent_edit_conflict_rolls_back_entire_proposal(self):
        with patch.object(self.reader.pool, "submit") as submit:
            self.reader.action(send("primary"))
            first, *args = submit.call_args.args
            self.reader.action(send("nearby", parts=[span("b")]))
            second, *other_args = submit.call_args.args
        self.model.return_value = draft(a="DEF 与 ABC", b="衔接句")
        first(*args)
        state = self.reader.view()
        self.assertEqual(state["version"], 0)
        self.assertEqual(state["jobs"][0]["status"], "error")
        self.model.return_value = draft(b="新段落")
        second(*other_args)
        self.assertEqual(self.reader.view()["blocks"]["a"], "ABC 与 ABC")
        self.assertEqual(self.reader.view()["blocks"]["b"], "新段落")

    def test_reject_foreign_canvas_before_dispatch(self):
        snapshot = self.reader.view()
        self.assertEqual(snapshot["documentId"], self.reader.doc_id)
        with self.assertRaisesRegex(ReaderError, "另一份文档"):
            self.reader.action(dict(send("other-doc"), documentId="foreign"))
        self.assertEqual(self.reader.view(), snapshot)
        self.model.assert_not_called()
        self.reader.action(dict(send("our-doc"), documentId=snapshot["documentId"]))
        self.assertEqual(self.settle()["blocks"]["a"], "DEF 与 ABC")

    def test_locked_source_and_separate_paths(self):
        with self.assertRaises(ReaderError):
            Reader(self.source, self.directory)
        other = self.directory / "different.json"
        other.write_bytes(self.source.read_bytes())
        reader = Reader(other, self.directory)
        self.addCleanup(reader.close)
        self.assertNotEqual(self.reader.output, reader.output)

    def test_untrusted_legacy_html_only_imports_text(self):
        path = self.directory / "input.html"
        path.write_text(
            '<script>window.hijack()</script><script type="application/json" id="readerBlocks">'
            + json.dumps(self.info)
            + '</script><script type="application/json" id="localSnapshot">'
            + json.dumps(
                {"blocks": {"a": "<img src=x> {{PANEL}}"}, "token": "PRIVATE_DATA"}
            )
            + "</script>"
        )
        reader = Reader(path, self.directory)
        self.addCleanup(reader.close)
        content = reader.output.read_text(encoding="utf-8")
        self.assertNotIn("window.hijack()", content)
        self.assertNotIn("<img src=x>", content)
        self.assertNotIn("PRIVATE_DATA", content)
        self.assertEqual(
            load_document(reader.output)["a"]["text"], "<img src=x> {{PANEL}}"
        )
        self.assertTrue(load_document(ROOT / "examples" / "demo.json"))
