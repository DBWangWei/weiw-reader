"""Optional browser contract tests. Run via python -m tests.canvas_browser.

Use an in-memory route for every URL. No running server, profile or model required.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from document import packed
from reader import Reader


class CanvasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(channel=os.getenv("WEIW_TEST_BROWSER"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        provider = patch("model_catalog.default_model", return_value="codex")
        provider.start()
        self.addCleanup(provider.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        source = root / "演示.json"
        blocks = {
            k: dict(page=number, group=group, label=k, text=text)
            for k, number, group, text in [
                ("a", 2, "heading", "样品 *A*"),
                ("b", 2, "speech", "🧪 ABC 与 ABC"),
                ("c", 7, "heading", "第七页"),
                ("d", 7, "speech", "第二段"),
            ]
        }
        source.write_text(packed(blocks), encoding="utf-8")
        self.reader = Reader(source, root / "工作台")
        self.addCleanup(self.reader.close)
        model = patch("codex_client.run_codex", return_value={"answer": "DEF GHI"})
        self.model = model.start()
        self.addCleanup(model.stop)
        self.page = self.browser.new_page(viewport={"width": 1280, "height": 560})
        self.addCleanup(self.page.close)
        self.page.set_default_timeout(5000)
        self.errors = []
        self.page.on("pageerror", lambda err: self.errors.append(str(err)))
        self.page.route("**/*", self.route)
        self.page.goto("http://127.0.0.1/")
        self.page.wait_for_function("!!window.workshop?.canvas")
        self.assertFalse(self.errors)

    def route(self, route):
        path = route.request.url.removeprefix("http://127.0.0.1")
        if path == "/":
            boot = dict(self.reader.view(), token=self.reader.token)
            route.fulfill(
                content_type="text/html; charset=utf-8", body=self.reader.document(boot)
            )
        elif path == "/action":
            body = route.request.post_data_json
            self.assertEqual(body["documentId"], self.reader.doc_id)
            route.fulfill(json=self.reader.action(body))
        elif path.startswith("/updates?since="):
            route.fulfill(json=self.reader.view(path.split("=")[1]))
        else:
            route.abort()

    def select(self, selector, start, end):
        self.page.locator(selector).evaluate(
            """(el, [a,b]) => {
              const node = el.firstChild;
              window.getSelection().setBaseAndExtent(node,a,node,b);
              document.dispatchEvent(new Event('selectionchange'));
            }""",
            [start, end],
        )

    def test_slide_theme_and_compact_toolbar(self):
        p = self.page
        self.assertEqual(p.locator("#theme").get_attribute("value"), "sepia")
        p.click("#theme")
        p.click('[data-theme-id="dark"]')
        p.reload()
        self.assertEqual(p.locator("#theme").get_attribute("value"), "dark")
        self.assertEqual(p.locator("html").get_attribute("data-theme"), "dark")
        for width in (320, 375, 420, 700, 900, 1280):
            p.set_viewport_size({"width": width, "height": 720})
            self.assertTrue(
                p.locator("#toolbar").evaluate(
                    "el => el.scrollWidth <= el.clientWidth"
                ),
                width,
            )
        self.assertFalse(self.errors)

    def test_projection_and_location(self):
        p = self.page
        p.add_style_tag(content="#s07 { margin-top: 800px }")
        first = p.evaluate("workshop.canvas.getLocation()")
        self.assertEqual(first["anchor"], "a")
        self.assertIn("第 2 页", first["label"])
        visible = p.evaluate("workshop.canvas.read('visible','text')")
        self.assertEqual(visible["text"], "样品 *A*\n🧪 ABC 与 ABC")
        self.assertEqual(visible["granularity"], "block")
        full = p.evaluate("workshop.canvas.read('document','markdown')")
        self.assertEqual(
            full["text"], "## 样品 \\*A\\*\n\n🧪 ABC 与 ABC\n\n## 第七页\n\n第二段"
        )
        p.locator("#next").click()
        p.wait_for_function("workshop.canvas.getLocation().anchor === 'c'")
        self.assertFalse(
            p.evaluate(
                "a => workshop.canvas.reveal(a)",
                dict(first, ref=dict(first["ref"], documentId="other")),
            )
        )
        self.assertFalse(
            p.evaluate("a => workshop.canvas.reveal(a)", dict(first, anchor="lost"))
        )
        self.assertTrue(p.evaluate("a => workshop.canvas.reveal(a)", first))
        p.wait_for_function("workshop.canvas.getLocation().anchor === 'a'")
        self.assertFalse(
            p.evaluate("workshop.bridge.accept({ documentId: 'other', version: 99 })")
        )
        self.assertEqual(p.evaluate("workshop.canvas.ref.version"), 0)
        self.assertFalse(self.errors)

    def test_offline_snapshot_has_no_authority_or_chat(self):
        p = self.page
        p.route(
            "http://127.0.0.1/offline",
            lambda route: route.fulfill(
                body=self.reader.output.read_bytes(),
                content_type="text/html; charset=utf-8",
            ),
        )
        p.goto("http://127.0.0.1/offline")
        self.assertEqual(p.evaluate("workshop.canvas.capabilities.targets"), [])
        self.assertNotIn(self.reader.doc_id, p.content())
        self.assertNotIn(self.reader.token, p.content())
        p.evaluate("""() => {
          window.count = 0;
          window.stopListening = workshop.canvas.onSelectionChange(() => count++);
        }""")
        self.select('[data-bid="b"]', 3, 6)
        p.evaluate("stopListening()")
        count = p.evaluate("window.count")
        self.assertGreater(count, 0)
        self.select('[data-bid="b"]', 9, 12)
        self.assertEqual(p.evaluate("window.count"), count)
        self.assertFalse(self.errors)

    def test_answer_always_replaces_original_selection(self):
        p = self.page
        self.select('[data-bid="b"]', 9, 12)  # UTF-16 offsets after the emoji
        quote = p.evaluate("workshop.canvas.getSelection()")
        self.assertEqual(quote["text"], "ABC")
        self.assertEqual(quote["range"]["anchor"], [{"id": "b", "start": 8, "end": 11}])
        self.assertEqual(quote["ref"], quote["range"]["ref"])
        p.locator("#query").fill("可以换成什么词？")
        p.locator("#query").press("Enter")
        p.locator(".reply").wait_for()
        self.select(".reply", 4, 7)
        self.assertIsNone(p.evaluate("workshop.canvas.getSelection()"))
        p.locator("#useAnswer").click()
        p.wait_for_function("workshop.canvas.ref.version === 1")
        self.assertIn(
            "🧪 ABC 与 GHI",
            p.evaluate("workshop.canvas.read('document','text')")["text"],
        )
        self.assertIsNone(p.evaluate("q => workshop.bridge.resolve(q)", quote))
        p.locator("#docUndo").click()
        p.wait_for_function("workshop.canvas.ref.version === 2")
        self.assertEqual(p.locator('[data-bid="b"]').text_content(), "🧪 ABC 与 ABC")
        self.assertFalse(self.errors)

    def test_slide_message_edit_export_and_restore(self):
        p = self.page
        self.select('[data-bid="b"]', 3, 6)
        p.fill("#query", "课堂提问")
        p.click("#submitChat")
        p.wait_for_selector(".reply")
        p.evaluate("""() => Object.defineProperty(navigator, "clipboard", {
            value: {writeText: async text => {window.copied = text;}}
        })""")
        p.click(".mt-copy")
        self.assertEqual(p.evaluate("window.copied"), "DEF GHI")
        more = '[data-message-key="0:assistant"] .mt-more'
        p.click(more)
        p.click(".mt-edit")
        p.fill("#messageEditor textarea", "**单独保存的消息**")
        p.click(".mt-save")
        p.wait_for_selector("#messageEditor", state="hidden")
        p.reload()
        p.wait_for_selector('[data-message-key="0:assistant"] .mt-edited')
        self.assertEqual(p.text_content(".reply"), "**单独保存的消息**")
        self.assertEqual(p.evaluate("workshop.canvas.ref.version"), 0)
        self.assertEqual(self.model.call_count, 1)
        p.click("#exportChat")
        p.click(".mt-replies")
        p.select_option(".mt-format", "md")
        with p.expect_download() as downloaded:
            p.click(".mt-download")
        md = downloaded.value.path().read_text(encoding="utf-8")
        self.assertIn("**单独保存的消息**", md)
        self.assertNotIn("课堂提问", md)
        self.assertNotIn("DEF GHI", md)
        with p.expect_download() as downloaded:
            p.click("#annotationSave")
        html = downloaded.value.path().read_text(encoding="utf-8")
        self.assertNotIn("单独保存的消息", html)
        self.assertNotIn("课堂提问", html)
        p.click(more)
        p.click(".mt-edit")
        p.click(".mt-restore")
        p.wait_for_selector("#messageEditor", state="hidden")
        self.assertEqual(p.text_content(".reply"), "DEF GHI")
        self.assertFalse(self.errors)

    def test_revision_and_cross_page_quote(self):
        p = self.page
        p.evaluate("""() => {
          const node = id => document.querySelector('[data-bid="'+id+'"]').firstChild;
          getSelection().setBaseAndExtent(node('b'), 3, node('c'), 2);
          document.dispatchEvent(new Event('selectionchange'));
        }""")
        self.assertEqual(
            p.evaluate("workshop.canvas.getSelection().text"), "ABC 与 ABC\n第七"
        )
        self.assertTrue(p.locator("#revMode").is_disabled())
        p.locator("#query").fill("请替换为 DEF")
        self.assertTrue(p.locator("#submitChat").is_enabled())
        self.select('[data-bid="b"]', 3, 6)
        self.model.return_value = {
            "answer": "已替换",
            "edits": [{"id": "b", "text": "🧪 DEF 与 ABC"}],
        }
        p.locator("#revMode").click()
        p.wait_for_function("workshop.canvas.ref.version === 1")
        self.assertEqual(p.locator('[data-bid="b"]').text_content(), "🧪 DEF 与 ABC")
        self.assertFalse(self.errors)


if __name__ == "__main__":
    unittest.main()
