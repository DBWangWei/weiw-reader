"""Model selection in a temporary workspace with a stub CLI and no API traffic."""

import json
from unittest.mock import patch

from playwright.sync_api import expect

from tests.workspace_browser import WorkspaceBrowserCase
from workspace import Workspace

KEY = "sk-synthetic-browser-test"
FLASH = "deepseek-flash"
PRO = "deepseek-v4-pro"


class ModelBrowserTests(WorkspaceBrowserCase):
    workspace_class = Workspace

    def setUp(self):
        env = patch("deepseek_client.os", environ={"DEEPSEEK_API_KEY": KEY})
        self.env = env.start().environ
        self.addCleanup(env.stop)
        transport = patch("deepseek_client._request")
        self.post = transport.start()
        self.addCleanup(transport.stop)
        message = dict(
            role="assistant",
            content=json.dumps(
                dict(answer="模拟回答", signals=[], tool=dict(name="none", code=""))
            ),
        )
        self.post.return_value = dict(
            choices=[dict(message=message, finish_reason="stop")],
            usage=dict(total_tokens=42),
        )
        with (
            patch("sandbox_runner.backend", return_value="测试沙箱"),
            patch("codex_client.configured_model", return_value="gpt-example"),
        ):
            super().setUp()
        self.select_model = self.page.get_by_role("combobox", name="对话模型")

    def save(self, model):
        p = self.page
        with p.expect_response(lambda r: r.url.endswith("/action")) as receipt:
            p.click("#agentSave")
        body = receipt.value.request.post_data_json
        self.assertEqual(body["action"], "agentSettings")
        self.assertEqual(body["model"], model)
        expect(p.locator("#agentSettingsDialog")).to_be_hidden()
        return body

    def test_default_switches_for_all_models_and_visible_model_button(self):
        p = self.page
        label = p.locator("#connection")
        expect(label).to_have_text("DeepSeek Flash")
        label.click()
        expect(self.select_model).to_have_value(FLASH)
        for model in (FLASH, PRO, "codex"):
            self.select_model.select_option(model)
            for name in (
                "Session",
                "Shared",
                "Python",
                "Bash",
                "PythonNetwork",
                "Auto",
            ):
                expect(p.locator("#agent" + name)).to_be_checked()
            for name in ("Web", "BashNetwork"):
                expect(p.locator("#agent" + name)).not_to_be_checked()
            expect(p.locator("#agentCombinedWarning")).to_be_visible()
        self.save("codex")
        expect(label).to_contain_text("Codex")
        expect(label.locator("small")).to_have_text("gpt-example")
        p.get_by_role("tab", name="教 Agent").click()
        expect(label).to_be_visible()
        label.click()
        self.select_model.select_option(PRO)
        self.save(PRO)
        expect(label).to_have_text("DeepSeek V4 Pro")
        p.get_by_role("tab", name="对话", exact=True).click()
        expect(label).to_have_text("DeepSeek V4 Pro")
        self.post.assert_not_called()
        self.model.assert_not_called()

    def test_check_connection_sends_no_document_and_does_not_save(self):
        p = self.page
        p.click("#agentSettings")
        check = p.locator("#agentModelCheck")
        expect(self.select_model).to_have_value(FLASH)
        self.select_model.select_option(PRO)
        self.post.return_value = dict(data=[dict(id=FLASH)])
        check.click()
        expect(p.locator("#agentModelResult")).to_contain_text("认证成功")
        self.post.assert_called_once_with(KEY)
        p.keyboard.press("Escape")
        expect(p.locator("#connection")).to_have_text("DeepSeek Flash")
        self.assertNotIn(KEY, p.content())
        self.model.assert_not_called()

    def test_missing_key_blocks_saved_choice_without_silent_fallback(self):
        p = self.page
        p.click("#agentSettings")
        expect(self.select_model).to_have_value(FLASH)
        expect(self.select_model.locator("option")).to_have_text(
            ["Codex", "DeepSeek Flash", "DeepSeek V4 Pro"]
        )
        self.select_model.select_option(PRO)
        self.save(PRO)
        self.env.clear()
        p.reload()
        p.set_viewport_size(dict(width=320, height=580))
        expect(p.locator("#connection")).to_have_text("DeepSeek V4 Pro")
        for control in ("#connection", "#agentLog", "#agentSettings", "#submitChat"):
            expect(p.locator(control)).to_be_in_viewport(ratio=1)
        p.click("#agentSettings")
        expect(self.select_model).to_have_value(PRO)
        for model in (FLASH, PRO):
            expect(
                self.select_model.locator(f'option[value="{model}"]')
            ).to_be_disabled()
        expect(p.locator("#agentModelKey")).to_contain_text("DEEPSEEK_API_KEY")
        expect(p.locator("#agentSave")).to_be_disabled()
        expect(p.locator("#agentSave")).to_be_in_viewport()
        dialog = p.locator("#agentSettingsDialog")
        self.assertTrue(dialog.evaluate("e => e.scrollWidth <= e.clientWidth"))
        expect(dialog.locator("input:not([type=checkbox]),textarea")).to_have_count(0)
        self.select_model.select_option("codex")
        self.save("codex")
        expect(p.locator("#connection")).to_contain_text("Codex")
        self.post.assert_not_called()
        self.model.assert_not_called()

    def test_per_file_web_preference_and_independent_network_grants(self):
        p = self.page
        self.another()
        p.click("#agentSettings")
        self.select_model.select_option("codex")
        for switch in ("agentSession", "agentPythonNetwork", "agentBash", "agentAuto"):
            p.uncheck("#" + switch)
        p.check("#agentWeb")
        self.save("codex")
        p.click("#agentSettings")
        self.select_model.select_option(FLASH)
        web = p.locator("#agentWeb")
        expect(web).to_be_disabled()
        expect(web).not_to_be_checked()
        expect(p.locator("#agentWebHelp")).to_contain_text("尚未接入 DeepSeek 网页搜索")
        p.check("#agentShared")
        warning = p.locator("#agentCombinedWarning")
        expect(warning).to_be_hidden()
        self.select_model.select_option("codex")
        expect(web).to_be_checked()
        expect(warning).to_be_visible()
        self.select_model.select_option(FLASH)
        expect(warning).to_be_hidden()
        p.check("#agentPython")
        p.check("#agentPythonNetwork")
        p.click("#agentNetworkConfirm")
        expect(warning).to_be_visible()
        p.uncheck("#agentShared")
        body = self.save(FLASH)
        self.assertTrue(body["web"] and body["pythonNetwork"])
        self.assertEqual(body["networkConfirmed"], ["pythonNetwork"])
        expect(p.locator("#agentSummary")).to_have_text("独立会话 · Python (requests)")
        p.locator(".file-tab").last.click()
        expect(p.locator("#connection")).to_have_text("DeepSeek Flash")
        expect(p.locator("#agentSummary")).to_contain_text("持续会话")
        p.locator(".file-tab").first.click()
        p.reload()
        expect(p.locator("#connection")).to_have_text("DeepSeek Flash")
        p.click("#agentSettings")
        expect(self.select_model).to_have_value(FLASH)
        expect(web).not_to_be_checked()
        expect(p.locator("#agentPythonNetwork")).to_be_checked()
        p.uncheck("#agentPython")
        self.save(FLASH)
        expect(p.locator("#agentSummary")).to_have_text("独立会话 · 工具关闭")
        p.click("#agentSettings")
        self.select_model.select_option("codex")
        expect(web).to_be_checked()
        self.save("codex")
        expect(p.locator("#agentSummary")).to_have_text("独立会话 · 网页搜索")
        self.post.assert_not_called()
        self.model.assert_not_called()

    def test_switch_starts_fresh_session_and_keeps_attributed_history(self):
        p = self.page
        p.click("#agentSettings")
        self.select_model.select_option(FLASH)
        expect(p.locator("#agentModelHelp")).to_contain_text("文档上下文")
        expect(p.locator("#agentModelHelp")).to_contain_text("DeepSeek")
        expect(p.locator("#agentModelHelp")).to_contain_text("API 费用")
        p.check("#agentSession")
        self.save(FLASH)

        def ask(question, model):
            replies = p.locator(".reply")
            count = replies.count()
            p.fill("#query", question)
            with p.expect_response(lambda r: r.url.endswith("/action")) as receipt:
                p.click("#submitChat")
            self.assertEqual(receipt.value.request.post_data_json["model"], model)
            expect(replies).to_have_count(count + 1)
            key, payload = self.post.call_args.args
            self.assertEqual(key, KEY)
            self.assertEqual(payload["model"], model)
            return payload["messages"][0]["content"]

        first = ask("只在第一轮出现的暗号", FLASH)
        self.assertIn("只在第一轮出现的暗号", ask("继续", FLASH))
        p.click("#agentSettings")
        expect(p.locator("#agentSessionState")).to_contain_text("本机")
        expect(p.locator("#agentReset")).to_be_enabled()
        self.select_model.select_option(PRO)
        expect(p.locator("#agentSessionState")).to_contain_text("不会自动发给新模型")
        expect(p.locator("#agentReset")).to_be_disabled()
        self.save(PRO)
        expect(p.locator(".reply")).to_have_count(2)
        p.click("#agentSettings")
        expect(p.locator("#agentReset")).to_be_disabled()
        p.keyboard.press("Escape")
        latest = ask("换模型后再问", PRO)
        self.assertNotIn("只在第一轮出现的暗号", latest)
        self.assertNotIn("模拟回答", latest)
        expect(p.locator(".mt-reply-heading .result")).to_have_text(
            ["DeepSeek Flash", "DeepSeek Flash", "DeepSeek V4 Pro"]
        )
        for kind in ("md", "html"):
            p.click("#exportChat")
            p.click(".mt-all")
            p.select_option(".mt-format", kind)
            with p.expect_download() as download:
                p.click(".mt-download")
            exported = download.value.path().read_text(encoding="utf-8")
            self.assertIn("DeepSeek Flash", exported)
            self.assertIn("DeepSeek V4 Pro", exported)
            self.assertNotIn(KEY, exported)
        p.locator(".job-log").first.click()
        log = p.locator("#agentLogEvents")
        expect(log).to_contain_text("开始调用")
        expect(log).to_contain_text("调用结束")
        expect(log).to_contain_text("42 tokens")
        expect(log).to_contain_text("DeepSeek Flash")
        expect(log).not_to_contain_text("DeepSeek V4 Pro")
        p.select_option("#agentLogType", "request")
        expect(log.locator(".copy-prompt")).to_have_attribute(
            "title", "复制本轮发给 DeepSeek Flash 的完整提示词"
        )
        log.locator("details:visible summary").click()
        self.assertEqual(log.locator(".log-prompt").text_content(), first)
        self.assertNotIn(KEY, p.content())
        self.model.assert_not_called()
