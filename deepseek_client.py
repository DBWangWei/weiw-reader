"""Stateless DeepSeek JSON completions for Dolphin's per-turn response schema."""

import json
import os
import socket
import ssl
import threading
import time
from concurrent import futures
from contextlib import closing, suppress
from http.client import HTTPException, HTTPSConnection

from document import clean_text, packed
from errors import ReaderError

MODELS = {"deepseek-flash": "DeepSeek Flash", "deepseek-v4-pro": "DeepSeek V4 Pro"}
_TIMEOUT = 150
_MAX_BYTES = 2 << 20
_SLOTS = threading.BoundedSemaphore(8)
_INVALID = "DeepSeek 本轮回复格式无效，请重试。"
_TIMED_OUT = "DeepSeek 等待超时，请稍后重试。"
_FAILED = "无法连接 DeepSeek，请检查网络和 TLS 证书后重试。"


def _key():
    value = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if value.isascii() and value.isprintable() and " " not in value:
        return value
    return ""


def available():
    return bool(_key())


def _example(schema, name=""):
    if schema["type"] == "object":
        return {k: _example(v, k) for k, v in schema["properties"].items()}
    if schema["type"] == "array":
        return []
    return "none" if name in ("name", "op") else ""


def prepare_prompt(prompt, schema):
    """Include the JSON example and contract in the exact text the caller logs."""
    return (
        prompt
        + "\n\nReturn only one JSON object matching this schema. No Markdown fences "
        "or extra fields. Write your reply in answer. Use the example defaults "
        "for unused fields.\nJSON schema:\n"
        + packed(schema)
        + "\nJSON example:\n"
        + packed(_example(schema))
    )


def _http_error(status):
    if status in (401, 403):
        return f"DeepSeek 身份验证失败（HTTP {status}），请检查 DEEPSEEK_API_KEY 和账户权限。"
    if status == 402:
        return "DeepSeek 账户余额不足，请充值后重试。"
    if status in (400, 413, 422):
        return "DeepSeek 未接受本次请求，请缩小选区或减少引用后重试。"
    if status in (408, 504):
        return _TIMED_OUT
    if status == 429:
        return "DeepSeek 请求过于频繁，请稍后重试。"
    return "DeepSeek 请求未完成，请稍后重试。"


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def _request(key, payload=None):
    """Two fixed HTTPS routes. Never follow redirects or retry a billed request."""
    timeout = _TIMEOUT if payload is not None else 10
    body = packed(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key}
    result = futures.Future()
    deadline = time.monotonic() + timeout
    sock = None

    # Socket timeouts alone cover neither slow DNS nor repeated keep-alive
    # whitespace. Bound waiting and prevent a late connection sending the prompt.
    def send():
        nonlocal sock
        try:
            # Verify the host and certificate without inheriting SSLKEYLOGFILE.
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_default_certs()
            with closing(
                HTTPSConnection("api.deepseek.com", timeout=timeout, context=context)
            ) as conn:
                conn.connect()
                sock = conn.sock
                if time.monotonic() >= deadline:
                    raise TimeoutError
                if body is None:
                    conn.request("GET", "/models", None, headers)
                else:
                    conn.request("POST", "/chat/completions", body, headers)
                with conn.getresponse() as response:
                    if response.status != 200:
                        raise ReaderError(_http_error(response.status))
                    expected = response.length
                    raw = response.read(_MAX_BYTES + 1)
                    if len(raw) > _MAX_BYTES:
                        raise ReaderError("DeepSeek 返回内容过长，请缩小范围后重试。")
                    if expected is not None and len(raw) != expected:
                        raise ReaderError(_INVALID)
            result.set_result(raw)
        except ReaderError as exc:
            result.set_exception(exc)
        except (TimeoutError, socket.timeout):
            result.set_exception(ReaderError(_TIMED_OUT))
        except Exception:
            # Never propagate server diagnostics or transport internals.
            result.set_exception(ReaderError(_FAILED))
        finally:
            _SLOTS.release()

    if not _SLOTS.acquire(blocking=False):
        raise ReaderError("DeepSeek 请求繁忙，请稍后重试。")
    try:
        threading.Thread(target=send, daemon=True).start()
    except RuntimeError:
        _SLOTS.release()
        raise ReaderError(_FAILED) from None
    try:
        raw = result.result(timeout=timeout)
    except futures.TimeoutError:
        if sock is not None:
            with suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
        raise ReaderError(_TIMED_OUT) from None
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError, OverflowError):
        raise ReaderError(_INVALID) from None


