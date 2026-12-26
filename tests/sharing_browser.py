"""Shared file and web controls, including the event log, with no live network."""

import json
import shlex
import sys
from unittest.mock import patch

from playwright.sync_api import expect

from tests.workspace_browser import WorkspaceBrowserCase


class SharingBrowserTests(WorkspaceBrowserCase):
    def setUp(self):
        # Shared files and web search do not require Python or Bash.
        with patch("sandbox_runner.backend", return_value=None):
            super().setUp()
        self.folder = self.home.parent / "共享笔记 01"
        self.folder.mkdir()
        self.folder = self.folder.resolve()
        self.page.evaluate("""Object.defineProperty(navigator, 'clipboard',
            {value:{writeText:async s=>{window.copied = s}}})""")

    def choose(self):
        with patch("workspace.choose_shared_folder", return_value=self.folder):
            self.page.click("#agentPickShared")
            expect(self.page.locator("#agentSharedPath")).to_have_text(str(self.folder))

    def save(self):
        self.page.click("#agentSave")
        expect(self.page.locator("#agentSettingsDialog")).to_be_hidden()

    def test_picker_cancel_restore_and_per_file_access(self):
        p = self.page
        self.another()
        p.click("#agentSettings")
        expect(p.locator("#agentShared")).not_to_be_checked()
        expect(p.locator("#agentWeb")).not_to_be_checked()
        expect(p.locator("#agentPython")).to_be_disabled()
        p.check("#agentShared")
        path = p.locator("#agentSharedPath")
        default = path.text_content()
        self.assertTrue(default)
        expect(p.locator("#agentDefaultShared")).to_be_disabled()
        self.choose()
        with patch("workspace.choose_shared_folder", return_value=None):
            p.click("#agentPickShared")
            expect(p.locator("#agentPickShared")).to_be_enabled()
        expect(path).to_have_text(str(self.folder))
        p.click("#agentCopyShared")
        self.assertEqual(p.evaluate("window.copied"), str(self.folder))
        p.click("#agentDefaultShared")
        expect(path).to_have_text(default)
        p.keyboard.press("Escape")
        p.click("#agentSettings")
        expect(p.locator("#agentShared")).not_to_be_checked()
        p.check("#agentShared")
        self.choose()
        p.check("#agentWeb")
        expect(p.locator("#agentCombinedWarning")).to_be_visible()
        self.save()
        expect(p.locator("#agentSummary")).to_contain_text("共享文件夹 · 网页搜索")
        p.locator(".file-tab").last.click()
        expect(p.locator("#agentSummary")).to_have_text("独立会话 · 工具关闭")
        p.reload()
        p.locator(".file-tab").first.click()
        p.click("#agentSettings")
        expect(path).to_have_text(str(self.folder))
        expect(p.locator("#agentWeb")).to_be_checked()
        with patch("workspace.reveal_folder") as reveal:
            with p.expect_response(lambda r: r.url.endswith("/action")):
                p.click("#agentRevealShared")
            reveal.assert_called_once_with(self.folder)
        p.set_viewport_size(dict(width=320, height=580))
        dialog = p.locator("#agentSettingsDialog")
        self.assertTrue(dialog.evaluate("e => e.scrollWidth <= e.clientWidth"))
        expect(p.locator("#agentSave")).to_be_in_viewport()
        p.uncheck("#agentShared")
        expect(path).to_be_hidden()
        expect(p.locator("#agentCombinedWarning")).to_be_hidden()
        self.save()
        expect(p.locator("#agentSummary")).to_have_text("独立会话 · 网页搜索")
        self.model.assert_not_called()

    def test_access_change_warns_before_resetting_connected_session(self):
        p = self.page
        p.click("#agentSettings")
        p.check("#agentSession")
        self.save()

        def connect(*args, session, **kwargs):
            session["id"] = "12345678-1234-1234-1234-123456789012"
            return dict(answer="已连接。")

        self.model.side_effect = connect
        p.fill("#query", "解释 ABC")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_contain_text("已连接。")
        p.click("#agentSettings")
        expect(p.locator("#agentReset")).to_be_enabled()
        p.check("#agentWeb")
        expect(p.locator("#agentSessionWarning")).to_be_visible()
        p.uncheck("#agentWeb")
        expect(p.locator("#agentSessionWarning")).to_be_hidden()
        p.check("#agentShared")
        self.choose()
        expect(p.locator("#agentSessionWarning")).to_be_visible()
        self.save()
        p.click("#agentSettings")
        expect(p.locator("#agentReset")).to_be_disabled()
        expect(p.locator("#agentSession")).to_be_checked()
        expect(p.locator("#agentSessionWarning")).to_be_hidden()
        expect(p.locator(".reply")).to_contain_text("已连接。")

    def shared_write(self, name):
        p = self.page
        p.click("#agentSettings")
        p.check("#agentShared")
        self.choose()
        self.save()
        content = "# 摘要\n\n<em>文本</em>\n"
        args = dict(path=name, text=content)
        noop = dict(op="none", text="", query="", color="")
        self.model.side_effect = [
            dict(
                answer="将摘要写入共享目录。",
                canvasAction=noop,
                tool=dict(
                    name="shared_write", code=json.dumps(args, ensure_ascii=False)
                ),
            ),
            dict(
                answer="已保存摘要。",
                canvasAction=noop,
                tool=dict(name="none", code=""),
            ),
        ]
        p.fill("#query", "写一份摘要到共享目录的 " + name)
        p.click("#agentAction")
        expect(p.locator(".reply")).to_contain_text("已保存摘要")
        self.assertEqual((self.folder / name).read_text(encoding="utf-8"), content)
        self.assertEqual(self.a.read_text(encoding="utf-8"), self.source)
        expect(p.locator(".file-link")).to_have_text(str(self.folder / name))
        return content

    def test_shared_act_writes_file_and_logs_parameters(self):
        p = self.page
        content = self.shared_write("summary.md")
        p.click(".job-log")
        p.select_option("#agentLogType", "shared")
        rows = p.locator("#agentLogEvents details:visible")
        expect(rows).to_have_count(2)
        expect(rows.first).to_contain_text("已新建")
        expect(rows.last).to_contain_text("summary.md")
        rows.last.locator("summary").click()
        expect(rows.last).to_contain_text(str(self.folder))
        expect(rows.last).to_contain_text(content)
        expect(rows.last.locator("em")).to_have_count(0)
        rows.last.get_by_role("button", name="复制内容").click()
        payload = json.loads(p.evaluate("window.copied"))
        self.assertEqual(payload["text"], content)
        self.assertEqual(payload["action"], "shared_write")
        p.select_option("#agentLogType", "tool")
        expect(rows.last).to_contain_text("写入")

    def test_receipt_link_and_context_menu(self):
        p = self.page
        folder = self.folder / "Alon's notes"
        folder.mkdir()
        path = folder / "摘要 #1 $(date).md"
        self.shared_write(path.relative_to(self.folder).as_posix())
        link = p.get_by_role("link", name=str(path))
        menu = p.locator(".file-menu")
        expect(link).to_be_visible()
        with patch("file_links._launch") as launch:
            with p.expect_response(lambda r: r.url.endswith("/action")):
                link.click()
            launch.assert_called_once_with(path, "open_file")
            link.click(button="right")
            expect(menu).to_be_visible()
            with p.expect_response(lambda r: r.url.endswith("/action")):
                menu.get_by_text("用文本编辑器打开").click()
            launch.assert_called_with(path, "edit_file")
            expect(menu).to_be_hidden()
            p.locator(".file-more").click()
            with p.expect_response(lambda r: r.url.endswith("/action")):
                menu.get_by_role("menuitem").nth(2).click()
            launch.assert_called_with(path, "reveal_file")
            self.assertEqual(launch.call_count, 3)
        for label, target in [
            ("复制完整路径", path),
            ("复制终端文件路径", path),
            ("复制终端目录路径", folder),
            (
                "复制 PowerShell 切换目录命令"
                if sys.platform == "win32"
                else "复制 cd 命令",
                folder,
            ),
        ]:
            link.click(button="right")
            with p.expect_response(lambda r: r.url.endswith("/action")):
                menu.get_by_text(label, exact=True).click()
            value = p.evaluate("window.copied")
            if label == "复制完整路径":
                self.assertEqual(value, str(path))
            elif sys.platform == "win32":
                self.assertEqual(
                    value,
                    ("Set-Location -LiteralPath " if "PowerShell" in label else "")
                    + "'"
                    + str(target).replace("'", "''")
                    + "'",
                )
            else:
                self.assertEqual(
                    shlex.split(value),
                    (["cd"] if "cd" in label else []) + [str(target)],
                )
        link.press("Shift+F10")
        expect(menu).to_be_visible()
        p.keyboard.press("ArrowDown")
        expect(menu.get_by_text("用文本编辑器打开")).to_be_focused()
        p.keyboard.press("Escape")
        expect(menu).to_be_hidden()
        expect(link).to_be_focused()
        p.set_viewport_size(dict(width=340, height=575))
        p.locator(".file-more").click()
        expect(menu).to_be_in_viewport(ratio=1)
        p.keyboard.press("Escape")
        p.reload()
        expect(link).to_be_visible()
        path.unlink()
        with patch("file_links._launch") as launch:
            link.click()
            expect(p.locator("#alert")).to_contain_text("找不到")
            launch.assert_not_called()

    def test_web_log_filter_and_errors(self):
        p = self.page
        key = next(iter(self.w.docs))
        events = [
            (
                "web.request",
                dict(action="search", queries=["甲", "乙"], status="started"),
            ),
            (
                "web.result",
                dict(action="search", queries=["甲", "乙"], status="completed"),
            ),
            ("web.request", dict(action="open_page", url="https://example.org/")),
            (
                "web.result",
                dict(action="open_page", url="https://example.org/", status="failed"),
            ),
            (
                "shared.result",
                dict(
                    action="shared_read",
                    path="a.txt",
                    status="error",
                    message="无法读取",
                ),
            ),
            ("info", "其他任务"),
        ]
        for kind, data in events:
            self.w.journal.append(key, "demo", kind, data)
        p.click("#agentLog")
        rows = p.locator("#agentLogEvents details:visible")
        p.select_option("#agentLogType", "tool")
        expect(rows).to_have_count(5)
        p.select_option("#agentLogType", "web")
        expect(rows).to_have_count(4)
        expect(rows.last).to_contain_text("甲、乙")
        expect(rows.first).to_contain_text("失败")
        rows.first.locator("summary").click()
        expect(rows.first).to_contain_text("网址")
        rows.first.get_by_role("button", name="复制内容").click()
        self.assertEqual(json.loads(p.evaluate("window.copied")), events[3][1])
        p.select_option("#agentLogType", "error")
        expect(rows).to_have_count(2)
        p.fill("#agentLogSearch", "a.txt")
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text("无法读取")
