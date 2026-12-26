"""Check CLI arguments and startup failures without launching a real model."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import codex_client
from errors import ReaderError


class Launcher(unittest.TestCase):
    @patch("codex_client.sys.platform", "darwin")
    @patch("codex_client.subprocess.run")
    @patch("codex_client._invoke")
    def test_rosetta_loader_retry(self, invoke, hardware):
        hardware.return_value.stdout = b"1\n"
        invoke.side_effect = [
            (1, b"Missing optional dependency @openai/codex-darwin-x64"),
            (0, b""),
        ]
        cli = ["codex", "exec"]
        self.assertEqual(codex_client._launch(cli, ".", {}, "example"), (0, b""))
        self.assertEqual(invoke.call_args.args[0], ["/usr/bin/arch", "-arm64", *cli])

    @patch("codex_client._invoke", return_value=(1, b"network failure"))
    def test_no_retry_after_request_failure(self, invoke):
        codex_client._launch(["codex", "exec"], ".", {}, "example")
        invoke.assert_called_once()

    @patch("codex_client.codex_home", return_value=Path("/unused"))
    @patch("codex_client._command", return_value=["codex"])
    def test_prompt_is_stdin_and_schema_matches_mode(self, *mocks):
        def fake(cli, tmp, env, prompt):
            self.assertEqual(prompt, "test-input")
            self.assertNotIn(prompt, cli)
            self.assertIn("--ephemeral", cli)
            self.assertIn("memories", cli)
            self.assertIn('default_permissions="weiw"', cli)
            self.assertIn(
                'permissions.weiw.filesystem={":workspace_roots"="read"}', cli
            )
            self.assertIn("permissions.weiw.network.enabled=false", cli)
            self.assertEqual(cli[-1], "-")
            schema = json.loads((Path(tmp) / "reply.json").read_text(encoding="utf-8"))
            self.assertEqual(set(schema["properties"]), fields)
            (Path(tmp) / "last.json").write_text('{"answer":"ok"}', encoding="utf-8")
            return 0, b""

        for rev, learn, fields in [
            (False, False, {"answer"}),
            (True, True, {"answer", "edits", "signals"}),
        ]:
            with patch("codex_client._launch", side_effect=fake):
                self.assertEqual(
                    codex_client.run_codex("test-input", rev, learn), {"answer": "ok"}
                )

    def test_profile_ignores_host_automation(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"CODEX_HOME": home}
            profile = Path(home) / "config.toml"
            profile.write_text(
                'model="gpt-example"\nmodel_reasoning_effort="high"\n'
                'cli_auth_credentials_store="file"\nnotify=["unsafe"]\n'
                '[mcp_servers.example]\ncommand="unsafe"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                codex_client._profile(env),
                [
                    'model="gpt-example"',
                    'model_reasoning_effort="high"',
                    'cli_auth_credentials_store="file"',
                ],
            )
            with patch("codex_client._environment", return_value=env):
                self.assertEqual(codex_client.configured_model(), "gpt-example")
            profile.write_text('model_provider="private"', encoding="utf-8")
            with patch("codex_client._environment", return_value=env):
                self.assertIsNone(codex_client.configured_model())
            with self.assertRaisesRegex(ReaderError, "OpenAI"):
                codex_client._profile(env)

    @patch("codex_client._environment", return_value={})
    @patch("codex_client._command", return_value=["codex"])
    def test_saved_session_resumes_explicit_id_with_current_schema(self, *mocks):
        thread = "12345678-abcd-1234-5678-0123456789ab"
        session = {"id": None}
        events = []

        def fake(cli, tmp, env, prompt):
            self.assertNotIn("--ephemeral", cli)
            self.assertNotIn("--last", cli)
            self.assertIn("--ignore-user-config", cli)
            self.assertIn("--ignore-rules", cli)
            self.assertIn("mcp_servers={}", cli)
            self.assertIn("skip_host_skill_discovery", cli)
            for feature in (
                "shell_tool",
                "plugins",
                "apps",
                "hooks",
                "memories",
                "code_mode_host",
            ):
                self.assertEqual(cli[cli.index(feature) - 1], "--disable")
            schema = json.loads((Path(tmp) / "reply.json").read_text(encoding="utf-8"))
            reply = dict(answer="ok")
            if prompt == "first":
                self.assertNotIn("resume", cli)
                self.assertIn("--no-subagents", cli)
                self.assertNotIn("tool", schema["properties"])
            else:
                self.assertLess(cli.index("--output-schema"), cli.index("resume"))
                self.assertEqual(cli[-3:], ["resume", thread, "-"])
                self.assertIn("tool", schema["required"])
                spec = schema["properties"]["tool"]
                self.assertEqual(spec["properties"]["name"]["enum"], ["none", "python"])
                self.assertEqual(spec["required"], ["name", "code"])
                reply["tool"] = dict(name="python", code="print(1)")
            (Path(tmp) / "last.json").write_text(json.dumps(reply), encoding="utf-8")
            records = [
                dict(type="thread.started", thread_id=thread),
                dict(type="turn.started"),
                dict(
                    type="item.completed", item=dict(type="reasoning", text="private")
                ),
                dict(
                    type="turn.completed",
                    usage=dict(
                        input_tokens=7,
                        output_tokens=3,
                        cached_input_tokens="private",
                        details="private",
                    ),
                ),
            ]
            (Path(tmp) / "events.jsonl").write_text(
                "\n".join(map(json.dumps, records)), encoding="utf-8"
            )
            return 0, b"private"

        with patch("codex_client._launch", side_effect=fake):

            def event(k, v):
                events.append((k, v))

            codex_client.run_codex("first", False, session=session, event=event)
            self.assertEqual(session, dict(id=thread))
            tool = codex_client.run_codex(
                "next", False, session=session, tools=("python",), event=event
            )["tool"]
            self.assertEqual(tool, dict(name="python", code="print(1)"))
        self.assertEqual(
            [k for k, v in events],
            ["cli.start", "cli.thread", "cli.turn", "cli.usage", "cli.done"] * 2,
        )
        self.assertEqual(events[3][1], dict(input_tokens=7, output_tokens=3))
        self.assertEqual(events[6][1], dict(resumed=True))
        self.assertNotIn("private", str(events))
        self.assertNotIn(thread, str(events))

    @patch("codex_client._environment", return_value={})
    @patch("codex_client._command", return_value=["codex"])
    def test_invalid_session_and_tool_responses_fail_closed(self, *mocks):
        thread = "12345678-abcd-1234-5678-0123456789ab"

        def fake(cli, tmp, env, prompt):
            (Path(tmp) / "last.json").write_text(
                '{"answer":"ok","tool":{"name":"bash","code":"echo hello"}}',
                encoding="utf-8",
            )
            if prompt != "missing":
                (Path(tmp) / "events.jsonl").write_text(
                    json.dumps(dict(type="thread.started", thread_id=thread)),
                    encoding="utf-8",
                )
            return 0, b""

        with patch("codex_client._launch", side_effect=fake) as launch:
            with self.assertRaisesRegex(ReaderError, "会话标识"):
                codex_client.run_codex("", False, session=dict(id="--last"))
            with self.assertRaisesRegex(ReaderError, "沙箱工具"):
                codex_client.run_codex("", False, tools=("shell",))
            launch.assert_not_called()
            session = {}
            with self.assertRaisesRegex(ReaderError, "会话标识"):
                codex_client.run_codex("missing", False, session=session)
            with self.assertRaisesRegex(ReaderError, "未授权"):
                codex_client.run_codex("", False, session=session, tools=("python",))
            self.assertEqual(session, {})
            with self.assertRaisesRegex(ReaderError, "指定会话"):
                codex_client.run_codex("", False, session=dict(id="f" + thread[1:]))

    @patch("codex_client._environment", return_value={})
    @patch("codex_client._command", return_value=["codex"])
    def test_cli_errors_do_not_disclose_diagnostics(self, *mocks):
        def fake(cli, tmp, env, prompt):
            (Path(tmp) / "events.jsonl").write_text(
                '{"type":"error","message":"private 401"}\n', encoding="utf-8"
            )
            return 1, b"private"

        events = []
        with patch("codex_client._launch", side_effect=fake):
            with self.assertRaisesRegex(ReaderError, "登录已失效"):
                codex_client.run_codex(
                    "", False, event=lambda k, v: events.append((k, v))
                )
        self.assertNotIn("private", str(events))
        self.assertEqual([k for k, v in events], ["cli.start", "cli.error", "cli.done"])

    def test_cli_events_arrive_before_exit_across_partial_writes(self):
        # Use a real subprocess, with no model or network involved. It refuses
        # to finish successfully until the caller receives the turn event.
        script = r"""
