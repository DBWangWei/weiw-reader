"""Teaching starts in chat. A reviewed relationship alone enters the local map."""

import json
import threading
from unittest.mock import patch

from playwright.sync_api import expect

from tests.workspace_browser import WorkspaceBrowserCase

CANDIDATE = {
    "from": "单调不减",
    "relation": "保证",
    "to": "此后不再回落",
    "reason": "往后的项不小于这一项。",
    "boundary": "只讨论单调的区间。",
}


class TeachBrowser(WorkspaceBrowserCase):
    def say(self, text, answer):
        p = self.page
        self.model.return_value = {"answer": answer, "connection": CANDIDATE}
        p.fill("#query", text)
        p.press("#query", "Enter")
        expect(p.locator(".reply:visible").last).to_have_text(answer)
        return json.loads(self.model.call_args.args[0].splitlines()[-1])

    def test_mode_tabs_keep_drafts_and_lesson_stage_by_document(self):
        self.another()
        p = self.page
        chat = p.get_by_role("tab", name="对话", exact=True)
        teach = p.get_by_role("tab", name="教 Agent")
        query = p.locator("#query")
        expect(p.get_by_role("tablist").get_by_role("tab")).to_have_count(2)
        expect(chat).to_have_attribute("aria-selected", "true")
        query.fill("问题甲")
        chat.press("ArrowRight")
        expect(teach).to_be_focused()
        expect(teach).to_have_attribute("aria-selected", "true")
        expect(query).to_have_value("")
        self.say("讲第一步", "下一步呢？")
        p.click('[data-teach="rebuild"]')
        query.fill("重讲甲")
        teach.press("Home")
        expect(chat).to_be_focused()
        expect(query).to_have_value("问题甲")
        expect(p.locator("#canvas")).to_be_visible()
        p.locator(".file-tab").last.click()
        expect(query).to_have_value("")
        query.fill("问题乙")
        chat.press("End")
        expect(query).to_have_value("")
        query.fill("讲解乙")
        p.locator(".file-tab").first.click()
        expect(query).to_have_value("问题甲")
        teach.click()
        teach.press("Enter")
        expect(query).to_have_value("重讲甲")
        expect(p.locator("#recallCover")).to_be_visible()
        p.click("#reopenMaterial")
        expect(p.locator(".reply:visible")).to_have_text("下一步呢？")
        p.locator(".file-tab").last.click()
        expect(query).to_have_value("讲解乙")
        teach.press("ArrowLeft")
        expect(query).to_have_value("问题乙")
        expect(chat).to_be_focused()
        chat.press("Tab")
        expect(p.locator("#connection")).to_be_focused()
        self.model.assert_called_once()

    def test_chat_citations_stay_with_the_question(self):
        self.another()
        p = self.page
        self.select("ABC")
        p.fill("#query", "解释一下")
        p.press("#query", "Enter")
        expect(p.locator(".reply")).to_have_text("DEF GHI")
        self.select("GHI", ".reply")
        p.click("#references summary")
        p.check("#referenceList input")
        p.fill("#query", "对比两个文件")
        p.click("#teachToggle")
        expect(p.locator("#quote")).to_be_hidden()
        expect(p.locator("#references")).to_be_hidden()
        self.select("分析")
        with p.expect_response(lambda r: r.url.endswith("/action")) as sent:
            self.say("先看标题", "它指什么？")
        body = sent.value.request.post_data_json
        self.assertEqual(body["refs"], [])
        self.assertNotIn("answerId", body)
        self.assertEqual(body["selection"]["text"], "分析")
        p.click("#exitLesson")
        expect(p.locator("#query")).to_have_value("对比两个文件")
        expect(p.locator("#quoteText")).to_have_text("GHI")
        p.click("#references summary")
        expect(p.locator("#referenceList input")).to_be_checked()

    def test_rejected_send_restores_only_the_original_mode(self):
        p = self.page
        pending = []
        p.route("**/action", lambda route: pending.append(route))
        p.click("#teachToggle")
        p.click('[data-teach="hint"]')
        p.fill("#query", "还没发出去的讲解")
        with p.expect_request("**/action"):
            p.click("#submitChat")
        p.click("#exitLesson")
        p.fill("#query", "继续写的问题")
        pending[0].fulfill(status=409, json={"error": "提交失败"})
        expect(p.locator("#alert")).to_contain_text("提交失败")
        expect(p.locator("#query")).to_have_value("继续写的问题")
        p.click("#teachToggle")
        expect(p.locator("#query")).to_have_value("还没发出去的讲解")
        expect(p.locator('[data-teach="hint"]')).to_have_attribute(
            "aria-pressed", "true"
        )
        self.model.assert_not_called()

    def test_mode_header_stays_visible_at_narrow_widths_and_offline(self):
        p = self.page
        self.another()
        self.w.codex_model = "test-codex-model"
        self.w.agents[next(iter(self.w.agents))]["model"] = "deepseek-v4-pro"
        p.reload()
        model = p.locator("#connection")
        for width, height in [(320, 580), (375, 812), (821, 700), (1280, 800)]:
            p.set_viewport_size(dict(width=width, height=height))
            positions = []
            for mode in ("#exitLesson", "#teachToggle"):
                p.click(mode)
                expect(model).to_have_text("DeepSeek V4 Pro")
                for control in (
                    "#exitLesson",
                    "#teachToggle",
                    "#connection",
                    "#agentSettings",
                    "#submitChat",
                ):
                    expect(p.locator(control)).to_be_in_viewport(ratio=1)
                self.assertTrue(
                    p.evaluate("""() => ['aside','.chat-title','#connection'].every(s=>{
                  const e=document.querySelector(s);
                  return e.scrollWidth<=e.clientWidth && getComputedStyle(e).textOverflow!=='ellipsis';
                })""")
                )
                boxes = [
                    p.locator(s).bounding_box() for s in ("#exitLesson", "#teachToggle")
                ]
                self.assertEqual(boxes[0]["y"], boxes[1]["y"])
                self.assertLessEqual(boxes[0]["x"] + boxes[0]["width"], boxes[1]["x"])
                positions.append(boxes)
            self.assertEqual(*positions)
        model.press("Enter")
        expect(p.locator("#agentSettingsDialog")).to_be_visible()
        p.keyboard.press("Escape")
        p.set_viewport_size(dict(width=320, height=580))
        p.route("**/updates?*", lambda route: route.abort())
        expect(p.locator("#connectionState")).to_have_text("已断开")
        p.click("#exitLesson")
        expect(model).to_have_text("DeepSeek V4 Pro")
        expect(model).to_be_in_viewport(ratio=1)
        p.locator(".file-tab").last.click()
        expect(model).to_have_text("Codex test-codex-model")
        expect(model.locator("small")).to_be_in_viewport(ratio=1)
        self.assertIn("test-codex-model", model.get_attribute("title"))
        expect(p.locator("#connectionState")).to_have_text("已断开")
        p.unroute("**/updates?*")
        expect(p.locator("#connectionState")).to_be_empty()
        expect(model).to_have_text("Codex test-codex-model")
        self.model.assert_not_called()

    def test_tab_adopts_only_the_current_example_as_an_editable_draft(self):
        p = self.page
        self.another()
        query, fill = p.locator("#query"), p.locator("#fillLessonExample")
        p.click("#teachToggle")
        for stage in ("explain", "hint", "rebuild", "transfer"):
            query.fill("")
            p.click(f'[data-teach="{stage}"]')
            expect(query).to_be_focused()
            expect(query).to_have_value("")
            expect(fill).to_be_visible()
            expect(fill).to_contain_text("Tab")
            example = query.get_attribute("placeholder")
            self.assertIn("…", example)
            self.assertNotIn("不看材料", example)
            p.keyboard.press("Tab")
            expect(query).to_be_focused()
            expect(query).to_have_value(example)
            expect(fill).to_be_hidden()
            expect(p.locator("#submitChat")).to_be_enabled()
            p.keyboard.insert_text("单调不减")
            draft = example.replace("…", "单调不减", 1)
            expect(query).to_have_value(draft)
            p.keyboard.press("Tab")
            expect(p.locator("#submitChat")).to_be_focused()
        p.click('[data-teach="hint"]')
        expect(query).to_have_value(draft)
        query.fill("")
        example = query.get_attribute("placeholder")
        fill.click()
        expect(query).to_be_focused()
        p.locator(".file-tab").last.click()
        expect(query).to_have_value("")
        expect(fill).to_be_hidden()
        p.locator(".file-tab").first.click()
        expect(query).to_have_value(example)
        self.model.assert_not_called()
        query.press("Enter")
        expect(p.locator(".reply")).to_have_text("DEF GHI")
        payload = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertEqual(payload["instruction"], example)
        self.assertEqual(payload["teaching"]["stage"], "hint")

    def test_example_keeps_normal_tab_navigation_and_ime_input(self):
        p = self.page
        query = p.locator("#query")
        p.click("#teachToggle")
        query.press("Shift+Tab")
        expect(query).not_to_be_focused()
        query.focus()
        self.assertTrue(
            query.evaluate("""el => [
            {isComposing:true}, {keyCode:229}, {ctrlKey:true}, {altKey:true}, {metaKey:true}
        ].every(flags => el.dispatchEvent(new KeyboardEvent('keydown',
            {key:'Tab',cancelable:true,...flags})))""")
        )
        query.dispatch_event("compositionstart")
        query.press("Tab")
        query.dispatch_event("compositionend")
        expect(query).to_have_value("")
        query.fill(" ")
        p.click('[data-teach="hint"]')
        query.press("Tab")
        expect(query).to_have_value(" ")
        expect(query).not_to_be_focused()
        query.fill("")
        p.click("#exitLesson")
        query.press("Tab")
        expect(query).not_to_be_focused()
        expect(query).to_have_value("")
        self.model.assert_not_called()

    def test_confirm_review_and_resume_across_restarts(self):
        p = self.page
        self.select("ABC")
        p.click("#teachToggle")
        expect(p.locator("#teachWelcome")).to_be_visible()
        expect(p.locator("#agentAction")).to_be_hidden()
        first = self.say("单调不减，所以不会掉出去。", "哪一项先进去？")
        self.assertEqual(first["selected"], "ABC")
        self.assertEqual(first["teaching"], {"turns": [], "stage": "explain"})
        expect(p.locator("#learningGraph")).to_contain_text("0")
        p.click(".keep-connection")
        expect(p.locator("#learningMap [name=relation]")).to_have_value("保证")
        p.fill("#learningMap [name=relation]", "使得")
        p.click(".lm-save")
        expect(p.locator(".lm-edge")).to_contain_text("使得")
        p.click(".lm-review")
        expect(p.locator(".lm-quiz")).not_to_contain_text("使得")
        p.click(".lm-reveal")
        expect(p.locator(".lm-quiz")).to_contain_text("使得")
        p.click(".lm-back")
        p.click(".lm-locate")
        expect(p.locator(".reply")).to_be_visible()
        expect(p.locator(".teach-candidate")).to_contain_text("已收入知识图")
        expect(p.locator(".teach-candidate")).to_contain_text("使得")
        p.click(".keep-connection")
        expect(p.locator("#learningMap [name=relation]")).to_have_value("使得")
        p.fill("#learningMap [name=relation]", "能够保证")
        p.click(".lm-save")
        expect(p.locator(".lm-edge")).to_have_count(1)
        expect(p.locator(".lm-edge")).to_contain_text("能够保证")
        p.keyboard.press("Escape")
        p.click('[data-teach="hint"]')
        more = self.say("帮我区分这两点", "选最小性，还是单调性？")
        self.assertEqual(more["teaching"]["turns"][0]["partner"], "哪一项先进去？")
        self.assertEqual(more["teaching"]["stage"], "hint")
        p.click('[data-teach="rebuild"]')
        expect(p.locator("#canvas")).not_to_be_visible()
        expect(p.locator(".reply:visible")).to_have_count(0)
        retell = self.say("先用最小性。", "然后呢？")
        self.assertEqual(retell["teaching"], {"stage": "rebuild", "turns": []})
        p.click("#newLesson")
        expect(p.locator(".reply:visible")).to_have_count(0)
        p.click('[data-teach="transfer"]')
        self.assertEqual(
            self.say("换个情形", "试改第一项。")["teaching"],
            {"stage": "transfer", "turns": []},
        )
        p.reload()
        expect(p.locator(".resume-lesson")).to_have_count(4)
        p.locator(".resume-lesson").first.click()
        expect(p.locator(".reply:visible")).to_have_count(3)
        p.click("#learningGraph")
        p.click(".lm-details")
        expect(p.locator(".lm-student")).to_contain_text("单调不减")
        expect(p.locator(".lm-source")).to_have_text("ABC")
        p.click(".lm-edit")
        p.fill("[name=boundary]", "没有单调性时不一定成立。")
        p.click(".lm-save")
        p.click(".lm-details")
        expect(p.locator(".lm-boundary")).to_contain_text("没有单调性")
        p.once("dialog", lambda d: d.accept())
        p.click(".lm-delete")
        expect(p.locator(".lm-empty")).to_be_visible()
        p.keyboard.press("Escape")
        expect(p.locator(".teach-candidate").first).to_contain_text("待你核对")
        p.click("#exitLesson")
        expect(p.locator("#agentAction")).to_be_visible()
        self.assertEqual(self.a.read_text(encoding="utf-8"), self.source)

    def test_error_allows_new_attempt(self):
        p = self.page
        p.click("#teachToggle")
        self.model.side_effect = ValueError()
        p.fill("#query", "我的解释")
        p.press("#query", "Enter")
        expect(p.locator("#messages .error")).to_be_visible()
        self.model.side_effect = None
        self.say("再次解释", "收到。")

    def test_pending_topic_does_not_block_other_tabs_or_topics(self):
        p = self.page
        self.another()
        p.click("#teachToggle")
        go = threading.Event()
        self.addCleanup(go.set)

        def delayed(*args, **kwargs):
            go.wait(10)
            return {"answer": "在等你说下一步。"}

        self.model.side_effect = delayed
        p.fill("#query", "第一句")
        p.press("#query", "Enter")
        expect(p.locator(".progress")).to_be_visible()
        p.fill("#query", "慢慢写")
        expect(p.locator("#submitChat")).to_be_disabled()
        p.click("#newLesson")
        expect(p.locator("#submitChat")).to_be_enabled()
        p.locator(".file-tab").last.click()
        expect(p.locator("#agentAction")).to_be_visible()
        go.set()
        self.model.side_effect = None
        p.click("#teachToggle")
        self.say("第二个文件", "第二次回复")
        expect(p.locator("#messages article:visible")).to_have_count(1)
        p.locator(".file-tab").first.click()
        expect(p.locator("#query")).to_have_value("慢慢写")
        p.click("#exitLesson")
        expect(p.locator("#messages article:visible")).to_have_count(2)

    def test_mobile_manual_link_and_separate_document(self):
        p = self.page
        p.set_viewport_size(dict(width=375, height=820))
        p.click("#teachToggle")
        p.click("#learningGraph")
        p.click(".lm-add")
        for field in ("from", "to", "relation"):
            p.fill("#learningMap [name=" + field + "]", CANDIDATE[field])
        p.click(".lm-save")
        expect(p.locator(".lm-edge")).to_have_count(1)
        self.assertTrue(p.evaluate("document.documentElement.scrollWidth<=innerWidth"))
        p.click(".lm-close")
        with patch("workspace.choose_files", return_value=[self.b]):
            p.click("#openFile")
            expect(p.locator("#canvas")).to_contain_text("参考值")
        p.click("#teachToggle")
        p.click("#learningGraph")
        expect(p.locator(".lm-empty")).to_be_visible()
