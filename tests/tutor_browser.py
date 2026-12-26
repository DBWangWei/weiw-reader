"""Actual workspace UI with fake microphone, synthesizer and inference service."""

import json

from playwright.sync_api import expect

from tests.workspace_browser import WorkspaceBrowserCase


class TutorFlow(WorkspaceBrowserCase):
    def payload(self):
        return json.loads(self.model.call_args.args[0].splitlines()[-1])["teaching"]

    def turn(self, text, reply):
        self.model.return_value = {"answer": reply}
        self.page.fill("#query", text)
        self.page.press("#query", "Enter")
        expect(self.page.locator(".reply:visible").last).to_have_text(reply)

    def test_reverse_and_observe(self):
        p = self.page
        p.click("#teachToggle")
        p.click("#tutorSettings")
        p.select_option("select[name=audience]", "rigorous")
        p.fill("[name=goal]", "讨论尾段单调性")
        p.click("#tutorForm .primary")
        self.turn("从第二项起单调不减。", "我来试讲。")
        self.assertEqual(self.payload()["settings"]["goal"], "讨论尾段单调性")
        p.click("#retellLesson")
        p.press("#variant", "Tab")
        expect(p.locator("#variant")).to_have_value("如果从第二项起才单调不减呢？")
        expect(p.locator("#fillVariantExample")).to_be_hidden()
        self.assertEqual(self.model.call_count, 1)
        p.check("#challengeLesson")
        self.model.return_value = {
            "answer": "上确界总是极限？",
            "connection": {"from": "a", "to": "b", "relation": "r"},
        }
        p.click("#doRetell")
        expect(p.locator("#commentPrompt")).to_be_visible()
        self.assertEqual(self.payload()["stage"], "challenge")
        expect(p.locator(".challenge-note")).to_be_visible()
        expect(p.locator(".keep-connection")).to_have_count(1)
        p.press("#query", "Tab")
        expect(p.locator("#query")).to_have_value("我觉得你的推理在这一步有问题，因为…")
        self.assertEqual(self.model.call_count, 2)
        self.turn("2、1、1 就不行。", "应取尾段。")
        self.assertEqual(self.payload()["stage"], "comment")
        self.model.return_value = {"answer": "追问后补充｜举出了反例。"}
        p.click("#reviewLesson")
        expect(p.locator(".observer-review .reply")).to_contain_text("举出了反例")
        self.assertEqual(self.payload()["stage"], "review")
        self.assertEqual(
            [t["stage"] for t in self.payload()["turns"]],
            ["explain", "challenge", "comment"],
        )
        self.assertIn("评议员", self.model.call_args.args[0])
        p.reload()
        p.locator(".resume-lesson").last.click()
        expect(p.locator(".observer-review")).to_be_visible()
        self.assertEqual(self.a.read_text(), self.source)

    def test_transfer_memory_withdraw_and_schedule(self):
        self.another()
        p = self.page
        p.click("#teachToggle")
        p.click("#learningGraph")
        p.click(".lm-add")
        for k, v in [("from", "二分查找"), ("relation", "依赖"), ("to", "单调性")]:
            p.fill(f"#learningMap [name={k}]", v)
        p.click(".lm-save")
        p.click(".lm-review")
        p.click(".lm-reveal")
        p.click(".lm-rate.prompted")
        expect(p.locator(".lm-reminder")).to_contain_text("提示后讲清")
        p.click(".lm-close")
        p.click("#memoryShelf")
        p.click(".memory-add")
        expect(p.locator(".memory-forget")).to_have_count(1)
        p.check("#useMemory")
        p.click("#memoryDialog .primary")
        p.locator(".file-tab").last.click()
        p.click("#teachToggle")
        self.turn("找最小可行值，结果从假变真。", "想起了之前的查找。")
        self.assertEqual(self.payload()["memories"][0]["from"], "二分查找")
        p.click(".recall-evidence summary")
        expect(p.locator(".recall-evidence")).to_contain_text("单调性")
        p.click("#memoryShelf")
        p.click(".memory-forget")
        expect(p.locator(".memory-forget")).to_have_count(0)
        p.keyboard.press("Escape")
        p.click("#newLesson")
        self.turn("二分查找", "再讲一次。")
        self.assertNotIn("memories", self.payload())

    def install_voice(self):
        p = self.page
        p.add_init_script("""
        window.SpeechRecognition=class {
          start(){window.mic=this}
          abort(){this.aborted=true}
        };
        Object.defineProperty(window,'speechSynthesis',{value:{
          cancel(){window.cancelled=true},
          speak(u){window.spoken=u.text;window.utterance=u;if(!window.holdSpeech)u.onend()}
        }});
        window.SpeechSynthesisUtterance=class{constructor(t){this.text=t}};
        window.sayToMic=(text)=>window.mic.onresult({results:[Object.assign([{transcript:text}],{isFinal:true})]});
        """)
        p.reload()

    def test_late_retelling_resumes_at_comment_without_playing_audio(self):
        p = self.page
        self.install_voice()
        self.another()
        p.click("#teachToggle")
        self.turn("先说第一步", "我学会了")
        p.click("#speakLesson")
        p.click("#retellLesson")
        pending = []
        p.route("**/action", lambda route: pending.append(route))
        self.model.return_value = {"answer": "我来讲给你听"}
        with p.expect_request("**/action"):
            p.click("#doRetell")
        p.click("#exitLesson")
        p.fill("#query", "对话里的草稿")
        pending[0].continue_()
        expect(p.locator(".reply").last).to_have_text("我来讲给你听")
        p.click("#teachToggle")
        expect(p.locator("#commentPrompt")).to_be_visible()
        self.assertFalse(p.evaluate("!!window.spoken"))
        p.locator(".file-tab").last.click()
        p.click("#teachToggle")
        expect(p.locator("#speakLesson")).to_have_attribute("aria-pressed", "false")
        self.assertEqual(self.model.call_count, 2)

    def test_mode_change_stops_voice_and_cancels_automatic_submission(self):
        p = self.page
        p.clock.install()
        self.install_voice()
        p.fill("#query", "我的问题")
        p.click("#teachToggle")
        p.click("#listenLesson")
        p.click("#acceptVoice")
        p.evaluate("sayToMic('保留这段转写')")
        p.click("#exitLesson")
        self.assertTrue(p.evaluate("window.mic.aborted"))
        p.evaluate("sayToMic('迟到的语音')")
        expect(p.locator("#query")).to_have_value("我的问题")
        p.click("#teachToggle")
        p.clock.fast_forward(3500)
        expect(p.locator("#query")).to_have_value("保留这段转写")
        expect(p.locator("#listenLesson")).to_have_attribute("aria-pressed", "false")
        self.model.assert_not_called()

        p.evaluate("window.holdSpeech=true")
        p.click("#listenLesson")
        self.turn("继续讲这一步", "请再讲一遍")
        p.wait_for_function("window.spoken==='请再讲一遍'")
        p.click("#exitLesson")
        self.assertTrue(p.evaluate("window.cancelled"))
        p.evaluate("window.utterance.onend()")
        p.clock.fast_forward(500)
        self.assertTrue(p.evaluate("window.mic.aborted"))
        expect(p.locator("#query")).to_have_value("我的问题")
        self.model.assert_called_once()

    def test_mic_gesture_pause_turn_and_stale_events(self):
        p = self.page
        self.install_voice()
        p.click("#teachToggle")
        p.click("#listenLesson")
        self.assertFalse(p.evaluate("!!window.mic"))
        p.click("#acceptVoice")
        p.evaluate("document.querySelector('#historyDialog').showModal()")
        p.wait_for_function("window.mic.aborted")
        p.keyboard.press("Escape")
        p.evaluate("sayToMic('对话框遮住了输入框')")
        expect(p.locator("#query")).to_have_value("")
        p.click("#listenLesson")
        p.evaluate("sayToMic('这是我自己讲的。')")
        expect(p.locator("#query")).to_have_value("这是我自己讲的。")
        expect(p.locator(".reply")).to_have_text("DEF GHI", timeout=9000)
        p.wait_for_function("window.spoken==='DEF GHI'")
        p.wait_for_function("!window.mic.aborted")
        p.click("#newLesson")
        p.evaluate("sayToMic('过期')")
        expect(p.locator("#query")).to_have_value("")
        p.click("#tutorSettings")
        p.select_option("select[name=interrupt]", "silent")
        p.click("#tutorForm .primary")
        p.click("#listenLesson")
        if p.locator("#voiceConsent").is_visible():
            p.click("#acceptVoice")
        p.evaluate("sayToMic('我想先自己讲完。')")
        p.click("#listenLesson")
        expect(p.locator("#query")).to_have_value("我想先自己讲完。")
        p.click("#reviewLesson")
        expect(p.locator(".observer-review .reply")).to_be_visible()
        self.assertEqual(self.payload()["settings"]["interrupt"], "silent")
        self.assertEqual(self.model.call_count, 2)
