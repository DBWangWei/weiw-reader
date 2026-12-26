"""Learning has a separate, read-only model contract and an opt-in graph."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from errors import ReaderError
from workspace import Workspace


class TeachingTests(unittest.TestCase):
    def setUp(self):
        provider = patch("model_catalog.default_model", return_value="codex")
        provider.start()
        self.addCleanup(provider.stop)
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        data = Path(root.name)
        self.documents = [data / "one.md", data / "two.md"]
        for path in self.documents:
            path.write_text("private material", encoding="utf-8")
        self.w = Workspace(self.documents, data / "home")
        self.addCleanup(self.w.close)
        self.first, self.other = self.w.docs
        model = patch(
            "codex_client.run_codex", return_value={"answer": "你能给个反例吗？"}
        )
        self.model = model.start()
        self.addCleanup(model.stop)

    def turn(self, job="start", lesson="", stage="explain", key=None, **kwargs):
        key = key or self.first
        body = dict(
            action="send",
            job=job,
            mode="ask",
            message="讲解" + job,
            scope="visible",
            visible="当前片段",
            base=0,
            documentId=key,
            opened=self.w.opened[key],
            teach=dict(lesson=lesson, stage=stage),
        )
        self.w.action(dict(body, **kwargs))
        until = time.monotonic() + 5
        while time.monotonic() < until:
            view = self.w.view()
            if not view["jobs"]:
                return json.loads(self.model.call_args.args[0].splitlines()[-1])
            time.sleep(0.01)
        self.fail("unfinished turn")

    def test_restricted_even_when_tools_and_autoadoption_enabled(self):
        cfg = self.w.agents[self.first]
        cfg.update(
            session=True,
            web=True,
            python=True,
            bash=True,
            shared=True,
            pythonNetwork=True,
            bashNetwork=True,
            autoMarks=True,
        )
        self.model.return_value = {
            "answer": "不会执行",
            "connection": {"from": "A", "relation": "⇒", "to": "B"},
            "edits": [{"id": "selection", "text": "not allowed"}],
            "canvasAction": {"op": "replace", "text": "no"},
            "tool": {"name": "shared_write", "code": "no"},
        }
        payload = self.turn(
            message="Revise: 改写全部",
            scope="selection",
            selection=dict(start=0, end=7, text="private"),
        )
        self.assertTrue(self.model.call_args.kwargs["teaching"])
        self.assertIsNone(self.model.call_args.kwargs["session"])
        self.assertFalse(self.model.call_args.kwargs.get("web"))
        self.assertFalse(self.model.call_args.kwargs["tools"])
        self.assertFalse(self.model.call_args.kwargs["suggest"])
        self.assertFalse(self.model.call_args.args[2])
        self.assertTrue(cfg["session"] and cfg["shared"])
        self.assertEqual(payload["allowed"], [])
        doc = self.w.view()["documents"][0]
        self.assertEqual(doc["learning"]["edges"], [])
        self.assertEqual(doc["version"], 0)
        self.assertNotIn("suggestion", self.w.view()["chat"][0])
        self.assertEqual(self.documents[0].read_text(), "private material")

    def test_requires_same_document_lesson_and_explicit_ask(self):
        self.turn()
        invalid = [
            dict(mode="act"),
            dict(teach={"stage": "award", "lesson": ""}),
            dict(lesson="unknown"),
            dict(lesson="start", key=self.other),
            dict(opened=999),
            dict(writeAccess="edit"),
            dict(answerId="start"),
            dict(continueId="start"),
            dict(refs=[dict(documentId=self.other, version=0)]),
        ]
        for args in invalid:
            with self.subTest(args=args), self.assertRaises(ReaderError):
                self.turn("invalid", **args)
        self.assertEqual(self.model.call_count, 1)

    def test_bounded_turns_no_cross_file_or_topic_or_graph(self):
        self.turn(scope="document")
        self.turn("elsewhere", key=self.other, message="other secret")
        self.turn("unrelated", message="new lesson secret")
        self.w.action(
            {
                "action": "saveConnection",
                "id": "",
                "opened": self.w.opened[self.first],
                "documentId": self.first,
                "revision": 0,
                "from": "private map",
                "to": "b",
                "relation": "r",
            }
        )
        for i in range(8):
            data = self.turn("round" + str(i), "start")
            self.assertEqual(len(data["teaching"]["turns"]), min(i + 1, 6))
            prompt = self.model.call_args.args[0]
            for forbidden in [
                "private material",
                "new lesson secret",
                "other secret",
                "private map",
            ]:
                self.assertNotIn(forbidden, prompt)
        self.assertEqual(data["teaching"]["turns"][0]["student"], "讲解round1")
        self.assertEqual(
            self.turn("alone", "start", "rebuild")["teaching"]["turns"], []
        )
        prompt = self.w.templates.capture("teach", False, False)[0]
        self.assertIn("讲解", prompt)

    def test_reverse_needs_a_real_turn_and_review_keeps_role_order(self):
        for stage in ("retell", "challenge", "comment"):
            with self.subTest(stage=stage), self.assertRaises(ReaderError):
                self.turn("invalid", stage=stage)
        self.turn(message="先说前提")
        with self.assertRaises(ReaderError):
            self.turn("orphan", "start", "comment")
        self.model.return_value = {
            "answer": "错误示范",
            "connection": {"from": "X", "to": "Y", "relation": "导致"},
        }
        self.turn("present", "start", "challenge")
        self.assertNotIn("connection", self.w.view()["chat"][-1])
        self.turn("correct", "start", "comment", message="我的反例")
        self.turn("report", "start", "review")
        report = self.turn("recheck", "start", "review")["teaching"]
        self.assertNotIn("connection", self.w.view()["chat"][-1])
        self.assertEqual([t["turn"] for t in report["turns"]], [1, 2, 3])
        self.assertEqual(report["turns"][1]["partner"], "错误示范")
        self.assertEqual(report["turns"][2]["student"], "我的反例")
        self.assertEqual(report["coverage"]["total"], 3)

    def test_recall_is_opt_in_and_absent_when_rebuilding(self):
        with patch.object(self.w.tutor_memory, "recall", return_value=[]) as recall:
            self.turn()
            self.assertFalse(recall.called)
            for key, value in (
                ("personal", "false"),
                ("audience", "other"),
                ("interrupt", 0),
            ):
                with self.subTest(field=key), self.assertRaises(ReaderError):
                    self.turn(
                        "bad",
                        teach=dict(
                            stage="explain", lesson="start", settings={key: value}
                        ),
                    )
            for stage in ("rebuild", "review", "retell", "transfer"):
                self.turn(
                    stage,
                    teach=dict(
                        stage=stage, lesson="start", settings={"personal": True}
                    ),
                )
                self.assertEqual(recall.call_count, int(stage == "transfer"))

    def test_bad_candidate_keeps_reply(self):
        self.model.return_value = {
            "answer": "保留这条追问",
            "connection": {"from": "X" * 100},
        }
        self.turn()
        item = self.w.view()["chat"][0]
        self.assertEqual(item["answer"], "保留这条追问")
        self.assertIn("warning", item)
        self.assertNotIn("connection", item)
