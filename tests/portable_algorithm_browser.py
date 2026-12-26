"""Exercise renamed copies of the real Quicksort HTML in Dolphin and offline."""

import json
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect

from algorithm_canvas import QUICKSORT, AlgorithmDocument
from document import ROOT
from tests.workspace_browser import WorkspaceBrowserCase


def wait_for_step(page, index):
    return page.wait_for_function(
        """index => {
          const state = window.canvasActions?.stateForAgent?.();
          return state?.runId && state.index === index && state;
        }""",
        arg=index,
    ).json_value()


class PortableAlgorithmBrowser(WorkspaceBrowserCase):
    def open_copy(self, path):
        with patch("workspace.choose_files", return_value=[path]):
            self.page.click("#openFile")
            expect(self.page.locator(".file-tab[aria-current=true]")).to_have_text(
                path.name
            )
        self.page.wait_for_function(
            "() => window.canvasActions?.stateForAgent?.()?.runId"
        )
        doc = next(d for d in self.w.view()["documents"] if d["name"] == path.name)
        self.assertEqual(doc["format"], "algorithm")
        return doc["documentId"]

    def test_saved_example_uses_the_same_file_picker_as_the_default(self):
        p = self.page
        expect(p.locator("#openQuicksort")).to_have_count(0)
        default_id = self.open_copy(QUICKSORT)
        self.assertEqual(default_id, AlgorithmDocument.doc_id)
        start = wait_for_step(p, 0)
        saved_id = self.open_copy(QUICKSORT.with_name("quicksort-partition.html"))
        self.assertNotEqual(default_id, saved_id)
        saved = wait_for_step(p, 7)
        self.assertEqual(saved["breakpoints"], [15])
        self.assertEqual(saved["initial"], [7, -2, 4, 7, 0, 9, 3, 4])
        # Re-selecting an open file focuses the existing frame without resetting it.
        self.assertEqual(self.open_copy(QUICKSORT), default_id)
        self.assertEqual(wait_for_step(p, 0), start)
        self.assertEqual(
            self.open_copy(QUICKSORT.with_name("quicksort-partition.html")), saved_id
        )
        self.assertEqual(wait_for_step(p, 7), saved)
        expect(p.locator(".program-frame")).to_have_count(2)

    def test_offline_to_dolphin_to_offline(self):
        offline = self.browser.new_page(offline=True)
        self.addCleanup(offline.close)
        offline.on("pageerror", lambda exc: self.errors.append(str(exc)))
        offline.goto(QUICKSORT.as_uri())
        offline.set_input_files(
            ".av-data input[type=file]", ROOT / "examples" / "algorithms" / "input.csv"
        )
        expect(offline.locator(".av-bars button")).to_have_count(8)
        offline.evaluate("""()=>{
          canvasActions.breakpoint(15);
          canvasActions.speed(2);
          canvasActions.watch("A[j] <= pivot");
          canvasActions.runTo("compare");
        }""")
        before = wait_for_step(offline, 7)
        first = self.home.parent / "第一次比较.html"
        with offline.expect_download() as download:
            offline.click("#exportAlgorithm")
        download.value.save_as(first)
        self.assertEqual(
            AlgorithmDocument.from_file(first).demo["input"], before["initial"]
        )
        self.assertNotIn("input.csv", first.read_text(encoding="utf-8"))
        # The portable file works again directly, and Dolphin can read that exact file.
        offline.goto(first.as_uri())
        self.assertEqual(wait_for_step(offline, 7)["watches"], before["watches"])
        self.open_copy(first)
        p = self.page
        restored = wait_for_step(p, 7)
        self.assertNotEqual(before.pop("runId"), restored.pop("runId"))
        self.assertEqual(restored, before)
        self.open_copy(QUICKSORT)
        self.assertEqual(len(wait_for_step(p, 0)["initial"]), 12)
        p.locator(".file-tab").filter(has_text=first.name).click()
        self.model.return_value = dict(
            answer="建议定位枢轴",
            canvasAction=dict(op="runTo", query="place", text="", color=""),
        )
        p.fill("#query", "把枢轴放到最终位置")
        p.click("#agentAction")
        p.click(".adoptAction")
        expect(p.locator(".adoptAction")).to_have_text("已采用")
        after = wait_for_step(p, before["nextEvents"]["place"])
        second = self.home.parent / "枢轴就位.html"
        with p.expect_download() as download:
            p.click("#exportAlgorithm")
        download.value.save_as(second)
        raw = second.read_text(encoding="utf-8")
        for secret in (
            self.w.token,
            "把枢轴放到最终位置",
            "建议定位枢轴",
            str(self.home.parent),
            after["runId"],
        ):
            self.assertNotIn(secret, raw)
        self.assertEqual(AlgorithmDocument.from_file(first).demo["step"], 7)
        offline.goto(second.as_uri())
        replay = wait_for_step(offline, after["index"])
        self.assertNotEqual(replay.pop("runId"), after.pop("runId"))
        self.assertEqual(replay, after)
        offline.click("[data-op=stepBack]")
        wait_for_step(offline, after["index"] - 1)

    def test_renamed_copies_keep_separate_runs_actions_and_history(self):
        p = self.page
        first = shutil.copyfile(QUICKSORT, self.home.parent / "排序 甲.html")
        second = shutil.copyfile(QUICKSORT, self.home.parent / "独立实验.html")
        first_id = self.open_copy(first)
        p.evaluate("canvasActions.seek(7)")
        before = wait_for_step(p, 7)
        self.model.return_value = dict(answer="正在比较元素。")
        p.fill("#query", "这一步在做什么？")
        p.click("#submitChat")
        expect(p.locator(".reply")).to_have_text("正在比较元素。")
        ask = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertEqual(ask["fileName"], first.name)
        self.assertEqual(ask["algorithm"], before)
        self.assertNotIn("canvasActions", ask)

        second_id = self.open_copy(second)
        self.assertNotEqual(first_id, second_id)
        origin = wait_for_step(p, 0)
        self.assertNotEqual(before["runId"], origin["runId"])
        self.model.return_value = dict(
            answer="跳到枢轴归位。",
            canvasAction=dict(op="runTo", query="place", text="", color=""),
        )
        p.fill("#query", "演示到下次枢轴归位")
        p.click("#agentAction")
        adopt = p.locator(".adoptAction")
        expect(adopt).to_be_enabled()
        act = json.loads(self.model.call_args.args[0].splitlines()[-1])
        self.assertEqual(act["fileName"], second.name)
        self.assertEqual(act["algorithm"], origin)
        self.assertIn("runTo", act["canvasActions"])
        self.assertEqual(p.evaluate("canvasActions.stateForAgent()"), origin)

        first_tab = p.locator(".file-tab").filter(has_text=first.name)
        first_tab.click()
        self.assertEqual(wait_for_step(p, 7), before)
        adopt.click()
        expect(adopt).to_have_text("已采用")
        expect(p.locator(".file-tab[aria-current=true]")).to_have_text(second.name)
        applied = wait_for_step(p, origin["nextEvents"]["place"])
        self.assertEqual(applied["runId"], origin["runId"])
        self.assertEqual(applied["event"], "place")
        first_tab.click()
        self.assertEqual(wait_for_step(p, 7), before)

        # Dolphin shows messages from all open tabs together.
        p.get_by_role("button", name="关闭 " + second.name, exact=True).click()
        expect(p.locator(".reply")).to_have_text(["正在比较元素。"])
        expect(adopt).to_have_count(0)
        self.assertEqual(self.open_copy(second), second_id)
        expect(adopt).to_have_text("已采用")
        self.assertCountEqual(
            [(j["documentId"], j["answer"]) for j in self.w.view()["chat"]],
            [(first_id, "正在比较元素。"), (second_id, "跳到枢轴归位。")],
        )
        self.assertEqual(self.model.call_count, 2)


