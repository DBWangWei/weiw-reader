"""Drive the authenticated local workspace with synthetic files and a stub Codex CLI."""

import json
import os
import secrets
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from reader import Handler, ReaderServer
from tests.codex_workspace import ManualCodexWorkspace


class WorkspaceBrowserCase(unittest.TestCase):
    workspace_class = ManualCodexWorkspace

    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(channel=os.getenv("WEIW_TEST_BROWSER"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.a, self.b = root / "报告.md", root / "资料页.html"
        self.source = "# 分析\n\n请参照 [ABC](./a) 了解详情。\n"
        self.a.write_text(self.source, encoding="utf-8")
        self.b.write_text("<p>参考值 32</p>", encoding="utf-8")
        self.home = root / "工作台"
        self.w = self.workspace_class([self.a], self.home)
        self.addCleanup(self.w.close)
        server = ReaderServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        server.reader = self.w
        server.keyfile = root / "entry"
        key = secrets.token_urlsafe(32)
        server.keyfile.write_text(key)
        server.auth = secrets.token_urlsafe(32).encode()
        server.entry_lock = threading.Lock()
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        model = patch("codex_client.run_codex", return_value={"answer": "DEF GHI"})
        self.model = model.start()
        self.addCleanup(model.stop)
        self.page = p = self.browser.new_page(viewport={"width": 1280, "height": 800})
        self.addCleanup(p.close)
        p.set_default_timeout(6000)
        self.errors = []
        p.on("pageerror", lambda exc: self.errors.append(str(exc)))
        p.goto(f"http://127.0.0.1:{server.server_port}/start/{key}")
        expect(p.locator("#canvas")).to_contain_text("ABC")

    def tearDown(self):
        self.assertFalse(self.errors)

    def select(self, text, selector="#canvas"):
        self.page.locator(selector).evaluate(
            """(el, text) => {
              const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
              while (walker.nextNode()) {
                const n = walker.currentNode, i = n.data.indexOf(text);
                if (i < 0) continue;
                getSelection().setBaseAndExtent(n, i, n, i + text.length);
                return;
              }
              throw new Error("No such text");
            }""",
            text,
        )
        expect(self.page.locator("#quoteText")).to_have_text(text)
        expect(self.page.locator("#quote")).to_be_visible()

    def another(self):
        with patch("workspace.choose_files", return_value=[self.b]):
            self.page.click("#openFile")
            expect(self.page.locator("#canvas")).to_contain_text("参考值")
        self.page.locator(".file-tab").first.click()


class WorkspaceTests(WorkspaceBrowserCase):
    def test_close_active_and_last_tab_reopens_with_history(self):
        p = self.page
        self.another()
        self.select("ABC")
        p.fill("#query", "为什么？")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_count(1)
        p.get_by_role("button", name="关闭 报告.md").click()
        expect(p.locator("#canvas")).to_contain_text("参考值")
        expect(p.locator(".reply")).to_have_count(0)
        expect(p.locator(".file-tab")).to_have_count(1)
        p.get_by_role("button", name="关闭 资料页.html").click()
        expect(p.locator("#firstOpen")).to_be_visible()
        expect(p.locator("#canvas > *")).to_have_count(0)
        expect(p.locator("#query")).to_be_disabled()
        with patch("workspace.choose_files", return_value=[self.a]):
            p.click("#firstOpen")
            expect(p.locator("#canvas")).to_contain_text("ABC")
        expect(p.locator(".reply")).to_have_count(1)

    def test_close_background_cleans_references_and_confirms_draft(self):
        p = self.page
        self.another()
        self.select("ABC")
        p.fill("#query", "继续写")
        p.click("#references summary")
        p.check("#referenceList input")
        p.locator(".file-tab").last.click()
        p.click("#sourceView")
        p.fill("#canvas textarea", "尚未保存")
        p.locator(".file-tab").first.click()
        close = p.get_by_role("button", name="关闭 资料页.html")
        p.once("dialog", lambda dialog: dialog.dismiss())
        close.click()
        expect(p.locator(".file-tab")).to_have_count(2)
        p.locator(".file-tab").last.click()
        expect(p.locator("#canvas textarea")).to_have_value("尚未保存")
        p.locator(".file-tab").first.click()
        p.once("dialog", lambda dialog: dialog.accept())
        close.click()
        expect(p.locator(".file-tab")).to_have_count(1)
        expect(p.locator("#query")).to_have_value("继续写")
        expect(p.locator("#quoteText")).to_have_text("ABC")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_count(1)
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertEqual(payload["references"], [])
        self.assertEqual(self.b.read_text(encoding="utf-8"), "<p>参考值 32</p>")

    def test_close_in_another_window_preserves_local_draft(self):
        p = self.page
        second = self.browser.new_page(storage_state=p.context.storage_state())
        self.addCleanup(second.close)
        second.goto(p.url)
        p.click("#sourceView")
        p.fill("#canvas textarea", "保留的草稿")
        second.click(".close-tab")
        expect(p.locator("#firstOpen")).to_be_visible()
        with patch("workspace.choose_files", return_value=[self.a]):
            p.click("#firstOpen")
            expect(p.locator("#canvas textarea")).to_have_value("保留的草稿")

    def test_question_reference_and_edited_answer(self):
        p = self.page
        self.another()
        self.select("ABC")
        p.click("#references summary")
        p.check("#referenceList input")
        p.fill("#query", "根据资料页，怎么改？")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_text("DEF GHI")
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertEqual(payload["selected"], "ABC")
        self.assertEqual(payload["references"][0]["text"], "<p>参考值 32</p>")
        self.select("GHI", ".reply")
        p.fill("#query", "请解释这个词")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_count(2)
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertEqual(payload["answerExcerpt"], "GHI")
        self.assertEqual(payload["references"], [])
        p.locator(".file-tab").last.click()
        p.locator(".wholeAnswer").last.click()
        expect(p.locator("#answerOriginal")).to_have_text("ABC")
        expect(p.locator("#answerDraft")).to_have_value("DEF GHI")
        p.fill("#answerDraft", "XYZ")
        p.click("#applyAnswer")
        expect(p.locator("#messages")).to_contain_text("已写入")
        self.assertEqual(
            self.a.read_text(encoding="utf-8"), self.source.replace("ABC", "XYZ")
        )
        self.assertEqual(self.b.read_text(encoding="utf-8"), "<p>参考值 32</p>")
        self.assertEqual(self.model.call_count, 2)

    def test_ask_is_explicit_and_act_keeps_permissions_separate(self):
        p = self.page
        self.select("ABC")
        expect(p.locator("#actAccess")).to_have_value("edit")
        p.select_option("#actAccess", "annotate")
        p.fill("#query", "Revise: 这个前缀代表什么意思？")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_count(1)
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertNotIn("canvasActions", payload)
        expect(p.locator("#actAccess")).to_be_disabled()
        p.check("#whole")
        p.select_option("#actAccess", "edit")
        self.select("ABC")
        expect(p.locator("#actAccess")).to_have_value("annotate")
        p.fill("#query", "Revise:  ")
        expect(p.locator("#agentAction")).to_be_disabled()
        expect(p.locator("#submitChat")).to_be_enabled()
        self.model.return_value = dict(
            answer="超出授权", canvasAction=dict(op="none", color="", query="", text="")
        )
        p.fill("#query", "尝试改写")
        p.click("#agentAction")
        expect(p.locator(".reply")).to_have_count(2)
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertIn("highlight", payload["canvasActions"])
        self.assertIn("hide", payload["canvasActions"])
        self.assertNotIn("revealNext", payload["canvasActions"])
        self.assertNotIn("replace", payload["canvasActions"])
        self.assertEqual(self.a.read_text(encoding="utf-8"), self.source)

    def test_switch_tab_during_revision_and_edit_source(self):
        p = self.page
        self.another()
        gate = threading.Event()
        self.addCleanup(gate.set)

        def respond(*args, **options):
            gate.wait(10)
            return {
                "answer": "已改写建议",
                "canvasAction": dict(op="replace", text="DEF", query="", color=""),
            }

        self.model.side_effect = respond
        self.select("ABC")
        p.fill("#query", "改成 DEF")
        p.click("#agentAction")
        expect(p.locator(".result")).to_contain_text("处理中")
        p.locator(".close-tab").first.click()
        expect(p.locator("#alert")).to_contain_text("任务正在处理")
        self.select("ABC")
        p.fill("#query", "为何要改？")
        expect(p.locator("#agentAction")).to_be_disabled()
        expect(p.locator("#submitChat")).to_be_enabled()
        p.locator(".file-tab").last.click()
        p.click("#sourceView")
        p.fill("#canvas textarea", "<p>人工补充 45</p>")
        p.locator("#canvas textarea").press("Control+s")
        expect(p.locator("#version")).to_have_text("v1")
        p.fill("#query", "下一条问题")
        gate.set()
        expect(p.locator(".result")).to_contain_text("已写入")
        expect(p.locator("#query")).to_have_value("下一条问题")
        expect(p.locator("#canvas textarea")).to_have_value("<p>人工补充 45</p>")
        self.assertEqual(
            self.a.read_text(encoding="utf-8"), self.source.replace("ABC", "DEF")
        )
        self.assertEqual(self.b.read_text(encoding="utf-8"), "<p>人工补充 45</p>")
        p.locator(".file-tab").first.click()
        expect(p.locator("#quote")).to_be_hidden()
        expect(p.locator("#query")).to_have_value("为何要改？")

    def test_preview_neighbours_are_readable_but_markup_is_private(self):
        self.b.write_text(
            '<p data-note="private">温度 <b>参考值</b> 32℃</p><script>hidden()</script>',
            encoding="utf-8",
        )
        self.another()
        p = self.page
        p.locator(".file-tab").last.click()
        self.select("参考值")
        p.fill("#query", "这里是多少度？")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_count(1)
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertEqual(payload["before"], "温度 ")
        self.assertEqual(payload["after"], " 32℃")
        self.assertNotIn("private", str(payload))
        self.assertNotIn("hidden()", str(payload))

    def test_whole_review_save_reopen_and_restore(self):
        p = self.page
        self.model.return_value = {
            "answer": "建议全文",
            "canvasAction": dict(
                op="rewriteDocument", text="# 改写后", query="", color=""
            ),
        }
        p.check("#whole")
        expect(p.locator("#actAccess")).to_have_value("annotate")
        p.select_option("#actAccess", "edit")
        p.fill("#query", "Revise: 改标题")
        p.press("#query", "Enter")
        expect(p.locator(".reviewChange")).to_be_visible()
        p.click(".close-tab")
        expect(p.locator("#alert")).to_contain_text("确认或放弃")
        p.click(".reviewChange")
        expect(p.locator("#after")).to_contain_text("改写后")
        self.assertEqual(self.a.read_text(encoding="utf-8"), self.source)
        p.click("#approve")
        expect(p.locator("#version")).to_have_text("v1")
        self.assertEqual(self.a.read_text(encoding="utf-8"), "# 改写后")
        old = next(self.home.glob("files/*/backups/v00000000.md"))
        self.assertEqual(old.read_text(encoding="utf-8"), self.source)
        p.select_option("#policy", "never")
        expect(p.locator("#policy")).to_be_enabled()
        p.reload()
        expect(p.locator("#policy")).to_have_value("never")
        p.click("#history")
        p.once("dialog", lambda dialog: dialog.accept())
        p.click('#versionHistory [data-version="0"]')
        expect(p.locator("#version")).to_have_text("v2")
        self.assertEqual(self.a.read_text(encoding="utf-8"), self.source)


if __name__ == "__main__":
    unittest.main()
