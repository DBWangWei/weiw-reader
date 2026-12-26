"""The same loader and grant support HTML programs without an algorithm profile."""

import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from errors import ReaderError
from program_canvas import open_program


class ProgramTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "quickSort.HTML"
        self.manifest = dict(
            version=1,
            name="课堂",
            actions={
                "paint": dict(label="着色", query=["red", "blue"]),
                "replace": dict(label="更换标题", query="text"),
                "reset": dict(label="归零"),
            },
        )
        self.state = dict(runId=str(uuid4()), count=0)

    def load(self, manifest):
        self.path.write_text(
            '<script type="application/json" id="dolphin-program">'
            + json.dumps(manifest)
            + "</script>",
            encoding="utf-8",
        )
        return open_program(self.path)

    def test_opt_in_and_manifest(self):
        self.path.write_text("<p>dolphin-program</p>", encoding="utf-8")
        self.assertIsNone(open_program(self.path))
        for bad in [
            None,
            dict(self.manifest, version=True),
            dict(self.manifest, version=2),
            dict(self.manifest, src="other.html"),
            dict(self.manifest, actions={"marks": dict(label="标记")}),
            dict(self.manifest, actions={"reset": dict(label="归零", query=[1])}),
            dict(self.manifest, actions={"reset": dict(label="归零", script="a()")}),
            dict(self.manifest, actions={"a" * 41: dict(label="过长")}),
        ]:
            with self.subTest(manifest=bad), self.assertRaises(ReaderError):
                self.load(bad)
        doc = self.load(self.manifest)
        self.assertEqual(doc.format, "program")
        self.assertTrue(doc.frame().endswith(doc.html))
        self.assertIn("connect-src 'none'", doc.frame())

    def test_state_is_limited_to_current_view(self):
        doc = self.load(self.manifest)
        request = dict(view="preview", scope="visible", program=self.state)
        self.assertEqual(doc.capture(request)[0], self.state)
        for changes in [
            dict(scope="document"),
            dict(writeAccess="edit"),
            dict(selection={"start": 0}),
            dict(program=dict(runId="missing")),
            dict(program=dict(self.state, data="x" * 24000)),
            dict(program=dict(self.state, value=float("inf"))),
        ]:
            with self.subTest(fields=list(changes)), self.assertRaises(ReaderError):
                doc.capture(dict(request, **changes))

    def test_action_names_are_local_and_parameters_checked(self):
        doc = self.load(self.manifest)
        with self.assertRaises(ReaderError):
            doc.grant(self.state, ["play"])
        grant = doc.grant(self.state, ["paint", "replace"])
        self.assertFalse(grant.may_replace_source)
        self.assertFalse(grant.may_mark)

        def propose(op, query="", text=""):
            return grant.validate(dict(op=op, query=query, text=text, color=""))

        self.assertIsNone(propose("none"))
        self.assertEqual(propose("paint", "red")["runId"], self.state["runId"])
        self.assertEqual(propose("replace", "标题")["label"], "更换标题")
        for args in [
            ("reset",),
            ("paint", "green"),
            ("paint", "blue", "额外字段"),
            ("replace", ""),
            ("replace", "a" * 257),
            ("none", "red"),
        ]:
            with self.subTest(op=args[0]), self.assertRaises(ReaderError):
                propose(*args)
