"""End-to-end model selection with fake API transport and independent document state."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import codex_client
import sandbox_runner
from errors import ReaderError
from workspace import Workspace

FLASH = "deepseek-flash"
PRO = "deepseek-v4-pro"
KEY = "sk-demo-never-in-a-prompt"


class Models(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.files = [self.home / f"{name}.md" for name in ("test", "other")]
        for path in self.files:
            path.write_text("ABC 题目", encoding="utf-8")
        self.mock(patch.dict(os.environ, DEEPSEEK_API_KEY=KEY))
        self.mock(patch("tempfile.gettempdir", return_value=str(self.home)))
        self.codex = self.mock(
            patch("codex_client.run_codex", return_value={"answer": "old-private"})
        )
        self.post = self.mock(
            patch("deepseek_client._request", side_effect=self.transport)
        )
        self.prompts = []
        self.extra = {}
        self.open()

    def mock(self, context):
        obj = context.start()
        self.addCleanup(context.stop)
        return obj

    def transport(self, key, payload):
        self.assertEqual(key, KEY)
        [msg] = payload["messages"]
        self.prompts.append(msg["content"])
        # Respect exactly the contract in the actual request.
        data = json.loads(msg["content"].rsplit("JSON example:\n", 1)[1])
        data.update(answer="test-response", **self.extra)
        return dict(
            choices=[
                dict(
                    finish_reason="stop",
                    message=dict(role="assistant", content=json.dumps(data)),
                )
            ]
        )

    def open(self):
        self.w = Workspace(self.files, self.home / "state")
        self.addCleanup(self.w.close)
        self.key = next(iter(self.w.docs))

    def configure(self, model, **kwargs):
        body = dict(
            action="agentSettings",
            documentId=self.key,
            opened=self.w.opened[self.key],
            model=model,
            revision=self.w.agents[self.key]["revision"],
            session=True,
            python=False,
            bash=False,
            autoMarks=False,
            web=True,
        )
        self.w.action(dict(body, **kwargs))

    def ask(self, job, status="done", **kwargs):
        body = dict(
            action="send",
            job=job,
            model=self.w.agents[self.key]["model"],
            mode="ask",
            documentId=self.key,
            opened=self.w.opened[self.key],
            message="question-" + job,
            view="preview",
            scope="selection",
            selection=dict(start=0, end=3, text="ABC"),
            base=0,
        )
        self.w.action(dict(body, **kwargs))
        end = time.monotonic() + 5
        while time.monotonic() < end:
            state = self.w.view()
            item = next(i for i in state["jobs"] + state["chat"] if i["id"] == job)
            if item["status"] not in ("queued", "running"):
                self.assertEqual(item["status"], status, item.get("error"))
                return item
            time.sleep(0.01)
        self.fail("job did not finish")

    def test_fresh_profile_and_pinned_shared_directory(self):
        self.w.close()
        with patch("sandbox_runner.backend", return_value="isolated"):
            self.open()
        cfg = self.w.agents[self.key]
        self.assertEqual(cfg["model"], FLASH)
        for name in (
            "session",
            "autoMarks",
            "python",
            "bash",
            "shared",
            "pythonNetwork",
        ):
            self.assertTrue(cfg[name], name)
        self.assertFalse(cfg["web"] or cfg["bashNetwork"])
        folder = self.w._active_folder(cfg)
        self.assertEqual(folder.path, self.home.resolve() / "WeiW-Reader_Shared")
        self.assertEqual(cfg["sharedIdentity"], folder.identity)
        self.ask("first")
        self.assertIn("shared_read", self.prompts[-1])
        self.assertIn("requests.get", self.prompts[-1])
        self.assertNotIn("curl URL", self.prompts[-1])
        self.ask("second")
        self.assertIn("question-first", self.prompts[-1])
        self.codex.assert_not_called()

    def test_unavailable_sandbox_folder_and_key_do_not_block_opening(self):
        self.w.close()
        with (
            patch.dict(os.environ, DEEPSEEK_API_KEY=""),
            patch("sandbox_runner.backend", return_value=""),
            patch("workspace.SharedFolder", side_effect=ReaderError("unsafe")),
        ):
            self.open()
            cfg = self.w.agent_status(self.key)
            self.assertEqual(cfg["model"], "codex")
            self.assertTrue(cfg["session"] and cfg["autoMarks"])
            for name in (
                "python",
                "bash",
                "shared",
                "pythonNetwork",
                "bashNetwork",
                "web",
            ):
                self.assertFalse(cfg[name], name)
            self.configure("codex")
        self.w.close()
        self.open()
        self.assertEqual(self.w.agent_status(self.key)["model"], "codex")
        self.assertFalse(self.w.agent_status(self.key)["shared"])
        self.assertEqual(self.w.view()["documents"][1]["agent"]["model"], FLASH)

    def test_legacy_config_does_not_gain_permissions_or_change_provider(self):
        self.w.journal.save(self.key, dict(revision=7, bash=True))
        self.w.close()
        self.open()
        cfg = self.w.agent_status(self.key)
        self.assertEqual(cfg["revision"], 7)
        self.assertEqual(cfg["model"], "codex")
        self.assertTrue(cfg["bash"])
        for name in (
            "session",
            "python",
            "pythonNetwork",
            "bashNetwork",
            "shared",
            "autoMarks",
        ):
            self.assertFalse(cfg[name], name)

    def test_switch_reopen_permissions_and_secrets(self):
        self.configure("codex")
        self.assertEqual(self.ask("codex")["model"], "codex")
        self.configure(FLASH)
        with self.assertRaisesRegex(ReaderError, "模型"):
            self.ask("stale", model="codex")
        self.assertEqual(self.ask("alpha")["model"], FLASH)
        self.assertNotIn("old-private", self.prompts[0])
        self.assertNotIn("web_search", self.prompts[0])
        self.w.close()
        self.open()
        self.assertTrue(self.w.agent_status(self.key)["connected"])
        self.assertEqual(self.w.view()["documents"][1]["agent"]["model"], FLASH)
        self.ask("beta")
        self.assertIn("question-alpha", self.prompts[1])
        self.configure(FLASH, reset=True)
        self.ask("gamma")
        self.assertNotIn("question-alpha", self.prompts[-1])
        self.configure(PRO)
        self.ask("delta")
        self.assertNotIn("question-gamma", self.prompts[-1])
        self.assertEqual(self.post.call_args.args[1]["model"], PRO)
        logs = self.w.agent_log(f"documentId={self.key}&job=delta&after=0")["events"]
        self.assertEqual(
            next(e["data"]["prompt"] for e in logs if e["kind"] == "request"),
            self.prompts[-1],
        )
        self.assertIn("deepseek.done", {e["kind"] for e in logs})
        self.configure("codex")
        self.assertFalse(self.w.agent_status(self.key)["connected"])
        self.ask("back")
        self.assertTrue(self.codex.call_args.kwargs["web"])
        self.assertNotIn("question-delta", self.codex.call_args.args[0])
        self.assertNotIn("DEEPSEEK_API_KEY", codex_client._environment())
        self.assertNotIn(KEY, json.dumps(self.w.view()))
        for path in self.home.rglob("*"):
            if path.is_file():
                self.assertNotIn(KEY.encode(), path.read_bytes())

    def test_missing_key_unknown_model_and_failed_auth_never_fall_back(self):
        for invalid in ("bad", [], None):
            with self.assertRaises(ReaderError):
                self.configure(invalid)
        with patch.dict(os.environ, DEEPSEEK_API_KEY=""):
            with self.assertRaisesRegex(ReaderError, "DEEPSEEK_API_KEY"):
                self.configure(FLASH)
        self.configure(FLASH)
        self.post.side_effect = ReaderError("DeepSeek 身份验证失败")
        self.assertIn("身份验证", self.ask("auth", "error")["error"])
        self.assertFalse(self.w.agent_status(self.key)["connected"])
        self.codex.assert_not_called()
        self.post.assert_called_once()

    def test_ask_cannot_edit_and_act_stays_in_scope(self):
        self.configure(PRO)
        self.extra = dict(
            canvasAction=dict(op="highlight", text="重点", color="green", query="")
        )
        self.ask("ask", "error")
        self.ask("no-grant", "error", mode="act", writeAccess="view")
        item = self.ask("act", mode="act", writeAccess="annotate")
        self.assertEqual(item["suggestion"]["op"], "highlight")
        self.assertEqual(self.w.docs[self.key].version, 0)
        self.assertEqual(self.w.view()["documents"][0]["annotations"]["items"], [])
        self.codex.assert_not_called()

    @unittest.skipUnless(sandbox_runner.backend(), "No configured tool sandbox")
    def test_sandbox_outputs_return_to_same_model_without_credentials(self):
        self.configure(FLASH, python=True, autoMarks=True)
        programs = iter(
            [
                "import os\nprint('present' if 'DEEPSEEK_API_KEY' in os.environ else 'env-clear', 6*7)",
                "from canvas import highlight\nhighlight(0,3,'green')",
            ]
        )

        def tool(key, payload):
            self.assertEqual(payload["model"], FLASH)
            self.extra = {"tool": {"name": "python", "code": next(programs)}}
            return self.transport(key, payload)

        self.post.side_effect = tool
        item = self.ask("tools", mode="act", writeAccess="annotate")
        self.assertEqual(item["added"], 1)
        self.assertEqual(self.post.call_count, 2)
        self.assertIn("env-clear 42", self.prompts[-1])
        self.assertNotIn(KEY, self.prompts[-1])
        self.codex.assert_not_called()

    def test_teaching_excludes_regular_session_and_other_models(self):
        self.configure(FLASH)
        self.ask("private")
        self.ask("lesson", teach=dict(lesson="", stage="explain"))
        self.assertNotIn("question-private", self.prompts[-1])
        self.assertIn("connection", self.prompts[-1])
        self.ask("after")
        self.assertNotIn("question-lesson", self.prompts[-1])
        self.configure(PRO)
        with self.assertRaisesRegex(ReaderError, "另一模型"):
            self.ask("other", teach=dict(lesson="lesson", stage="hint"))
        self.assertEqual(self.post.call_count, 3)