class OfflineAlgorithmBrowser(WorkspaceBrowserCase):
    def setUp(self):
        # Reuse only the Chromium fixture, without starting a workspace or server.
        self.page = self.browser.new_page(offline=True)
        self.addCleanup(self.page.close)
        self.page.set_default_timeout(6000)
        self.errors = []
        self.page.on("pageerror", lambda exc: self.errors.append(str(exc)))

    def test_renamed_file_imports_csv_and_sorts_offline(self):
        p = self.page
        with tempfile.TemporaryDirectory() as root:
            path = shutil.copyfile(QUICKSORT, Path(root) / "离线 练习.html")
            p.goto(path.as_uri())
            initial = wait_for_step(p, 0)
            p.set_input_files(
                'input[type=file][accept*=".csv"]',
                ROOT / "examples" / "algorithms" / "input.csv",
            )
            p.wait_for_function(
                "id => canvasActions.stateForAgent().runId !== id", arg=initial["runId"]
            )
            loaded = wait_for_step(p, 0)
            self.assertEqual(loaded["initial"], [7, -2, 4, 7, 0, 9, 3, 4])
            p.evaluate("canvasActions.runTo('done')")
            done = wait_for_step(p, loaded["last"])
            self.assertEqual(done["array"], sorted(loaded["initial"]))
            self.assertEqual(done["event"], "done")