import os, sys, time
sys.stdin.read()
sys.stdout.write('{"type":"turn.')
sys.stdout.flush()
time.sleep(0.2)
print('started"}', flush=True)
deadline = time.monotonic() + 4
while not os.path.exists('ack'):
    if time.monotonic() > deadline:
        sys.exit(1)
    time.sleep(0.02)
"""
        with tempfile.TemporaryDirectory() as tmp:

            def emit(kind, payload):
                self.assertEqual((kind, payload), ("cli.turn", {}))
                (Path(tmp) / "ack").touch()

            code, _, session = codex_client._trace(
                [sys.executable, "-c", script, "--json"],
                tmp,
                os.environ.copy(),
                "test",
                None,
                emit,
            )
            self.assertEqual(code, 0)
            self.assertIsNone(session)

    def test_profile_priority_and_invalid_override(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ):
            home = Path(tmp)
            default, pro = home / ".codex", home / ".codexpro"
            default.mkdir()
            pro.mkdir()
            os.environ.pop("CODEX_HOME", None)
            with patch("codex_client.Path.home", return_value=home):
                self.assertEqual(codex_client.codex_home(), default)
                (pro / "auth.json").touch()
                self.assertEqual(codex_client.codex_home(), pro)
                (default / "config.toml").touch()
                self.assertEqual(codex_client.codex_home(), default)
                (pro / "config.toml").touch()
                self.assertEqual(codex_client.codex_home(), pro)
                os.environ["CODEX_HOME"] = str(default)
                self.assertEqual(codex_client.codex_home(), default)
                for invalid in ("relative", str(home / "missing")):
                    os.environ["CODEX_HOME"] = invalid
                    with self.assertRaisesRegex(ReaderError, "CODEX_HOME"):
                        codex_client.codex_home()

    @patch("codex_client.WINDOWS", True)
    def test_windows_executable_and_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(
                os.environ,
                PATH=tmp,
                CODEX_HOME=tmp,
                SYSTEMROOT=tmp,
                APPDATA=tmp,
                USERPROFILE=tmp,
                LOCALAPPDATA=tmp,
                UNRELATED_SECRET="private",
            ):
                env = codex_client._environment()
            exe = Path(tmp) / "codex.exe"
            exe.touch()
            self.assertEqual(codex_client._command(env), [str(exe)])
            for key in ("SYSTEMROOT", "USERPROFILE", "LOCALAPPDATA"):
                self.assertEqual(env[key], tmp)
            self.assertNotIn("UNRELATED_SECRET", env)
            self.assertEqual(env["PATH"].split(os.pathsep)[-1], str(Path(tmp) / "npm"))
            exe.unlink()
            (Path(tmp) / "codex.cmd").touch()
            with self.assertRaisesRegex(ReaderError, "codex.exe"):
                codex_client._command({"PATH": tmp})

    @patch("codex_client.WINDOWS", True)
    def test_windows_npm_shim_direct_node_utf8_round_trip(self):
        node = shutil.which("node.exe" if os.name == "nt" else "node")
        if not node:
            self.skipTest("Node.js is required for the npm integration test")
        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "用户 & data"
            npm = appdata / "npm"
            entry = npm / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
            entry.parent.mkdir(parents=True)
            (npm / "codex.cmd").write_text("@exit /b 1", encoding="ascii")
            entry.write_text(
                """const fs = require("fs");
                if (!process.argv.includes('approval_policy="never"')) process.exit(1);
                const output = process.argv[process.argv.indexOf("-o") + 1];
                fs.writeFileSync(output, JSON.stringify({answer: fs.readFileSync(0, "utf8")}));""",
                encoding="utf-8",
            )
            if os.name != "nt":
                (npm / "node.exe").symlink_to(node)
            message = "改写讲稿 🧪 & %PATH% | ^"
            with patch.dict(
                os.environ,
                CODEX_HOME=tmp,
                APPDATA=str(appdata),
                PATH=os.pathsep.join([str(npm), str(Path(node).parent)]),
            ):
                self.assertEqual(
                    codex_client.run_codex(message, False), {"answer": message}
                )

    @patch("codex_client.WINDOWS", True)
    @patch("codex_client.subprocess.run", side_effect=OSError)
    @patch("codex_client.subprocess.Popen")
    def test_windows_timeout_targets_tree_then_falls_back(self, popen, stop):
        proc = popen.return_value
        proc.pid = 123
        proc.poll.return_value = None
        proc.communicate.side_effect = subprocess.TimeoutExpired("codex", 150)
        with self.assertRaisesRegex(ReaderError, "超时"):
            codex_client._invoke(["codex.exe"], ".", {"SYSTEMROOT": "Windows"}, "test")
        cmd = stop.call_args.args[0]
        self.assertEqual(Path(cmd[0]).name, "taskkill.exe")
        self.assertEqual(cmd[1:], ["/PID", "123", "/T", "/F"])
        proc.kill.assert_called_once()
        proc.communicate.assert_called_with(timeout=5)
