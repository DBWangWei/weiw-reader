"""Real sandbox programs against a mock transport and per-turn grants."""

import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import sandbox_http
import sandbox_runner
from errors import ReaderError
from shared_files import default_folder
from workspace import Workspace


def mock_fetch(tool, method, url, *, headers, timeout, on_send):
    if "blocked.invalid" in url:
        raise ReaderError("禁止访问")
    on_send()
    if "redirect.invalid" in url:
        return 302, {"Location": "https://blocked.invalid/private"}, b""
    return 200, {"Content-Type": "application/json"}, b'{"value":42}\n'


class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.broker = sandbox_http.Broker(
            lambda kind, data: self.events.append((kind, data))
        )
        transport = patch("public_http.fetch", side_effect=mock_fetch)
        self.fetch = transport.start()
        self.addCleanup(transport.stop)

    def test_deny_before_network_and_revalidate_redirects(self):
        for frame in (
            b"file:///etc/hosts\0-X\0POST",
            b"--data\0test\0https://example.org/",
            b"-o\0../file\0https://example.org/",
            b"",
        ):
            self.assertTrue(self.broker.handle("bash", frame).startswith(b"1\n"))
        self.fetch.assert_not_called()
        self.assertFalse(any(k == "network.sent" for k, d in self.events))
        result = self.broker.handle("bash", b"-sSL\0https://redirect.invalid/")
        self.assertTrue(result.startswith(b"1\n"))
        self.assertEqual(self.fetch.call_count, 2)
        self.assertEqual(
            [d["url"] for k, d in self.events if k == "network.sent"],
            ["https://redirect.invalid/"],
        )
        self.assertEqual(self.events[-1][1]["sent"], False)
        self.assertEqual(self.events[-1][1]["status"], "error")

    def test_invalid_messages_cannot_flood_log(self):
        for _ in range(sandbox_http.MAX_ATTEMPTS + 1):
            self.broker.handle("python", b"{} invalid")
        with self.assertRaisesRegex(ReaderError, "过多"):
            self.broker.handle("bash", b"https://example.org/")
        self.fetch.assert_not_called()
        self.assertEqual(len(self.events), 2 * (sandbox_http.MAX_ATTEMPTS + 1))

    def test_job_budget_not_per_program(self):
        self.broker.remaining = 1
        self.broker.handle("bash", b"https://example.org/")
        response = self.broker.handle(
            "python",
            json.dumps(
                dict(
                    method="GET",
                    url="https://other.org",
                    headers={},
                    follow=True,
                    timeout=4,
                )
            ).encode(),
        )
        self.assertIn("error", json.loads(response))
        self.fetch.assert_called_once()

    @unittest.skipUnless(sandbox_runner.backend(), "Requires sandbox")
    def test_guest_programs_and_dispatch_are_isolated(self):
        with sandbox_runner.Sandbox({}, python=True, bash=True) as box:
            code = """import requests, sys
print("before",file=sys.stderr,end="")
r=requests.get("https://example.org/path",params={"name":"a b"})
print(r.json()["value"],r.headers["content-type"])
print(requests.head("https://example.org/").status_code)
print("after",file=sys.stderr)
"""
            result = box.run("python", code, broker=self.broker)
            self.assertEqual(
                result,
                dict(
                    status=0,
                    stdout="42 application/json\n200\n",
                    stderr="beforeafter\n",
                ),
            )
            self.assertEqual(
                self.fetch.call_args_list[0].args,
                ("python", "GET", "https://example.org/path?name=a+b"),
            )
            self.assertEqual(
                self.fetch.call_args.args, ("python", "HEAD", "https://example.org/")
            )
            bash = box.run(
                "bash",
                "curl -fsSL -o result.json https://example.org/; curl -I https://example.org/",
                broker=self.broker,
            )
            self.assertEqual(bash["status"], 0, bash)
            self.assertIn("HTTP 200", bash["stdout"])
            self.assertEqual(box.read("result.json", 100), '{"value":42}\n')
            self.assertEqual(self.fetch.call_args.args[0], "bash")
            self.assertEqual(self.fetch.call_count, 4)
            self.assertNotEqual(
                box.run(
                    "python", "import requests; requests.get('https://example.org/')"
                )["status"],
                0,
            )
            self.assertNotEqual(
                box.run("bash", "curl https://example.org/")["status"], 0
            )
            self.assertEqual(self.fetch.call_count, 4)

    @unittest.skipUnless(sandbox_runner.backend(), "Requires sandbox")
    def test_large_binary_body_and_bounded_output(self):
        def large(*args, on_send, **kwargs):
            on_send()
            return 200, {}, bytes(1024 * 1024)

        self.fetch.side_effect = large
        with sandbox_runner.Sandbox({}, python=True, bash=False) as box:
            result = box.run(
                "python",
                "import requests; print(len(requests.get('https://example.org/').content))",
                broker=self.broker,
            )
            self.assertEqual(result["stdout"], "1048576\n", result)


