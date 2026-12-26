"""Exercise the actual algorithm adapter in both the workspace and a local HTML file."""

import json
import sqlite3
from contextlib import closing
from unittest.mock import patch

from playwright.sync_api import expect

from algorithm_canvas import QUICKSORT, AlgorithmGrant, capture_algorithm
from document import ROOT
from tests.workspace_browser import WorkspaceBrowserCase


class AlgorithmBrowser(WorkspaceBrowserCase):
    def setUp(self):
        super().setUp()
        with patch("workspace.choose_files", return_value=[QUICKSORT]):
            self.page.click("#openFile")
            expect(self.page.locator(".file-tab[aria-current=true]")).to_have_text(
                QUICKSORT.name
            )
        self.page.wait_for_function(
            "()=>window.canvasActions?.stateForAgent?.()?.runId"
        )
        self.frame = (
            self.page.locator(".program-frame").element_handle().content_frame()
        )
        expect(self.frame.locator(".av-bars button")).to_have_count(12)

    def state(self):
        return self.page.evaluate("canvasActions.stateForAgent()")

    def test_ask_freezes_semantic_selection_and_cannot_move(self):
        p = self.page
        self.frame.click('.av-bars [data-index="1"]')
        expect(p.locator("#quoteText")).to_have_text("A[1] = 9")
        self.model.return_value = dict(
            answer="第二个数", canvasAction=dict(op="play", query="", color="", text="")
        )
        p.fill("#query", "这个下标对应哪个数？")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_text("第二个数")
        expect(p.locator(".wholeAnswer,.adoptAction")).to_have_count(0)
        args = self.model.call_args
        payload = json.loads(args.args[0].splitlines()[-1])
        self.assertEqual(payload["algorithm"], self.state())
        self.assertNotIn("canvasActions", payload)
        self.assertNotIn("ABC", args.args[0])
        self.assertFalse(self.state()["playing"])
        self.frame.click('[data-op="stepInto"]')
        expect(p.locator("#quote")).to_be_hidden()
        self.frame.click('[data-line="4"] [data-op="selectLine"]')
        expect(p.locator("#quoteText")).to_contain_text("partition")
        p.click("#dropQuote")
        p.wait_for_function("()=>!canvasActions.stateForAgent().selection")

    def act(self, op, query, message):
        self.model.return_value = dict(
            answer="建议", canvasAction=dict(op=op, query=query, text="", color="")
        )
        self.page.fill("#query", message)
        self.page.click("#agentAction")
        adopt = self.page.locator(".adoptAction").last
        expect(adopt).to_be_enabled()
        return adopt

    def test_act_origin_adoption_logging_and_expiration(self):
        p = self.page
        adopt = self.act("runTo", "place", "跳到下一次枢轴归位")
        self.assertEqual(self.state()["index"], 0)
        self.assertIn("runTo", self.model.call_args.kwargs["operations"])
        self.assertNotIn("stepBack", self.model.call_args.kwargs["operations"])
        p.evaluate("canvasActions.seek(55)")
        p.locator(".file-tab").first.click()
        adopt.click()
        expect(adopt).to_have_text("已采用")
        self.assertEqual(self.state()["index"], 42)
        self.assertEqual(self.state()["array"][7], 50)
        with closing(sqlite3.connect(self.w.log)) as db:
            record = db.execute(
                "SELECT data FROM agent_events WHERE kind='algorithm.applied'"
            ).fetchone()
            self.assertEqual(json.loads(record[0])["query"], "place")
        watch = self.act("watch", "hi - lo + 1", "监视当前区间长度")
        watch.click()
        expect(watch).to_have_text("已采用")
        self.assertEqual(self.state()["watches"][0]["value"], 12)
        old = self.act("runToLine", "1", "跳至下次递归")
        self.frame.click('[data-op="init"]')
        expect(old).to_be_disabled()
        expect(old).to_contain_text("实验已更换")
        self.assertEqual(self.state()["index"], 0)

    def test_late_breakpoint_does_not_remove_a_manual_one(self):
        p = self.page
        adopt = self.act("breakpoint", "12", "在第 12 行设置断点")
        self.frame.click('[data-line="12"] [data-op="breakpoint"]')
        adopt.click()
        expect(p.locator("#alert")).to_contain_text("断点")
        self.assertEqual(self.state()["breakpoints"], [12])

    def test_steps_frames_breakpoints_and_tab_lifecycle(self):
        p = self.page
        self.frame.select_option("[data-op=runTo]", "call")
        p.wait_for_function("()=>canvasActions.stateForAgent().event==='call'")
        before = self.state()
        self.frame.click("[data-op=stepInto]")
        p.wait_for_function("()=>canvasActions.stateForAgent().stack.length===2")
        self.frame.click("[data-op=stepBack]")
        p.wait_for_function("()=>canvasActions.stateForAgent().index===2")
        self.assertEqual(self.state(), before)
        self.frame.click("[data-op=stepOver]")
        p.wait_for_function("()=>canvasActions.stateForAgent().line===5")
        after = self.state()
        self.assertEqual(after["stack"][-1]["locals"]["p"], 7)
        p.evaluate("canvasActions.seek(3)")
        self.frame.click("[data-op=stepOut]")
        p.wait_for_function("()=>canvasActions.stateForAgent().line===5")
        self.assertEqual(self.state(), after)
        self.frame.click("[data-op=reset]")
        self.frame.click('[data-line="12"] [data-op="breakpoint"]')
        self.frame.select_option("[data-op=speed]", "4")
        self.frame.click("[data-op=play]")
        expect(self.frame.locator("[data-op=play]")).to_be_visible()
        p.wait_for_function(
            "()=>canvasActions.stateForAgent().index===7 && !canvasActions.stateForAgent().playing"
        )
        self.frame.fill("[name=expression]", "A[j] <= pivot")
        self.frame.press("[name=expression]", "Enter")
        expect(self.frame.locator(".av-watches b")).to_have_text("true")
        self.frame.click('[data-frame="0"]')
        expect(self.frame.locator(".av-error")).to_contain_text("作用域")
        self.frame.click('[data-frame="1"]')
        expect(self.frame.locator(".av-watches b")).to_have_text("true")
        self.frame.click("[data-op=reverse]")
        expect(self.frame.locator("[data-op=play]")).to_be_visible()
        p.wait_for_function("()=>canvasActions.stateForAgent().index===0")
        p.evaluate("canvasActions.playUntil('pivot')")
        expect(self.frame.locator("[data-op=play]")).to_be_visible()
        p.wait_for_function(
            "()=>canvasActions.stateForAgent().event==='pivot' && !canvasActions.stateForAgent().playing"
        )
        p.evaluate("window.oldApi=canvasActions;canvasActions.play()")
        p.locator(".file-tab").first.click()
        p.locator(".file-tab").filter(has_text=QUICKSORT.name).click()
        expect(self.frame.locator(".av-stage")).to_be_visible()
        p.wait_for_function("()=>!canvasActions.stateForAgent().playing")
        self.assertEqual(self.state()["watches"][0]["expression"], "A[j] <= pivot")
        self.assertTrue(
            p.evaluate("()=>{try {oldApi.stepInto()} catch {return true}return false}")
        )
        self.frame.click("[data-op=unwatch]")
        p.wait_for_function("()=>!canvasActions.stateForAgent().watches.length")

    def test_front_and_back_agree_at_every_step(self):
        frames = self.page.evaluate("""async ()=>{
          const all=[];
          for(let i=0;i<=canvasActions.stateForAgent().last;i++){
            await canvasActions.seek(i);
            all.push([canvasActions.stateForAgent(),canvasActions.discover()]);
          }
          return all;
        }""")
        for raw, ops in frames:
            state, _ = capture_algorithm(
                dict(view="preview", scope="visible", algorithm=raw)
            )
            self.assertEqual(
                set(ops) | {"none"}, set(AlgorithmGrant.discover(state).ops)
            )
        self.assertEqual(frames[-1][0]["stack"], [])

    def test_offline_immutable_import_and_layout(self):
        p = self.page
        p.goto(QUICKSORT.as_uri())
        expect(p.locator(".av-stage")).to_be_visible()
        p.evaluate("window.startLoc=canvasActions.getLocation()")
        p.set_input_files(
            ".av-data input[type=file]", ROOT / "examples" / "algorithms" / "input.csv"
        )
        expect(p.locator(".av-bars button")).to_have_count(8)
        data = self.state()
        self.assertEqual(data["initial"], [7, -2, 4, 7, 0, 9, 3, 4])
        self.assertFalse(p.evaluate("canvasActions.makeVisible(startLoc)"))
        p.select_option("[data-op=runTo]", "done")
        self.assertEqual(self.state()["array"], sorted(data["initial"]))
        for name, content in [
            ("unsafe.json", b'[1,"alert(1)"]'),
            ("bad.txt", b"1,,2"),
            ("huge.csv", b" " * 32769),
        ]:
            p.set_input_files(
                ".av-data input[type=file]",
                dict(name=name, buffer=content, mimeType="text/plain"),
            )
            expect(p.locator("#error")).to_be_visible()
            self.assertEqual(self.state()["runId"], data["runId"])
            p.click("#error button")
        p.set_input_files(
            ".av-data input[type=file]",
            dict(name="data.json", buffer=b"[0,4,-9]", mimeType="application/json"),
        )
        expect(p.locator(".av-bars button")).to_have_count(3)
        p.fill("[name=expression]", "window.alert(1)")
        p.press("[name=expression]", "Enter")
        expect(p.locator("#error")).to_be_visible()
        self.assertFalse(self.state()["watches"])
        for width in (375, 768, 1440):
            p.set_viewport_size(dict(width=width, height=810))
            self.assertTrue(
                p.evaluate("""()=>document.documentElement.scrollWidth <= innerWidth &&
              ['.algo-view','.av-layout','.av-tools'].every(s=>{
              const e=document.querySelector(s);return e.scrollWidth<=e.clientWidth+1;})"""),
                width,
            )
