"""Keep the published Canvas reference in sync with the API and examples."""

import re
import unittest

from scripts.build_canvas_api import BEGIN, END, GUIDE, ROOT, render


class CanvasReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.guide = GUIDE.read_text(encoding="utf-8")

    def test_permission_tables(self):
        self.assertEqual(
            self.guide, render(self.guide), "Run python -m scripts.build_canvas_api"
        )

    def test_public_actions_have_explanations_outside_generated_tables(self):
        contract = (ROOT / "frontend/canvas.d.ts").read_text(encoding="utf-8")
        intro, rest = self.guide.split(BEGIN)
        table, body = rest.split(END)
        described = set(re.findall(r"`(\w+)(?:\(|`)", intro + body))
        for name in (
            "Canvas",
            "CanvasActions",
            "MediaActions",
            "ProgramActions",
            "DolphinProgram",
            "AlgorithmActions",
        ):
            with self.subTest(interface=name):
                block = contract.split(f"export interface {name} ", 1)[1].split(
                    "\n}", 1
                )[0]
                methods = set(re.findall(r"^  (\w+)\??\(", block, re.MULTILINE))
                self.assertTrue(methods)
                self.assertFalse(methods - described, methods - described)
        # Also check operations such as rewriteNearby and counter-specific verbs
        # which have no direct method on the local action interfaces.
        for row in table.splitlines():
            if row.startswith("|"):
                ops = set(re.findall(r"`(\w+)`", row.split("|")[-2]))
                self.assertFalse(ops - described, ops - described)

    def test_guide_links(self):
        for target in re.findall(r"\]\(([^)]+)\)", self.guide):
            with self.subTest(target=target):
                path, _, anchor = target.partition("#")
                if path:
                    self.assertTrue((GUIDE.parent / path).exists(), path)
                else:
                    self.assertIn(f'<a id="{anchor}">', self.guide)
