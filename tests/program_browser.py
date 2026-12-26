"""Exercise a standalone HTML program and its sandboxed Dolphin interface."""

import json
import shutil
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import Error, expect

from tests.workspace_browser import WorkspaceBrowserCase

COUNTER = Path(__file__).resolve().parents[1] / "examples" / "programs" / "counter.html"


def wait_for_count(page, count):
    return page.wait_for_function(
        """count => {
          const state = window.canvasActions?.stateForAgent?.();
          return state?.runId && state.count === count && state;
        }""",
        arg=count,
    ).json_value()


class ProgramBrowser(WorkspaceBrowserCase):
    def test_renamed_counter_is_isolated_and_requires_adoption(self):
        p = self.page
        path = shutil.copyfile(COUNTER, self.home.parent / "课堂 练习.html")
        with patch("workspace.choose_files", return_value=[path]):
            p.click("#openFile")
            expect(p.locator(".file-tab[aria-current=true]")).to_have_text(path.name)
        frame = p.frame_locator(".program-frame")
        output = frame.locator("output")
        expect(output).to_have_text("0")
        initial = wait_for_count(p, 0)
        self.assertEqual(
            output.evaluate("""() => {
              try { return parent.document.title; }
              catch (error) { return error.name; }
            }"""),
            "SecurityError",
        )
        expect(p.locator("#actAccess")).to_have_value("view")
        expect(p.locator("#actAccess")).to_be_disabled()
        expect(p.locator("#sourceView")).to_be_hidden()

        frame.get_by_role("button", name="增加").click()
        one = wait_for_count(p, 1)
        self.assertEqual(one["runId"], initial["runId"])
        self.assertEqual(one["availableSteps"]["decrement"], ["1"])
        frame.get_by_role("button", name="减少").click()
        self.assertEqual(wait_for_count(p, 0), initial)

        # An Ask can describe the same actions as Act, but cannot apply one.
        action = dict(op="increment", query="5", text="", color="")
        self.model.return_value = dict(
            answer="可增加或设为指定值。", canvasAction=action
        )
        p.fill(
            "#query", "what can I do from the agent side to interact with the counter?"
        )
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_text("可增加或设为指定值。")
        expect(p.locator(".wholeAnswer,.adoptAction")).to_have_count(0)
        ask = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertEqual(ask["fileName"], path.name)
        self.assertEqual(ask["program"], initial)
        self.assertNotIn("canvasActions", ask)
        self.assertCountEqual(ask["programActions"], ["increment", "setCount"])
        self.assertEqual(ask["programMode"], "Ask")
        self.assertNotIn("allowed", ask)
        self.assertCountEqual(ask["unavailableProgramActions"], ["decrement", "reset"])
        self.assertEqual(ask["programActions"]["increment"]["query"], ["1", "2", "5"])
        self.assertEqual(
            ask["programActions"]["setCount"]["query"], list(map(str, range(21)))
        )
        expect(output).to_have_text("0")

        state = initial
        for instruction, op, query, result in [
            ("增加 5", "increment", "5", 5),
            ("减少 2", "decrement", "2", 3),
            ("设为 20", "setCount", "20", 20),
            ("归零", "reset", "", 0),
        ]:
            with self.subTest(op=op):
                self.model.return_value = dict(
                    answer="建议" + instruction,
                    canvasAction=dict(op=op, query=query, text="", color=""),
                )
                buttons = p.locator(".adoptAction")
                adopt = buttons.nth(buttons.count())
                p.fill("#query", instruction)
                p.click("#agentAction")
                expect(adopt).to_be_enabled()
                act = json.loads(self.model.call_args.args[0].splitlines()[-1])
                self.assertEqual(act["program"], state)
                self.assertEqual(act["writeAccess"], "view")
                self.assertIn(op, act["programActions"])
                self.assertCountEqual(
                    act["canvasActions"], ["none", *act["programActions"]]
                )
                if state["count"] == 0:
                    self.assertEqual(act["programActions"], ask["programActions"])
                elif state["count"] == 20:
                    self.assertNotIn("increment", act["programActions"])
                expect(output).to_have_text(str(state["count"]))
                self.assertEqual(p.evaluate("canvasActions.stateForAgent()"), state)
                adopt.click()
                expect(adopt).to_have_text("已采用")
                expect(output).to_have_text(str(result))
                state = wait_for_count(p, result)
        self.assertEqual(state, initial)
        self.assertEqual(path.read_bytes(), COUNTER.read_bytes())

    def test_standalone_bounds_and_strict_arguments(self):
        p = self.browser.new_page(offline=True)
        self.addCleanup(p.close)
        p.on("pageerror", lambda exc: self.errors.append(str(exc)))
        p.goto(COUNTER.as_uri())
        expect(p.locator("#minus")).to_be_disabled()
        expect(p.locator("#reset")).to_be_disabled()
        self.assertEqual(
            p.evaluate("dolphinProgram.discover()"), ["increment", "setCount"]
        )
        p.click("#plus")
        self.assertCountEqual(
            p.evaluate("dolphinProgram.discover()"),
            ["increment", "decrement", "setCount", "reset"],
        )
        for op, query in [
            ("increment", 2),
            ("increment", " 2"),
            ("increment", "3"),
            ("reset", "1"),
            ("decrement", "2"),
            ("decrement", "-1"),
            ("setCount", 10),
            ("setCount", "02"),
            ("setCount", "1.5"),
            ("setCount", "21"),
            ("setCount", "-1"),
            ("setCount", ""),
            ("unexpected", "5"),
        ]:
            with self.subTest(op=op, query=query), self.assertRaises(Error):
                p.evaluate(
                    "action => dolphinProgram.invoke(action)", dict(op=op, query=query)
                )
        expect(p.locator("output")).to_have_text("1")
        p.evaluate("dolphinProgram.invoke({op:'setCount', query:'19'})")
        self.assertEqual(
            p.evaluate("dolphinProgram.snapshot().availableSteps.increment"), ["1"]
        )
        with self.assertRaises(Error):
            p.evaluate("dolphinProgram.invoke({op:'increment', query:'2'})")
        expect(p.locator("output")).to_have_text("19")
        p.click("#plus")
        expect(p.locator("output")).to_have_text("20")
        expect(p.locator("#plus")).to_be_disabled()
        self.assertCountEqual(
            p.evaluate("dolphinProgram.discover()"), ["decrement", "setCount", "reset"]
        )
        with self.assertRaises(Error):
            p.evaluate("dolphinProgram.invoke({op:'increment', query:'1'})")
        expect(p.locator("output")).to_have_text("20")
        p.evaluate("""() => {
          for (const query of ['5','2','1'])
            dolphinProgram.invoke({op:'decrement', query});
        }""")
        expect(p.locator("output")).to_have_text("12")
        p.click("#reset")
        expect(p.locator("output")).to_have_text("0")
        self.assertEqual(
            p.evaluate("dolphinProgram.discover()"), ["increment", "setCount"]
        )
        with self.assertRaises(Error):
            p.evaluate("dolphinProgram.invoke({op:'decrement', query:'1'})")
        expect(p.locator("output")).to_have_text("0")
