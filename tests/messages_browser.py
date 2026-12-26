"""Usable message tools across files, including an exported transcript completely offline."""

from playwright.sync_api import expect

from tests.workspace_browser import WorkspaceBrowserCase


class ChatTools(WorkspaceBrowserCase):
    def ask(self, question, answer):
        p = self.page
        self.model.return_value = dict(answer=answer)
        p.fill("#query", question)
        p.click("#submitChat")
        expect(p.locator(".reply").last).to_have_text(answer)

    def download(self, kind):
        p = self.page
        p.select_option(".mt-format", kind)
        with p.expect_download() as dl:
            p.click(".mt-download")
        path = self.home.parent / dl.value.suggested_filename
        dl.value.save_as(path)
        expect(p.locator("#chatExport")).not_to_be_visible()
        return path

    def test_copy_edit_restore_and_export_one_reply(self):
        p = self.page
        p.evaluate("""Object.defineProperty(navigator, 'clipboard', {
            value:{writeText:async text=>window.copied=text}
        })""")
        original = "## Heading\n\n**original**\n\n`a + b`"
        self.ask("private question", original)
        p.click(".mt-copy")
        self.assertEqual(p.evaluate("window.copied"), original)
        more = p.locator(".mt-reply-heading .mt-more")
        more.click()
        p.keyboard.press("Escape")
        expect(more).to_be_focused()
        more.click()
        p.click(".mt-edit")
        p.fill("#messageEditor textarea", "**edited**")
        p.click(".mt-save")
        expect(p.locator(".reply")).to_have_text("**edited**")
        expect(p.locator(".mt-reply-heading .mt-edited")).to_be_visible()
        more.click()
        p.click(".mt-single")
        output = self.download("md").read_text(encoding="utf-8")
        self.assertIn("**edited**", output)
        self.assertNotIn("private question", output)
        self.assertNotIn("original", output)
        p.reload()
        expect(p.locator(".reply")).to_have_text("**edited**")
        more.click()
        p.click(".mt-edit")
        p.click(".mt-restore")
        expect(p.locator(".reply")).to_have_text(original)
        p.click(".mt-question .mt-more")
        p.click(".mt-edit")
        p.fill("#messageEditor textarea", "edited question")
        p.click(".mt-save")
        expect(p.locator(".mt-question .prompt")).to_have_text("edited question")
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(self.a.read_text(encoding="utf-8"), self.source)

    def test_selected_raw_markdown_and_full_navigable_html(self):
        p = self.page
        self.ask("first question", "**first reply**")
        self.another()
        p.locator(".file-tab").last.click()
        self.ask(
            "second question",
            "## Next\n\nsecond reply <script>window.injected=1</script>",
        )
        p.click("#exportChat")
        expect(p.locator(".mt-row")).to_have_count(4)
        p.click(".mt-clear")
        expect(p.locator(".mt-download")).to_be_disabled()
        p.locator(".mt-row").nth(1).click()
        p.locator(".mt-row").nth(2).click()
        md = self.download("md").read_text(encoding="utf-8")
        self.assertIn("**first reply**", md)
        self.assertIn("second question", md)
        self.assertNotIn("first question", md)
        self.assertNotIn("second reply", md)
        p.click("#exportChat")
        p.fill(".mt-search", "second")
        expect(p.locator(".mt-count")).to_contain_text("2 / 4")
        p.click(".mt-all")
        p.fill(".mt-search", "")
        p.click(".mt-all")
        path = self.download("html")
        raw = path.read_text(encoding="utf-8")
        for secret in [self.w.token, str(self.home), self.source, "private</p>"]:
            self.assertNotIn(secret, raw)
        view = self.browser.new_page(offline=True)
        self.addCleanup(view.close)
        view.on("pageerror", lambda exc: self.errors.append(str(exc)))
        view.goto(path.as_uri())
        expect(view.locator("main article")).to_have_count(4)
        self.assertIsNone(view.evaluate("window.injected"))
        view.locator('#index a[href="#msg-4"]').click()
        expect(view.locator("#msg-4 .body")).to_contain_text("second reply")
        view.fill("#search", "first")
        expect(view.locator("main article:visible")).to_have_count(2)
        view.select_option("#role", "assistant")
        expect(view.locator("main article:visible")).to_have_count(1)
        expect(view.locator("main article:visible strong")).to_have_text("first reply")
        view.click("#reset")
        view.select_option("#file", self.b.name)
        expect(view.locator("main article:visible")).to_have_count(2)
        view.set_viewport_size(dict(width=375, height=700))
        self.assertTrue(
            view.evaluate("document.documentElement.scrollWidth<=innerWidth")
        )
