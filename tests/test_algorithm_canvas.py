"""Algorithm demos can propose debugger commands, never edits or executable code."""

import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from algorithm_canvas import (
    QUICKSORT,
    AlgorithmDocument,
    AlgorithmGrant,
    capture_algorithm,
    standalone_html,
)
from errors import ReaderError
from reader import parse_args
from scripts.build_quicksort import render
from workspace import Workspace


def snapshot(**changes):
    state = dict(
        runId=str(uuid4()),
        initial=[3, 1],
        array=[3, 1],
        index=0,
        last=20,
        event="start",
        line=1,
        code=["quicksort(A, lo, hi)", "  if lo >= hi"],
        stack=[dict(name="quicksort", line=1, locals=dict(lo=0, hi=1))],
        frameIndex=0,
        watches=[],
        breakpoints=[],
        playing=False,
        direction=0,
        speed=1,
        selection=None,
        nextEvents={"place": 8, "done": 20},
        nextLines={"2": 1},
        comparisons=0,
        swaps=0,
    )
    state.update(changes)
    return dict(algorithm=state, scope="visible", view="preview", writeAccess="view")


class AlgorithmTests(unittest.TestCase):
    def test_ordinary_html_stays_ordinary_and_the_demo_is_not_editable(self):
        args = parse_args(["--quicksort"])
        self.assertEqual(
            (args.files, args.workspace, args.port), ([QUICKSORT], True, 45688)
        )
        self.assertEqual(QUICKSORT.read_text(encoding="utf-8"), render())
        with tempfile.TemporaryDirectory() as root:
            other = Path(root) / "quicksort.html"
            other.write_text(
                "<h1>Test</h1><script>throw Error()</script>", encoding="utf-8"
            )
            w = Workspace([QUICKSORT, other], Path(root) / "data")
            try:
                lab, html = w.view()["documents"]
                self.assertEqual(lab["documentId"], AlgorithmDocument.doc_id)
                self.assertNotEqual(lab["name"], html["name"])
                self.assertEqual(lab["format"], "algorithm")
                self.assertEqual(html["format"], "html")
                req = dict(
                    documentId=lab["documentId"],
                    opened=lab["opened"],
                    base=0,
                    view="preview",
                )
                for action in ("edit", "restore", "annotate", "canvasEdit", "replace"):
                    with self.subTest(action=action), self.assertRaises(ReaderError):
                        w.action(dict(req, action=action, text="overwrite", job="test"))
                self.assertEqual(QUICKSORT.read_text(encoding="utf-8"), render())
            finally:
                w.close()

    def test_portable_manifest_reads_data_and_ignores_file_scripts(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "普通副本.HTM"
            embedded = "window.untrustedArtifact = true"
            raw = render().replace("<body>", f"<body><script>{embedded}</script>")
            path.write_bytes(("\ufeff" + raw.replace("\n", "\r\n")).encode())
            self.assertTrue(parse_args([str(path)]).workspace)
            copy = AlgorithmDocument.from_file(path)
            self.assertEqual(copy.name, path.name)
            self.assertNotEqual(copy.doc_id, AlgorithmDocument.doc_id)
            self.assertNotIn(embedded, standalone_html(copy.demo))
            with self.assertRaises(ReaderError):
                standalone_html(dict(copy.demo, input=[1, True]))
            for bad in [
                raw.replace('"version":1', '"version":1,"version":2', 1),
                raw.replace('"version":1', '"version":2', 1),
                raw.replace('"watches":[]', '"watches":["</script>"]', 1),
                raw.replace('"step":0', '"step":-1', 1),
                raw.replace('"input":', '"script":', 1),
            ]:
                path.write_text(bad, encoding="utf-8")
                with self.assertRaises(ReaderError):
                    AlgorithmDocument.from_file(path)
            path.write_text("<p>dolphin-algorithm</p>", encoding="utf-8")
            self.assertIsNone(AlgorithmDocument.from_file(path))

    def test_scope_and_parameter_limits(self):
        for changes in [
            dict(runId="stale"),
            dict(index=-1),
            dict(array=[1, 0]),
            dict(array=[True, 3]),
            dict(selection={"kind": "frame", "index": 1}),
            dict(nextEvents={"swap": 0}),
            dict(nextLines={"10": 1}),
            dict(frameIndex=-1),
            dict(playing=True),
            dict(speed=99),
            dict(breakpoints=[0]),
            dict(script="fetch()"),
        ]:
            with self.subTest(changes=changes), self.assertRaises(ReaderError):
                capture_algorithm(snapshot(**changes))
        for change in [
            dict(scope="document"),
            dict(writeAccess="edit"),
            dict(view="source"),
            dict(selection={}),
        ]:
            with self.assertRaises(ReaderError):
                capture_algorithm(dict(snapshot(), **change))

    def test_dynamic_actions_are_checked_before_sending_to_browser(self):
        state, _ = capture_algorithm(snapshot())
        grant = AlgorithmGrant.discover(state)

        def action(op, q=""):
            return grant.validate(dict(op=op, query=q, text="", color=""))

        for op, arg in [
            ("runTo", "place"),
            ("playUntil", "done"),
            ("runToLine", "2"),
            ("watch", "A[j] <= pivot"),
            ("seek", "0"),
            ("play", ""),
        ]:
            self.assertEqual(
                action(op, arg), dict(op=op, query=arg, runId=state["runId"], origin=0)
            )
        for op, arg in [
            ("init", ""),
            ("load", "/tmp/x.json"),
            ("replace", "abc"),
            ("stepBack", ""),
            ("reverse", ""),
            ("watch", "alert(1)"),
            ("runTo", "swap"),
            ("runToLine", "1"),
            ("watch", "A.constructor"),
            ("play", "script"),
            ("seek", "21"),
            ("speed", "NaN"),
            ("breakpoint", "-1"),
        ]:
            with self.subTest(op=op, arg=arg), self.assertRaises(ReaderError):
                action(op, arg)
        self.assertFalse(action("breakpoint", "1")["wasSet"])
        self.assertIsNone(action("none"))
        done, _ = capture_algorithm(
            snapshot(
                index=20,
                stack=[],
                frameIndex=-1,
                event="done",
                nextEvents={},
                nextLines={},
            )
        )
        ops = AlgorithmGrant.discover(done).ops
        self.assertNotIn("play", ops)
        self.assertNotIn("runTo", ops)
        self.assertIn("reverse", ops)
