"""Workspace permissions must hold even when a model ignores the proposed schema."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from errors import ReaderError
from tests.codex_workspace import ManualCodexWorkspace


class AskActTests(unittest.TestCase):
    original = "🧪 ABC 和 ABC"
    selection = dict(start=8, end=11, text="ABC")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.path = root / "简报.md"
        self.path.write_text(self.original, encoding="utf-8")
        self.html = root / "引用.html"
        self.html.write_text('<p title="private">ABC</p>', encoding="utf-8")
        for mock in (
            patch("sandbox_runner.backend", return_value="test"),
            patch("codex_client._environment", return_value={}),
            patch("codex_client._command", return_value=["codex"]),
            patch("codex_client._launch", self.launch),
        ):
            mock.start()
            self.addCleanup(mock.stop)
        self.w = ManualCodexWorkspace([self.path, self.html], root / "state")
        self.addCleanup(self.w.close)
        self.sequence = 0

    def launch(self, args, tmp, env, prompt):
        self.payload = json.loads(prompt.splitlines()[-1])
        self.schema = json.loads((Path(tmp) / "reply.json").read_text(encoding="utf-8"))
        (Path(tmp) / "last.json").write_text(json.dumps(self.reply), encoding="utf-8")
        return 0, b""

    def doc(self):
        return self.w.view()["documents"][0]

    def configure(self, *, python=False):
        doc = self.doc()
        self.w.action(
            dict(
                action="agentSettings",
                documentId=doc["documentId"],
                opened=doc["opened"],
                revision=doc["agent"]["revision"],
                python=python,
                bash=False,
                session=False,
                autoMarks=True,
            )
        )

    def send(self, op=None, *, text="", color="", query="", extra=None, **overrides):
        doc = self.doc()
        self.sequence += 1
        job = str(self.sequence)
        data = dict(
            action="send",
            mode="act",
            documentId=doc["documentId"],
            base=doc["version"],
            opened=doc["opened"],
            view="preview",
            message="按要求处理",
            job=job,
            scope="selection",
        )
        if (
            overrides.get("mode", "act") == "act"
            and "writeAccess" not in overrides
            and overrides.get("scope", "selection") == "selection"
        ):
            data["writeAccess"] = "edit"
        data.update(overrides)
        if data["scope"] == "selection":
            data.setdefault("selection", self.selection)
        self.reply = dict(answer="建议")
        if op is not None:
            self.reply["canvasAction"] = dict(
                op=op, text=text, color=color, query=query
            )
        self.reply.update(extra or {})
        self.w.action(data)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = self.w.view()
            item = next(j for j in state["jobs"] + state["chat"] if j["id"] == job)
            if item["status"] not in ("running", "queued"):
                return item
            time.sleep(0.01)
        self.fail("Agent did not finish")

    def assert_unchanged(self):
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)
        self.assertEqual(self.doc()["version"], 0)
        self.assertFalse(self.doc()["annotations"]["items"])

    def test_explicit_ask_remains_read_only_with_prefix_and_spurious_actions(self):
        self.configure()
        self.w.action(dict(action="policy", policy="never"))
        question = self.send(
            "highlight",
            color="red",
            mode="ask",
            message="Revise: 这个指令是什么意思？",
            extra=dict(edits=[dict(id="selection", text="不应写入")]),
        )
        self.assertNotIn("canvasAction", self.schema["properties"])
        self.assertNotIn("edits", self.schema["properties"])
        self.assertFalse(self.payload.get("canvasActions"))
        self.assertEqual(question["kind"], "question")
        self.assertEqual(question["status"], "done", question)
        self.assertFalse(question.get("suggestion"))
        self.assert_unchanged()

    def test_visible_scope_still_allows_navigation_and_downgrades_edit(self):
        item = self.send(
            "find", query="ABC", scope="visible", visible="ABC", writeAccess="edit"
        )
        self.assertEqual(item["status"], "done", item)
        self.assertEqual(item["suggestion"], dict(op="find", query="ABC"))
        self.assertEqual(self.payload["writeAccess"], "view")
        self.assertEqual(self.payload["context"], "ABC")
        self.assertNotIn("🧪", str(self.payload))
        self.assertEqual(
            set(self.payload["canvasActions"]),
            {"none", "find", "makeVisible"},
        )
        self.assert_unchanged()

    def test_display_actions_follow_view_and_existing_masks(self):
        for view, state, expected in (
            ("source", "overlap", set()),
            ("preview", "empty", {"hide"}),
            ("preview", "elsewhere", {"hide", "revealNext"}),
            ("preview", "overlap", {"show", "revealNext"}),
        ):
            with self.subTest(view=view, state=state):
                item = self.send("none", view=view, maskState=state, writeAccess="view")
                self.assertEqual(item["status"], "done", item)
                self.assertEqual(
                    set(self.payload["canvasActions"]),
                    expected | {"none", "find", "makeVisible"},
                )
        self.assert_unchanged()

    def test_ambiguous_delete_or_empty_revision_does_nothing(self):
        for op, args in (
            ("delete", {"query": "elsewhere"}),
            ("replace", {}),
            ("delete", {"text": "DEF"}),
        ):
            item = self.send(op, **args)
            self.assertEqual(item["status"], "error")
        with self.assertRaises(ReaderError):
            self.send("delete", message="Revise:   ")
        self.assert_unchanged()

    def test_act_on_answer_cannot_inherit_html_source_privileges_in_preview(self):
        doc = self.w.view()["documents"][1]
        start = doc["text"].index("ABC")
        fields = dict(documentId=doc["documentId"], opened=doc["opened"])
        original = self.send(
            mode="ask",
            view="source",
            selection=dict(start=start, end=start + 3, text="ABC"),
            **fields,
        )
        with self.assertRaisesRegex(ReaderError, "原始视图"):
            self.send(
                "replace",
                text="<b>DEF</b>",
                view="preview",
                answerId=original["id"],
                **fields,
            )
        self.assertEqual(self.html.read_text(encoding="utf-8"), doc["text"])

    def test_invalid_mode_or_access_never_falls_back_to_edit(self):
        for fields in ({"mode": "other"}, {"writeAccess": "anything"}):
            with (
                self.subTest(fields=fields),
                self.assertRaises((ReaderError, ValueError)),
            ):
                self.send("replace", text="DEF", **fields)
        self.assert_unchanged()

    def test_model_picks_single_replacement_without_a_revision_prefix(self):
        item = self.send("replace", text="DEF", message="把选中部分改成 DEF")
        self.assertEqual(item["status"], "done", item)
        self.assertIn("canvasAction", self.schema["required"])
        self.assertNotIn("edits", self.schema["properties"])
        action_schema = self.schema["properties"]["canvasAction"]
        self.assertEqual(
            action_schema["properties"]["op"]["enum"], self.payload["canvasActions"]
        )
        self.assertIn("replace", self.payload["canvasActions"])
        self.assertIn("highlight", self.payload["canvasActions"])
        self.assertNotIn("rewriteDocument", self.payload["canvasActions"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), "🧪 ABC 和 DEF")

    def test_extra_edit_cannot_be_smuggled_with_a_valid_operation(self):
        item = self.send(
            "replace",
            text="DEF",
            extra=dict(edits=[dict(id="document", text="越权")]),
        )
        self.assertEqual(item["status"], "error", item)
        self.assert_unchanged()

    def test_always_review_and_ask_while_an_edit_is_pending(self):
        self.w.action(dict(action="policy", policy="always"))
        item = self.send("replace", text="待核对")
        self.assertEqual(item["status"], "preview", item)
        self.assertEqual(item["preview"]["before"], "ABC")
        self.assertEqual(self.send(mode="ask")["status"], "done")
        self.assert_unchanged()
        self.w.action(dict(action="confirm", job=item["id"]))
        self.assertEqual(self.path.read_text(encoding="utf-8"), "🧪 ABC 和 待核对")

    def test_whole_read_does_not_grant_write_by_default(self):
        item = self.send("rewriteDocument", text="改", scope="document")
        self.assertEqual(item["status"], "error")
        self.assertEqual(self.payload["writeAccess"], "view")
        self.assert_unchanged()

    def test_default_review_applies_to_nearby_and_document_writes(self):
        nearby = self.send("rewriteNearby", text="🧪 ABC 与 DEF")
        self.assertEqual(nearby["preview"]["scope"], "nearby")
        self.assert_unchanged()
        self.w.action(dict(action="discard", job=nearby["id"]))
        whole = self.send(
            "rewriteDocument", scope="document", writeAccess="edit", text="全文"
        )
        self.assertEqual(whole["preview"]["scope"], "document")
        self.assert_unchanged()
        self.w.action(dict(action="confirm", job=whole["id"]))
        self.assertEqual(self.path.read_text(encoding="utf-8"), "全文")

    def test_preview_escapes_html_and_does_not_offer_neighbour_writes(self):
        doc = self.w.view()["documents"][1]
        start = doc["text"].index("ABC")
        item = self.send(
            "replace",
            text="<i> &",
            documentId=doc["documentId"],
            opened=doc["opened"],
            selection=dict(start=start, end=start + 3, text="ABC"),
        )
        self.assertEqual(item["status"], "done", item)
        self.assertNotIn("rewriteNearby", self.payload["canvasActions"])
        self.assertNotIn("private", str(self.payload))
        self.assertEqual(
            self.html.read_text(encoding="utf-8"),
            '<p title="private">&lt;i&gt; &amp;</p>',
        )
        self.assert_unchanged()

    def test_never_confirm_does_not_expand_access_or_read_scope(self):
        self.configure()
        self.w.action(dict(action="policy", policy="never"))
        for op, fields in (
            ("replace", dict(text="X", writeAccess="annotate")),
            ("highlight", dict(color="red", writeAccess="view")),
            ("rewriteDocument", dict(text="X")),
            (
                "rewriteDocument",
                dict(text="X", scope="document", writeAccess="annotate"),
            ),
            ("delete", dict(scope="visible", visible="ABC")),
        ):
            with self.subTest(op=op, fields=fields):
                item = self.send(op, **fields)
                self.assertNotIn(op, self.payload["canvasActions"])
                self.assertEqual(item["status"], "error", item)
                self.assert_unchanged()

    def test_auto_mark_in_annotate_only_mode_does_not_edit_body(self):
        self.configure()
        item = self.send("highlight", color="green", writeAccess="annotate")
        self.assertTrue(item["adopted"])
        (mark,) = self.doc()["annotations"]["items"]
        self.assertEqual((mark["start"], mark["end"], mark["color"]), (8, 11, "green"))
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.original)

    def program(self, records=(), *, updated=None, **fields):
        # Exercise real tool output checks without executing code on the test machine.
        with patch("sandbox_runner.Sandbox") as sandbox:
            box = sandbox.return_value.__enter__.return_value
            box.run.return_value = dict(status=0, stdout="", stderr="")

            def read(name, limit):
                if name == "source.txt":
                    if updated is not None:
                        return updated
                    return sandbox.call_args.args[0][name]
                self.assertEqual(name, "actions.jsonl")
                return "\n".join(json.dumps(record) for record in records)

            box.read.side_effect = read
            item = self.send(
                "none", extra=dict(tool=dict(name="python", code="pass")), **fields
            )
            return item, sandbox.call_args.args[0]["source.txt"]

    def test_tool_only_receives_visible_text_and_cannot_write_marks_there(self):
        self.configure(python=True)
        mark = dict(op="highlight", start=0, end=3, quote="ABC", color="red", note="")
        item, snapshot = self.program([mark], scope="visible", visible="ABC")
        self.assertEqual(snapshot, "ABC")
        self.assertNotIn("🧪", str(self.payload))
        self.assertEqual(item["status"], "error", item)
        self.assert_unchanged()

    def test_tool_selection_offsets_are_checked_and_rebased_as_one_transaction(self):
        self.configure(python=True)
        mark = dict(op="highlight", start=1, end=3, quote="BC", color="green", note="")
        invalid = dict(mark, start=8, end=11, quote="ABC")
        item, snapshot = self.program([mark, invalid], writeAccess="annotate")
        self.assertEqual(snapshot, "ABC")
        self.assertEqual(item["status"], "error", item)
        self.assert_unchanged()
        item, _ = self.program([mark], writeAccess="annotate")
        self.assertTrue(item["adopted"])
        (stored,) = self.doc()["annotations"]["items"]
        self.assertEqual(
            (stored["start"], stored["end"], stored["quote"]), (9, 11, "BC")
        )

    def test_whole_document_access_for_annotations_never_allows_tool_replacements(self):
        self.configure(python=True)
        change = dict(op="replace", start=8, end=11, quote="ABC", text="DEF")
        item, snapshot = self.program(
            [change], scope="document", writeAccess="annotate"
        )
        self.assertEqual(snapshot, self.original)
        self.assertEqual(item["status"], "error", item)
        self.assert_unchanged()

    def test_direct_sandbox_source_write_requires_whole_edit_and_review(self):
        self.configure(python=True)
        self.w.action(dict(action="policy", policy="never"))
        for fields in (
            dict(scope="document", writeAccess="annotate"),
            dict(scope="selection", writeAccess="edit"),
            dict(scope="document", mode="ask"),
        ):
            with self.subTest(fields=fields):
                denied, _ = self.program(updated="拒绝", **fields)
                self.assertEqual(denied["status"], "error", denied)
                self.assert_unchanged()
        pending, source = self.program(
            updated="改写", scope="document", writeAccess="edit"
        )
        self.assertEqual(source, self.original)
        self.assertEqual(pending["status"], "preview", pending)
        self.assertEqual(pending["preview"]["before"], self.original)
        self.assertEqual(pending["preview"]["after"], "改写")
        self.assert_unchanged()
        self.w.action(dict(action="confirm", job=pending["id"]))
        self.assertEqual(self.path.read_text(encoding="utf-8"), "改写")