class GrantTests(unittest.TestCase):
    def setUp(self):
        provider = patch("model_catalog.default_model", return_value="codex")
        provider.start()
        self.addCleanup(provider.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "text.md"
        self.source.write_text("test")
        self.start()

    def start(self):
        self.w = Workspace([self.source], self.root / "state")
        self.addCleanup(self.w.close)
        self.w.backend = "test"
        d = self.doc()
        self.key = d["documentId"]
        self.params = dict(documentId=self.key, opened=d["opened"])

    def doc(self):
        return self.w.view()["documents"][0]

    def config(self, **kwargs):
        defaults = dict(
            session=False,
            python=True,
            bash=True,
            autoMarks=False,
            revision=self.doc()["agent"]["revision"],
        )
        self.w.action(dict(self.params, action="agentSettings", **(defaults | kwargs)))

    def test_reenable_requires_independent_confirmation(self):
        self.config()
        for switch, program in (("pythonNetwork", "python"), ("bashNetwork", "bash")):
            self.assertFalse(self.doc()["agent"][switch])
            with self.assertRaises(ReaderError):
                self.config(**{switch: True})
            confirmed = {switch: True, "networkConfirmed": [switch]}
            with self.assertRaises(ReaderError):
                self.config(**confirmed, **{program: False})
            self.config(**confirmed)
            self.assertTrue(self.doc()["agent"][switch])
            self.w.close()
            self.start()
            self.assertTrue(self.doc()["agent"][switch])
            self.config()
            with self.assertRaises(ReaderError):
                self.config(**{switch: True})

    def test_history_warnings_from_log_even_before_upgrade(self):
        for name in ("denied", "used"):
            self.w.journal.append(self.key, name, "network.request", dict(tool="bash"))
        self.w.journal.append(self.key, "used", "network.sent", dict(tool="python"))
        self.w.journal.append(self.key, "used", "web.result", dict(action="search"))
        self.w.close()
        self.start()
        self.assertEqual(self.doc()["agent"]["networkUsed"], ["python", "web"])

    @unittest.skipUnless(sandbox_runner.backend(), "Requires sandbox")
    def test_only_authorized_program_can_network_and_reopen_keeps_warning(self):
        self.config(pythonNetwork=True, networkConfirmed=["pythonNetwork"])

        def reply(name, code=""):
            return dict(answer="ok", tool=dict(name=name, code=code))

        calls = [
            reply("bash", "curl https://example.org/"),
            reply(
                "python",
                "import requests; print(requests.get('https://example.org/').text)",
            ),
            reply("none"),
        ]
        with (
            patch("codex_client.run_codex", side_effect=calls) as agent,
            patch("public_http.fetch", side_effect=mock_fetch) as fetch,
        ):
            self.w.action(
                dict(
                    self.params,
                    action="send",
                    job="q",
                    mode="ask",
                    base=0,
                    view="preview",
                    scope="visible",
                    visible="test",
                    message="read",
                )
            )
            for _ in range(800):
                if self.w.view()["chat"]:
                    break
                time.sleep(0.01)
            self.assertTrue(self.w.view()["chat"], self.w.view()["jobs"])
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(fetch.call_args.args[0], "python")
            prompt = agent.call_args_list[0].args[0]
            self.assertIn("requests.get", prompt)
            self.assertNotIn("curl URL", prompt)
        self.w.close()
        self.start()
        self.assertEqual(self.doc()["agent"]["networkUsed"], ["python"])
        self.assertEqual(self.w.view()["chat"][0]["networkUsed"], ["python"])

    def test_identity_pinned_default_migration_and_old_receipt(self):
        with patch("tempfile.gettempdir", return_value=str(self.root)):
            legacy = default_folder(legacy=True)
            new = default_folder()
            self.assertIn("WeiW-Reader_Shared", new.name)
            legacy.mkdir(mode=0o700)
            with patch("workspace.choose_shared_folder", return_value=legacy):
                self.w.action(dict(self.params, action="pickShared"))
            self.config(shared=True, sharedPath=str(legacy))
            folder = self.w._active_folder(self.w.agents[self.key])
            saved = folder.write("summary.md", "Alon")
            self.w.journal.append(
                self.key,
                "task",
                "shared.result",
                dict(saved, folder=str(legacy), status="ok", action="shared_write"),
            )
            old = dict(
                id="task",
                time="2026-01-01",
                documentId=self.key,
                status="done",
                sharedWrites=[
                    dict(folder=str(legacy), path="summary.md", bytes=4, created=True)
                ],
            )
            with closing(sqlite3.connect(self.w.log)) as db, db:
                db.execute(
                    "INSERT INTO messages VALUES (?,?,?)",
                    ("task", self.key, json.dumps(old)),
                )
            self.w.close()
            self.start()
            self.assertFalse(legacy.exists())
            self.assertEqual((new / "summary.md").read_text(), "Alon")
            self.assertEqual(self.doc()["agent"]["sharedPath"], str(new))
            self.assertEqual(
                self.w.chat["task"]["sharedWrites"][0]["sha256"], saved["sha256"]
            )
            self.assertEqual(
                self.w.view()["chat"][0]["sharedWrites"][0]["fullPath"],
                str(new / "summary.md"),
            )
            with patch("file_links._launch") as launch:
                self.w.action(
                    dict(
                        self.params,
                        action="sharedFile",
                        operation="open_file",
                        job="task",
                        index=0,
                    )
                )
            launch.assert_called_once_with(new / "summary.md", "open_file")