def check_connection():
    """Authenticate without sending a prompt or any part of the document."""
    key = _key()
    if not key:
        raise ReaderError("请设置 DEEPSEEK_API_KEY 后重启工作台。")
    result = _request(key)
    items = result.get("data") if isinstance(result, dict) else None
    if not isinstance(items, list) or not any(
        isinstance(m, dict) and isinstance(m.get("id"), str) for m in items
    ):
        raise ReaderError("未能读取 DeepSeek 模型列表，请稍后重试。")


def _validate(value, schema, key):
    """Validate the closed object, array and string subset used by the reader."""
    kind = schema["type"]
    if kind == "object" and isinstance(value, dict):
        props = schema["properties"]
        if value.keys() - props.keys() or set(schema["required"]) - value.keys():
            raise ReaderError(_INVALID)
        for field, item in value.items():
            _validate(item, props[field], key)
    elif kind == "array" and isinstance(value, list):
        for item in value:
            _validate(item, schema["items"], key)
    elif kind == "string" and isinstance(value, str):
        clean_text(value, _MAX_BYTES, empty=True)
        if key in value or ("enum" in schema and value not in schema["enum"]):
            raise ReaderError(_INVALID)
    else:
        raise ReaderError(_INVALID)


def _reply(data, schema, key):
    choices = data.get("choices")
    if (
        "error" in data
        or not isinstance(choices, list)
        or len(choices) != 1
        or not isinstance(choices[0], dict)
    ):
        raise ReaderError(_INVALID)
    choice = choices[0]
    if choice.get("finish_reason") == "length":
        raise ReaderError("DeepSeek 回复被截断，请缩小范围后重试。")
    message = choice.get("message")
    if (
        choice.get("finish_reason") != "stop"
        or not isinstance(message, dict)
        or message.get("role") != "assistant"
        or message.get("tool_calls")
        or message.get("server_tool_calls")
        or not isinstance(message.get("content"), str)
    ):
        raise ReaderError(_INVALID)
    if not message["content"].strip():
        raise ReaderError("DeepSeek 返回了空回复，请重试。")
    reply = json.loads(message["content"], object_pairs_hook=_unique)
    _validate(reply, schema, key)
    return reply


def complete(model, prompt, schema, event=None):
    if not isinstance(model, str) or model not in MODELS:
        raise ReaderError("请选择支持的 DeepSeek 模型。")
    key = _key()
    if not key:
        raise ReaderError("请设置有效的 DEEPSEEK_API_KEY 环境变量并重启工作台。")
    emit = event or (lambda kind, payload: None)
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "thinking": {"type": "disabled"},
        "response_format": {"type": "json_object"},
        "stream": False,
        "max_tokens": 32768,
    }
    start = time.monotonic()
    emit("deepseek.start", {"model": model})
    usage = {}
    try:
        data = _request(key, payload)
        if not isinstance(data, dict):
            raise ReaderError(_INVALID)
        counts = data.get("usage")
        if isinstance(counts, dict):
            for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
                count = counts.get(field)
                if type(count) is int and 0 <= count <= 2**31 - 1:
                    usage[field] = count
        return _reply(data, schema, key)
    except (TimeoutError, socket.timeout):
        raise ReaderError(_TIMED_OUT) from None
    except (OSError, HTTPException):
        raise ReaderError(_FAILED) from None
    except (ValueError, RecursionError, OverflowError):
        raise ReaderError(_INVALID) from None
    finally:
        emit(
            "deepseek.done",
            {
                "model": model,
                "elapsed_ms": round((time.monotonic() - start) * 1000),
                "usage": usage,
            },
        )
