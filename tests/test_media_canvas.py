"""Time annotations, per-turn permissions and media isolation in the workspace."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from errors import ReaderError
from workspace import Workspace


def operation(op, *, text="", color="", query=""):
    return dict(op=op, text=text, color=color, query=query)


class MediaCanvasTests(unittest.TestCase):
    original = b"\xff\x00PRIVATE-MEDIA-CONTENT"
    position = dict(durationMs=12000, positionMs=1250, paused=True)
    interval = dict(startMs=1250, endMs=4321)
    note = operation("note", text="重点复习", color="green")

    def setUp(self):
        provider = patch("model_catalog.default_model", return_value="codex")
        provider.start()
        self.addCleanup(provider.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / "访谈 01.mp4"
        self.path.write_bytes(self.original)
        self.sidecar = self.path.with_name(self.path.name + ".weiw.json")
        mock = patch("codex_client.run_codex")
        self.codex = mock.start()
        self.addCleanup(mock.stop)
        with patch("sandbox_runner.backend", return_value="test"):
            self.w = Workspace([self.path], self.path.parent / "data")
        self.addCleanup(self.w.close)
        self.seq = 0

    def doc(self):
        return self.w.view()["documents"][0]

    def request(self, action, **overrides):
        doc = self.doc()
        raw = dict(
            action=action,
            documentId=doc["documentId"],
            opened=doc["opened"],
            base=doc["version"],
            revision=doc["annotations"]["revision"],
            view="preview",
        )
        return self.w.action(dict(raw, **overrides))

    def add(self, **fields):
        raw = dict(self.interval, durationMs=12000, note="时间笔记", color="blue")
        self.request("annotate", op="add", **dict(raw, **fields))

    def reopen(self):
        self.request("close")
        self.w.open_file(self.path)

    def configure(self, *, python=False):
        self.request(
            "agentSettings",
            revision=self.doc()["agent"]["revision"],
            autoMarks=True,
            session=False,
            python=python,
            bash=False,
        )

    def send(self, suggestion, **overrides):
        self.seq += 1
        job = str(self.seq)
        self.codex.return_value = dict(answer="已收到", canvasAction=suggestion)
        raw = dict(
            message="处理这段",
            job=job,
            media=self.position,
            mode="act",
            scope="selection",
            selection=self.interval,
            writeAccess="annotate",
        )
        self.request("send", **dict(raw, **overrides))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = self.w.view()
            item = next(j for j in state["jobs"] + state["chat"] if j["id"] == job)
            if item["status"] not in ("queued", "running"):
                return item
            time.sleep(0.01)
        self.fail("Agent did not finish")

    def test_notes_are_atomic_reopenable_and_separate_from_the_source(self):
        old = self.doc()["annotations"]["revision"]
        self.add()
        (item,) = self.doc()["annotations"]["items"]
        self.assertFalse(item["orphaned"])
        with self.assertRaises(ReaderError):
            self.request("annotate", op="remove", id=item["id"], revision=old)
        self.request("annotate", op="update", id=item["id"], note="新笔记", color="red")
        self.reopen()
        self.assertEqual(
            self.doc()["annotations"]["items"],
            [dict(item, note="新笔记", color="red")],
        )
        self.request("annotate", op="remove", id=item["id"])
        self.reopen()
        self.assertEqual(self.doc()["annotations"]["items"], [])
        self.assertEqual(self.doc()["history"], [])
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_bad_interval_style_or_id_never_changes_notes(self):
        self.add()
        saved = self.sidecar.read_bytes()
        for fields in (
            dict(startMs=-1),
            dict(startMs=False),
            dict(endMs=1250),
            dict(endMs=0),
            dict(endMs=4321.1),
            dict(endMs=12001),
            dict(durationMs=2**53),
            dict(kind="highlight"),
            dict(color="bogus"),
            dict(note=" "),
            dict(note="字" * 8001),
        ):
            with self.subTest(fields=list(fields)), self.assertRaises(ReaderError):
                self.add(**fields)
        for op in ("update", "remove"):
            with self.assertRaises(ReaderError):
                self.request("annotate", op=op, id="unknown", color="red", note="修改")
        self.assertEqual(self.sidecar.read_bytes(), saved)

    def test_external_note_edits_and_damaged_sidecars_are_preserved(self):
        self.add()
        self.sidecar.write_bytes(b"external edits")
        with self.assertRaises(ReaderError):
            self.add()
        self.reopen()
        self.assertTrue(self.doc()["annotations"]["warning"])
        with self.assertRaises(ReaderError):
            self.add()
        self.assertEqual(self.sidecar.read_bytes(), b"external edits")

    def test_replacing_media_invalidates_notes_and_pending_suggestions(self):
        self.add()
        item = self.send(self.note)
        self.assertEqual(item["status"], "done", item)
        saved = self.sidecar.read_bytes()
        self.path.write_bytes(b"an entirely different file")
        with self.assertRaises(ReaderError):
            self.add()
        self.reopen()
        self.assertTrue(self.doc()["annotations"]["items"][0]["orphaned"])
        (stale,) = self.w.view()["chat"]
        self.assertIsNone(stale["target"])
        self.assertIsNone(stale["suggestion"])
        with self.assertRaises(ReaderError):
            self.request("adopt", suggestionId=item["id"])
        with self.assertRaises(ReaderError):
            self.send(self.note, answerId=item["id"], selection=None)
        self.assertEqual(self.sidecar.read_bytes(), saved)

    def test_ask_discards_unexpected_actions_and_exposes_only_time_metadata(self):
        self.configure()
        item = self.send(self.note, mode="ask", writeAccess="view")
        self.assertEqual(item["status"], "done", item)
        self.assertFalse(item.get("suggestion"))
        self.assertFalse(self.codex.call_args.kwargs["suggest"])
        prompt = self.codex.call_args.args[0]
        payload = json.loads(prompt.splitlines()[-1])
        self.assertEqual(payload["media"], dict(self.position, selection=self.interval))
        self.assertNotIn("document", payload)
        self.assertNotIn("canvasActions", payload)
        for secret in (
            "PRIVATE-MEDIA-CONTENT",
            str(self.path.parent),
            "ticket=",
            self.w.token,
        ):
            self.assertNotIn(secret, prompt)
        self.assertFalse(self.sidecar.exists())

    def test_effective_operations_depend_on_playback_range_and_access(self):
        for paused, access, selected, expected in (
            (True, "view", True, {"play"}),
            (False, "annotate", False, {"pause"}),
            (False, "annotate", True, {"pause", "note"}),
        ):
            with self.subTest(paused=paused, access=access, selected=selected):
                item = self.send(
                    operation("seek", query="2.005"),
                    media=dict(self.position, paused=paused),
                    writeAccess=access,
                    scope="selection" if selected else "visible",
                    selection=self.interval if selected else None,
                )
                self.assertEqual(item["status"], "done", item)
                self.assertEqual(item["suggestion"], dict(op="seek", timeMs=2005))
                ops = self.codex.call_args.kwargs["operations"]
                self.assertEqual(set(ops), expected | {"seek", "none"})

    def test_invalid_actions_never_mutate_media_or_sidecar(self):
        self.configure()
        for proposal in (
            operation("seek", query="-1"),
            operation("seek", query="12.001"),
            operation("seek", query="0.0001"),
            operation("seek", query="NaN"),
            operation("pause"),
            operation("play", text="ignored"),
            operation("replace", text="replacement"),
            dict(self.note, startMs=0),
            dict(self.note, color="missing"),
        ):
            with self.subTest(proposal=proposal):
                self.assertEqual(self.send(proposal)["status"], "error")
        self.assertEqual(self.send(self.note, writeAccess="view")["status"], "error")
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertFalse(self.sidecar.exists())

    def test_auto_annotation_follows_quoted_interval_after_playhead_moves(self):
        self.configure()
        ask = self.send(operation("none"), mode="ask", writeAccess="view")
        item = self.send(
            self.note,
            answerId=ask["id"],
            selection=None,
            media=dict(self.position, positionMs=9500),
        )
        self.assertTrue(item.get("adopted"), item)
        (mark,) = self.doc()["annotations"]["items"]
        self.assertEqual((mark["startMs"], mark["endMs"]), (1250, 4321))
        self.assertEqual((mark["color"], mark["note"]), ("green", "重点复习"))
        with self.assertRaises(ReaderError):
            self.request("adopt", suggestionId=item["id"])
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_manual_note_during_request_forces_review_before_auto_adoption(self):
        self.configure()

        def concurrent_note(*args, **kwargs):
            self.add(startMs=5000, endMs=8000)
            return self.codex.return_value

        self.codex.side_effect = concurrent_note
        item = self.send(self.note)
        self.assertEqual(item["status"], "done", item)
        self.assertFalse(item.get("adopted"))
        (manual,) = self.doc()["annotations"]["items"]
        self.assertEqual(manual["startMs"], 5000)
        self.request("adopt", suggestionId=item["id"])
        self.assertEqual(
            [n["startMs"] for n in self.doc()["annotations"]["items"]],
            [5000, 1250],
        )

    def test_sandbox_has_only_time_quote_and_cannot_dispatch_text_actions(self):
        self.configure(python=True)
        self.codex.side_effect = [
            dict(
                answer="计算时长",
                tool=dict(name="python", code="pass"),
                canvasAction=operation("none"),
            )
        ]
        with patch("sandbox_runner.Sandbox") as sandbox:
            box = sandbox.return_value.__enter__.return_value
            box.run.return_value = dict(status=0, stdout="", stderr="")
            box.read.side_effect = lambda path, limit: (
                sandbox.call_args.args[0]["source.txt"]
                if path == "source.txt"
                else json.dumps(self.note)
            )
            item = self.send(operation("none"))
        self.assertEqual(sandbox.call_args.args[0], {"source.txt": item["quote"]})
        self.assertEqual(item["status"], "error", item)
        self.assertIn("未授权", item["error"])
        self.assertFalse(self.sidecar.exists())

    def test_text_edit_and_full_reference_routes_reject_media(self):
        for action, fields in (
            ("edit", dict(text="new")),
            ("restore", dict(version=0)),
            ("canvasEdit", dict(op="replace", whole=True, text="new")),
            ("replace", dict(job="replace", answerId="any", text="new")),
            ("send", dict(job="legacy", message="Revise: 替换", scope="document")),
        ):
            with self.subTest(action=action), self.assertRaises(ReaderError):
                self.request(action, **fields)
        for fields in (
            dict(writeAccess="edit"),
            dict(scope="document"),
            dict(view="source"),
            dict(media=dict(self.position, positionMs=13000)),
            dict(selection={"start": 0, "end": 4}),
        ):
            with self.subTest(fields=fields), self.assertRaises(ReaderError):
                self.send(self.note, **fields)
        text = self.path.with_name("简报.md")
        text.write_text("Example", encoding="utf-8")
        self.w.open_file(text)
        media, other = self.w.view()["documents"]
        with self.assertRaisesRegex(ReaderError, "音视频"):
            self.request(
                "send",
                documentId=other["documentId"],
                opened=other["opened"],
                job="ref",
                mode="ask",
                message="读取参考资料",
                scope="visible",
                visible="Example",
                refs=[
                    dict(
                        documentId=media["documentId"],
                        opened=media["opened"],
                        version=0,
                    )
                ],
            )
        self.codex.assert_not_called()
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertFalse(self.sidecar.exists())
