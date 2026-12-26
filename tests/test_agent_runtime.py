"""Agent sessions, review, journal and snapshot lifetimes at the workspace boundary."""

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import agent_runtime
import sandbox_runner
from errors import ReaderError
from workspace import Workspace


def reply(code="", answer="建议", language="python"):
    return dict(
        answer=answer,
        tool=dict(name=language if code else "none", code=code),
        canvasAction=dict(op="none", query="", color="", text=""),
    )


class AgentRuntime(unittest.TestCase):
    def setUp(self):
        provider = patch("model_catalog.default_model", return_value="codex")
        provider.start()
        self.addCleanup(provider.stop)
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.home = Path(root.name) / "work"
        self.source = Path(root.name) / "example.md"
        self.source.write_text("🧪 prime minister, prime number 3", encoding="utf-8")
        self.start()
        model = patch("codex_client.run_codex")
        self.ask = model.start()
        self.addCleanup(model.stop)

    def start(self):
        self.w = Workspace([self.source], self.home)
        self.addCleanup(self.w.close)
        self.key = self.doc()["documentId"]

    def reopen(self):
        self.w.close()
        self.start()

    def doc(self):
        return self.w.view()["documents"][0]

    def request(self, action, **kwargs):
        d = self.doc()
        return self.w.action(
            dict(
                action=action,
                documentId=self.key,
                opened=d["opened"],
                base=d["version"],
                view="preview",
                **kwargs,
            )
        )

    def configure(
        self, session=False, python=False, bash=False, autoMarks=False, reset=False
    ):
        self.request(
            "agentSettings",
            revision=self.doc()["agent"]["revision"],
            session=session,
            python=python,
            bash=bash,
            autoMarks=autoMarks,
            reset=reset,
        )

    def send(self, job, message="标红质数", action=True, whole=False):
        self.request(
            "send",
            job=job,
            message=message,
            scope="document" if whole else "visible",
            suggestAction=action,
            visible="🧪",
        )

    def wait(self, job, status="done"):
        for _ in range(600):
            view = self.w.view()
            item = next(x for x in view["jobs"] + view["chat"] if x["id"] == job)
            if item["status"] not in ("queued", "running"):
                self.assertEqual(item["status"], status, item)
                return item
            time.sleep(0.01)
        self.fail("Task did not finish")

    def events(self, job):
        return self.w.agent_log(f"documentId={self.key}&job={job}&after=0")["events"]

    def adopt(self, job):
        return self.request(
            "adopt", suggestionId=job, revision=self.doc()["annotations"]["revision"]
        )

    def test_persistent_turns_serialize_resume_and_reset(self):
        waiting, release = threading.Event(), threading.Event()
        calls = []

        def respond(prompt, *args, session, **kwargs):
            calls.append(session.copy() if session is not None else None)
            if len(calls) == 1:
                waiting.set()
                release.wait(5)
            if session is not None:
                session["id"] = "demo"
            return reply()

        self.ask.side_effect = respond
        self.configure(session=True)
        try:
            self.send("one")
            self.assertTrue(waiting.wait(2))
            self.send("two")
            with self.assertRaises(ReaderError):
                self.configure()
            self.assertEqual(len(calls), 1)
        finally:
            release.set()
        self.wait("two")
        self.reopen()
        self.assertTrue(self.doc()["agent"]["connected"])
        self.send("three")
        self.wait("three")
        self.configure(session=True, reset=True)
        self.send("four")
        self.wait("four")
        self.configure()
        self.send("five")
        self.wait("five")
        self.assertEqual(calls, [{}, {"id": "demo"}, {"id": "demo"}, {}, None])
        self.assertIn("request", [e["kind"] for e in self.events("one")])
        self.assertNotIn("demo", str(self.doc()["agent"]))

    def test_ok_continues_inert_action_but_does_not_authorize_auto_write(self):
        self.ask.return_value = reply(answer="建议改成粉色，可以吗？")
        self.configure(autoMarks=True)
        self.send("earlier")
        self.wait("earlier")
        self.ask.return_value = dict(
            answer="建议",
            canvasAction=dict(op="highlight", color="red", text="", query=""),
        )
        self.request(
            "send",
            job="ok",
            continueId="earlier",
            message="ok",
            scope="selection",
            selection=dict(start=18, end=23, text="prime"),
        )
        j = self.wait("ok")
        self.assertEqual(j["continued"], "earlier")
        self.assertIn("建议改成粉色", self.ask.call_args[0][0])
        self.assertFalse(self.doc()["annotations"]["items"])
        self.adopt("ok")
        self.assertEqual(self.doc()["annotations"]["items"][0]["color"], "red")
        self.send("new", "ok", False)
        self.assertFalse(self.wait("new")["suggestAction"])

    def test_unavailable_tools_and_interrupted_task_are_visible(self):
        self.w.backend = ""
        with self.assertRaises(ReaderError):
            self.configure(python=True)
        self.w.journal.append(self.key, "aborted", "queued", {})
        self.reopen()
        self.assertEqual(self.events("aborted")[-1]["kind"], "interrupted")
        self.request("close")
        with self.assertRaises(ReaderError):
            self.events("aborted")

    def test_checked_transaction_fails_closed_on_untrusted_outputs(self):
        source = self.doc()["text"]
        record = dict(
            op="highlight", color="red", note="", start=18, end=23, quote="prime"
        )

        class Box:
            def read(self, name, limit):
                return source if name == "source.txt" else self.data

        box = Box()
        for bad in [
            dict(record, start=1),
            dict(record, op="highlightAll"),
            dict(record, path="/tmp"),
            dict(op="replace", start=18, end=23, quote="prime", text="X"),
        ]:
            box.data = json.dumps(record) + "\n" + json.dumps(bad)
            with self.assertRaises(ReaderError):
                agent_runtime._outputs(
                    box, source, self.w.docs[self.key], True, False, True
                )
        for permitted in [(False, False, True), (True, True, False)]:
            box.data = json.dumps(record)
            with self.assertRaises(ReaderError):
                agent_runtime._outputs(box, source, self.w.docs[self.key], *permitted)
        self.assertFalse(self.doc()["annotations"]["items"])

    @unittest.skipUnless(sandbox_runner.backend(), "No configured tool sandbox")
    def test_source_copy_becomes_recoverable_review_even_under_never_policy(self):
        self.configure(python=True, autoMarks=True)
        self.w.action(dict(action="policy", policy="never"))
        self.request("edit", text="当前版本 🧪")
        self.ask.return_value = reply(
            "from pathlib import Path\np=Path('source.txt')\np.write_text(p.read_text()+' 修订')"
        )
        self.send("edit", whole=True)
        self.wait("edit")
        self.assertEqual(self.source.read_text(encoding="utf-8"), "当前版本 🧪")
        self.reopen()
        pending = self.adopt("edit")["jobs"][0]
        self.assertEqual(pending["status"], "preview")
        self.assertEqual(pending["preview"]["after"], "当前版本 🧪 修订")
        self.request("confirm", job=pending["id"])
        self.assertEqual(self.source.read_text(encoding="utf-8"), "当前版本 🧪 修订")
        with self.assertRaises(ReaderError):
            self.adopt("edit")

    @unittest.skipUnless(sandbox_runner.backend(), "No configured tool sandbox")
    def test_auto_marks_on_frozen_source_and_log_tools(self):
        self.configure(python=True, autoMarks=True)
        self.ask.side_effect = [
            reply("from canvas import source\nprint(source)"),
            reply(
                "from canvas import source, highlight\nimport re\nfor m in re.finditer('prime(?= number)',source): highlight(*m.span(), color='red')"
            ),
        ]
        self.send("mark", whole=True)
        self.assertEqual(self.wait("mark")["added"], 1)
        events = self.events("mark")
        self.assertEqual(
            [
                e["kind"]
                for e in events
                if e["kind"] in ("request", "response", "tool", "output")
            ],
            ["request", "response", "tool", "output"] * 2,
        )
        self.assertIn("prime number", self.ask.call_args[0][0])
        self.reopen()
        (item,) = self.doc()["annotations"]["items"]
        self.assertEqual((item["color"], item["start"]), ("red", 18))
        self.ask.side_effect = None
        self.ask.return_value = reply(
            "from canvas import highlight\nhighlight(2,7,'red')\nraise Exception('stop')"
        )
        self.send("partial", whole=True)
        self.wait("partial", "error")
        self.assertEqual(len(self.doc()["annotations"]["items"]), 1)

    @unittest.skipUnless(sandbox_runner.backend(), "No configured tool sandbox")
    def test_scoped_question_and_expired_loop_suggestions(self):
        self.configure(python=True)
        self.ask.side_effect = [
            reply("print(open('source.txt').read())"),
            reply(answer="ok"),
        ]
        self.send("q", "read", False)
        self.wait("q")
        output = next(e["data"] for e in self.events("q") if e["kind"] == "output")
        self.assertEqual(output["stdout"], "🧪\n")
        self.ask.side_effect = None
        self.ask.return_value = reply(
            "from canvas import highlight\nhighlight(18,23,'red')"
        )
        self.send("mark", whole=True)
        self.wait("mark")
        self.request("edit", text="new")
        with self.assertRaises(ReaderError):
            self.adopt("mark")
        self.assertFalse(self.doc()["annotations"]["items"])

    def test_reset_does_not_recover_old_action_from_chat(self):
        self.ask.return_value = reply()
        self.configure(session=True)
        self.send("a", "old private detail")
        self.wait("a")
        self.configure(session=True, reset=True)
        self.assertIsNone(self.doc()["agent"]["continueId"])
        with self.assertRaises(ReaderError):
            self.request(
                "send",
                job="ok",
                message="ok",
                continueId="a",
                scope="visible",
                visible="first",
            )
        self.send("later", "ok", False)
        self.wait("later")
        prompt = self.ask.call_args[0][0]
        self.assertNotIn("old private detail", prompt)
        self.assertNotIn("lastAction", prompt)

    def test_whole_tool_action_uses_snapshot_descriptor_for_long_files(self):
        self.w.backend = "test"
        self.configure(python=True)
        self.request("edit", text="x" * 120000)
        self.ask.return_value = reply()
        self.send("long", whole=True)
        self.wait("long")
        payload = json.loads(self.ask.call_args[0][0].rsplit("\n\n", 1)[1])
        self.assertNotIn("document", payload)
        self.assertEqual(payload["sourceSnapshot"]["characters"], 120000)
