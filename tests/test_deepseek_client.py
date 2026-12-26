"""Synthetic DeepSeek replies only. No environment credentials or network access."""

import json
import socket
import ssl
import threading
import unittest
from http.client import BadStatusLine
from unittest.mock import patch

import deepseek_client as client
from codex_client import reply_schema
from errors import ReaderError

KEY = "sk-synthetic-test-credential"
PRIVATE = "remote private data"
FLASH = "deepseek-flash"
PRO = "deepseek-v4-pro"
ASK = reply_schema(False)


def envelope(content, finish="stop", **fields):
    message = dict(role="assistant", content=content, reasoning_content=PRIVATE)
    message.update(fields)
    return dict(choices=[dict(message=message, finish_reason=finish)], model=PRIVATE)


class DeepSeekTests(unittest.TestCase):
    def setUp(self):
        env = patch("deepseek_client.os", environ={"DEEPSEEK_API_KEY": KEY})
        self.env = env.start().environ
        self.addCleanup(env.stop)
        https = patch("deepseek_client.HTTPSConnection")
        self.https = https.start()
        self.addCleanup(https.stop)
        self.conn = self.https.return_value
        self.response = self.conn.getresponse.return_value.__enter__.return_value
        self.response.status = 200
        self.response.length = None
        self.events = []

    def complete(self, model=FLASH, prompt="prepared", schema=ASK):
        def event(kind, payload):
            self.events.append((kind, payload))

        return client.complete(model, prompt, schema, event)

    def fail_safely(self, pattern="DeepSeek", **options):
        with self.assertRaisesRegex(ReaderError, pattern) as failure:
            self.complete(**options)
        for secret in (KEY, PRIVATE):
            self.assertNotIn(secret, str(failure.exception))
            self.assertNotIn(secret, repr(self.events))

    def test_availability_checks_only_environment_and_invalid_models_never_send(self):
        self.assertIs(client.available(), True)
        for model in ("other", PRO + "/fake", None, [], KEY):
            self.fail_safely(model=model)
        self.env.clear()
        self.assertIs(client.available(), False)
        self.fail_safely("DEEPSEEK_API_KEY")
        for bad in ("   ", "two words", "bad\nHeader: x", "非 ASCII", "x\x00"):
            self.env["DEEPSEEK_API_KEY"] = bad
            self.assertIs(client.available(), False)
            self.fail_safely("DEEPSEEK_API_KEY")
        self.https.assert_not_called()

    def test_connection_check_only_fetches_model_list(self):
        self.response.read.return_value = json.dumps({"data": [{"id": FLASH}]}).encode()
        client.check_connection()
        method, path, body, headers = self.conn.request.call_args.args
        self.assertEqual((method, path, body), ("GET", "/models", None))
        self.assertEqual(headers["Authorization"], "Bearer " + KEY)
        self.response.status = 401
        with self.assertRaisesRegex(ReaderError, "401"):
            client.check_connection()
        self.response.read.assert_called_once()

    def test_fixed_endpoint_auth_and_exact_single_user_message(self):
        self.env.update(DEEPSEEK_BASE_URL="https://example.org", HTTPS_PROXY=PRIVATE)
        prompt = client.prepare_prompt("中文 <&> 🐬\n\n", ASK)
        self.assertTrue(prompt.startswith("中文 <&> 🐬\n\n"))
        self.assertIn("JSON", prompt)
        self.assertEqual(json.loads(prompt.splitlines()[-1]), {"answer": ""})
        data = envelope('{"answer":"🧩"}')
        data["usage"] = dict(prompt_tokens=5, completion_tokens=3, total_tokens=8)
        self.response.read.return_value = b" \n" + json.dumps(data).encode()
        for model in (FLASH, PRO):
            self.events.clear()
            self.assertEqual(self.complete(model, prompt), {"answer": "🧩"})
            args, kwargs = self.https.call_args
            self.assertEqual(args, ("api.deepseek.com",))
            self.assertTrue(0 < kwargs["timeout"] <= 150)
            self.assertEqual(kwargs["context"].verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(kwargs["context"].check_hostname)
            self.assertIsNone(getattr(kwargs["context"], "keylog_filename", None))
            method, path, body, headers = self.conn.request.call_args.args
            self.assertEqual((method, path), ("POST", "/chat/completions"))
            self.assertEqual(headers["Authorization"], "Bearer " + KEY)
            self.assertEqual(headers["Content-Type"], "application/json")
            self.assertNotIn(KEY.encode(), body)
            request = json.loads(body)
            self.assertEqual(request["model"], model)
            self.assertEqual(request["messages"], [dict(role="user", content=prompt)])
            self.assertEqual(request["thinking"], {"type": "disabled"})
            self.assertEqual(request["response_format"], {"type": "json_object"})
            self.assertIs(request["stream"], False)
            self.assertGreater(request["max_tokens"], 0)
            self.assertNotIn("tools", request)
            self.assertEqual(len(self.events), 2)
            self.assertEqual(self.events[0], ("deepseek.start", {"model": model}))
            kind, done = self.events[1]
            self.assertEqual(kind, "deepseek.done")
            self.assertEqual(done["model"], model)
            self.assertEqual(done["usage"], data["usage"])
            self.assertGreaterEqual(done["elapsed_ms"], 0)
            for private in (KEY, PRIVATE, prompt):
                self.assertNotIn(private, repr(self.events))
        self.assertEqual(self.conn.close.call_count, 2)

    @patch("deepseek_client._request")
    def test_only_known_integer_usage_counts_are_logged(self, post):
        data = envelope('{"answer":"ok"}')
        data["usage"] = dict(
            prompt_tokens=1, completion_tokens=True, total_tokens=-1, other=PRIVATE
        )
        post.return_value = data
        self.assertEqual(self.complete(), {"answer": "ok"})
        self.assertEqual(self.events[-1][1]["usage"], {"prompt_tokens": 1})
        data["usage"] = {"prompt_tokens": PRIVATE, "total_tokens": 2**60}
        self.complete()
        self.assertEqual(self.events[-1][1]["usage"], {})
        self.assertNotIn(PRIVATE, repr(self.events))

    @patch("deepseek_client._request")
    def test_contract_and_all_nested_fields_checked_before_tool_dispatch(self, post):
        schema = reply_schema(
            True, True, suggest=True, operations=("none", "find"), tools=("python",)
        )
        prompt = client.prepare_prompt("task", schema)
        self.assertEqual(json.loads(prompt.splitlines()[-3]), schema)
        default = json.loads(prompt.splitlines()[-1])
        self.assertEqual(
            default,
            dict(
                answer="",
                signals=[],
                edits=[],
                canvasAction=dict(op="none", text="", query="", color=""),
                tool=dict(name="none", code=""),
            ),
        )
        call = dict(default, answer="计算", tool=dict(name="python", code="print(1)"))
        post.return_value = envelope(json.dumps(call))
        self.assertEqual(self.complete(prompt=prompt, schema=schema), call)
        post.assert_called_once()
        signal = dict(kind="style", key="语气", value="正式", evidence="以后用正式语气")
        edit = dict(id="selection", text="x")
        action = dict(default["canvasAction"], op="find", query="x")
        final = dict(
            default, answer="完成", signals=[signal], edits=[edit], canvasAction=action
        )
        post.return_value = envelope(json.dumps(final))
        self.assertEqual(self.complete(schema=schema), final)
        for field in call:
            post.return_value = envelope(
                json.dumps({k: v for k, v in call.items() if k != field})
            )
            self.fail_safely(schema=schema)
        for change in (
            dict(answer=[]),
            dict(answer="\ud800"),
            dict(answer="\x00"),
            dict(reasoning_content=PRIVATE),
            dict(tool=dict(name="bash", code="pwd")),
            dict(tool=dict(name="python", code=123)),
            dict(tool=dict(name="python", code=KEY)),
            dict(tool=dict(name="python")),
            dict(tool=dict(call["tool"], path=PRIVATE)),
            dict(canvasAction=dict(action, op="delete")),
            dict(canvasAction=dict(action, color=False)),
            dict(canvasAction=dict(action, start=0)),
            dict(signals={}),
            dict(signals=[signal, None]),
            dict(signals=[dict(signal, kind="other")]),
            dict(signals=[dict(signal, evidence=0)]),
            dict(edits=[edit, dict(edit, text=None)]),
            dict(edits=[dict(edit, path="x")]),
            dict(edits=[dict(text="x")]),
        ):
            with self.subTest(change=change):
                post.return_value = envelope(json.dumps(dict(call, **change)))
                self.fail_safely(schema=schema)
        post.return_value = envelope(json.dumps(call))
        self.fail_safely(schema=ASK)

    @patch("deepseek_client._request")
    def test_teaching_connection_required_and_typed(self, post):
        schema = reply_schema(False, teaching=True)
        prompt = client.prepare_prompt("lesson", schema)
        connection = dict.fromkeys(("from", "relation", "to", "reason", "boundary"), "")
        self.assertEqual(json.loads(prompt.splitlines()[-1])["connection"], connection)
        result = dict(answer="讨论", connection=connection)
        post.return_value = envelope(json.dumps(result))
        self.assertEqual(self.complete(schema=schema), result)
        for bad in (None, {}, dict(connection, boundary=[]), dict(connection, other=1)):
            post.return_value = envelope(json.dumps(dict(result, connection=bad)))
            self.fail_safely(schema=schema)

    @patch("deepseek_client._request")
    def test_only_one_complete_json_assistant_reply_is_accepted(self, post):
        valid = '{"answer":"ok"}'
        for bad in (
            None,
            [],
            {},
            dict(choices=[None]),
            dict(choices=[]),
            dict(choices=[{}]),
            dict(envelope(valid), error=PRIVATE),
            dict(choices=envelope(valid)["choices"] * 2),
            envelope(valid, role="user"),
            envelope(valid, tool_calls=[{}]),
            envelope(valid, server_tool_calls=[{}]),
            envelope(valid, finish=None),
            envelope(valid, finish="length"),
            envelope(valid, finish="tool_calls"),
            envelope(valid, finish="content_filter"),
            envelope(None),
            envelope([]),
            envelope(" \n "),
            envelope("null"),
            envelope('{"answer":"ok","answer":"no"}'),
            envelope("[" * 2000 + "]" * 2000),
            envelope("not JSON " + PRIVATE),
            envelope(json.dumps({"answer": "Bearer " + KEY})),
        ):
            with self.subTest(data=bad):
                post.return_value = bad
                self.fail_safely()

    def test_no_redirects_or_remote_error_body_and_no_retries(self):
        self.response.read.return_value = (KEY + PRIVATE).encode()
        for status, pattern in (
            (301, "DeepSeek"),
            (307, "DeepSeek"),
            (401, "DEEPSEEK_API_KEY"),
            (402, "余额"),
            (429, "频繁"),
            (503, "DeepSeek"),
        ):
            self.conn.reset_mock()
            self.response.status = status
            self.fail_safely(pattern)
            self.conn.request.assert_called_once()
            self.response.read.assert_not_called()
            self.conn.close.assert_called_once()
            self.assertEqual(self.events[-1][0], "deepseek.done")

    def test_bounded_read_and_safe_transport_errors(self):
        for raw in (b"\xff", b'{"choices":[],"choices":[]}', PRIVATE.encode()):
            self.response.read.return_value = raw
            self.fail_safely()
        valid = json.dumps(envelope('{"answer":"ok"}')).encode()
        self.response.length = len(valid) + 1
        self.response.read.return_value = valid
        self.fail_safely()
        self.response.read.side_effect = lambda size: b"x" * size
        self.fail_safely("过长")
        self.response.read.assert_called_with(client._MAX_BYTES + 1)
        for error in (
            OSError(PRIVATE),
            BadStatusLine(KEY),
            socket.timeout(PRIVATE),
            RuntimeError(KEY),
        ):
            self.conn.request.side_effect = error
            self.fail_safely()

    def test_slow_connection_cannot_send_after_deadline(self):
        resume, closed = threading.Event(), threading.Event()
        self.conn.connect.side_effect = lambda: resume.wait(timeout=3)
        self.conn.close.side_effect = closed.set
        try:
            with patch("deepseek_client._TIMEOUT", 0.02):
                self.fail_safely("超时")
        finally:
            resume.set()
        self.assertTrue(closed.wait(timeout=3))
        self.conn.request.assert_not_called()

    def test_slow_response_is_interrupted_at_deadline(self):
        reading, resume, closed = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )

        def stall(size):
            reading.set()
            resume.wait(timeout=3)
            return b""

        def expire(future, timeout):
            self.assertTrue(reading.wait(timeout=3))
            raise client.futures.TimeoutError

        self.conn.close.side_effect = closed.set
        self.response.read.side_effect = stall
        try:
            with patch.object(client.futures.Future, "result", expire):
                self.fail_safely("超时")
            self.conn.sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)
        finally:
            resume.set()
        self.assertTrue(closed.wait(timeout=3))
