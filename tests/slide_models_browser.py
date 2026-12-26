"""Optional browser coverage for the standalone picker. All URLs are intercepted."""

import os

from playwright.sync_api import expect, sync_playwright

from tests.test_slide_models import FLASH, KEY, PRO, SlideModelCase


class SlidePicker(SlideModelCase):
    def route(self, route):
        path = route.request.url.removeprefix("http://127.0.0.1")
        if path in ("/", "/offline"):
            if path == "/":
                boot = dict(self.reader.view(), token=self.reader.token)
                body = self.reader.document(boot)
            else:
                body = self.reader.output.read_bytes()
            route.fulfill(content_type="text/html; charset=utf-8", body=body)
        elif path == "/action":
            route.fulfill(json=self.reader.action(route.request.post_data_json))
        elif path.startswith("/updates?since="):
            route.fulfill(json=self.reader.view(path.split("=")[1]))
        else:
            route.abort()

    def test_picker_and_attributed_downloads(self):
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        browser = pw.chromium.launch(channel=os.getenv("WEIW_TEST_BROWSER"))
        self.addCleanup(browser.close)
        p = browser.new_page()
        p.route("**/*", self.route)
        p.goto("http://127.0.0.1/")
        picker = p.get_by_role("combobox", name="对话模型")
        brand = p.locator("#chatBrand")
        expect(picker).to_have_value(FLASH)
        expect(brand).to_have_text("DeepSeek Flash")
        expect(picker.locator("option")).to_have_text(
            ["Codex", "DeepSeek Flash", "DeepSeek V4 Pro"]
        )
        expect(p.locator("#slideModelHelp")).to_contain_text("DeepSeek Flash")
        expect(p.locator("#slideModelHelp")).to_contain_text("API 费用")
        p.fill("#query", "换个说法")
        with p.expect_response(lambda r: r.url.endswith("/action")) as receipt:
            p.press("#query", "Enter")
        self.assertEqual(receipt.value.request.post_data_json["model"], FLASH)
        expect(p.locator(".reply")).to_have_text("Flash reply")
        picker.select_option(PRO)
        expect(picker).to_be_enabled()
        expect(brand).to_have_text("DeepSeek V4 Pro")
        p.click("#historyTab")
        expect(brand).to_be_visible()
        p.click("#chatTab")
        self.env.clear()
        p.reload()
        expect(picker).to_have_value(PRO)
        expect(brand).to_have_text("DeepSeek V4 Pro")
        for model in (PRO, FLASH):
            expect(picker.locator(f'option[value="{model}"]')).to_be_disabled()
        expect(p.locator("#slideModelHelp")).to_contain_text("DEEPSEEK_API_KEY")
        self.assertNotIn(KEY, p.content())
        p.fill("#query", "draft")
        expect(p.locator("#submitChat")).to_be_disabled()
        expect(p.locator("#revMode")).to_be_disabled()
        p.set_viewport_size(dict(width=320, height=580))
        expect(brand).to_be_in_viewport(ratio=1)
        expect(p.locator("#hideDock")).to_be_in_viewport(ratio=1)
        expect(picker).to_be_in_viewport(ratio=1)
        expect(p.locator("#submitChat")).to_be_in_viewport(ratio=1)
        picker.select_option("codex")
        expect(p.locator("#submitChat")).to_be_enabled()
        expect(brand).to_have_text("Codex")
        expect(p.locator("#query")).to_have_value("draft")
        expect(p.locator(".pair > .message-heading")).to_contain_text("DeepSeek Flash")
        p.click(".citeAnswer")
        expect(p.locator("#locate")).to_contain_text("DeepSeek Flash")
        for fmt in ("md", "html"):
            p.click("#exportChat")
            p.click(".mt-replies")
            p.select_option(".mt-format", fmt)
            with p.expect_download() as download:
                p.click(".mt-download")
            text = download.value.path().read_text(encoding="utf-8")
            self.assertIn("DeepSeek Flash", text)
            self.assertNotIn("DeepSeek V4 Pro", text)
        p.goto("http://127.0.0.1/offline")
        p.click("#openDock")
        expect(p.locator("#slideModel")).to_have_count(0)
        self.codex.assert_not_called()
        self.deepseek.assert_called_once()
