"""Local launch, authenticated HTTP API and asynchronous document operations."""

import argparse
import hashlib
import http.client
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime as _JournalClock
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import model_catalog
from codex_client import respond
from document import (
    ROOT,
    atomic_write,
    clean_text,
    document_id,
    load_document,
    packed,
    render_document,
    themed_page,
    validate_changes,
)
from errors import ReaderError
from file_lock import acquire_lock, release_lock
from history import Conflict, Journal
from media_source import MEDIA_TYPES, byte_range, media_ticket
from message_edits import MessageEdits
from preferences import Preferences, _now
from ranges import (
    RangeConflict,
    apply_patches,
    make_patches,
    overlaps,
    rebase_parts,
    rebase_patches,
    replacement_patches,
)
from scope import check_scope
from templates import Templates
from version import APP_VERSION

PORT = 45683


def default_data_dir():
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path.home() / "Library" / "Application Support"
    return base / "WeiW Reader Standalone"


def open_browser(link):
    try:
        if sys.platform == "win32":
            os.startfile(link)
        elif sys.platform == "darwin":
            subprocess.Popen(["/usr/bin/open", link])
        else:
            return webbrowser.open(link)
        return True
    except (OSError, webbrowser.Error):
        return False


def parse_input(raw, blocks, info):
    msg = clean_text(raw.get("message"), 6000).strip()
    page = raw.get("page")
    if type(page) is not int or page not in {v["page"] for v in info.values()}:
        raise ValueError("page")
    spans = raw.get("parts", [])
    if not isinstance(spans, list) or len(spans) > 100:
        raise ReaderError("请缩小引用范围后重试。")
    ids = []
    pieces = []
    offsets = []
    order = list(info)
    for p in spans:
        if type(p) is not dict:
            raise ValueError("part")
        i = p.get("id")
        a = p.get("start")
        b = p.get("end")
        if (
            not isinstance(i, str)
            or i not in blocks
            or type(a) is not int
            or type(b) is not int
            or not 0 <= a < b <= len(blocks[i])
        ):
            raise ValueError("selection")
        if ids and order.index(i) <= order.index(ids[-1]):
            raise ValueError("order")
        ids.append(i)
        pieces.append(blocks[i][a:b])
        offsets.append({"id": i, "start": a, "end": b})
    if ids:
        page = info[ids[0]]["page"]
    quote = "\n".join(pieces)
    if len(quote) > 8000:
        raise ReaderError("请选择 8,000 字以内的内容。")
    revision = msg.startswith("Revise:")
    if revision and not quote.strip():
        raise ReaderError("请先在左侧选中要修订的文字。")
    if revision and not msg[7:].strip():
        raise ReaderError("请在 Revise: 后面写下修改要求。")
    if revision and len(set(info[i]["page"] for i in ids)) > 1:
        raise ReaderError("修订请一次选择一页内的文字。")
    return ("revision" if revision else "question"), dict(
        message=msg, quote=quote, ids=ids, page=page, parts=offsets
    )


class Reader:
    request_limit = 410_000  # An edited message may contain 100,000 UTF-8 characters.

    def __init__(self, source, data_dir):
        self.templates = Templates(data_dir / "prompts")
        self.info = load_document(source)
        self.doc_id = document_id(source, self.info)
        self.file_name = source.name
        doc = data_dir / "documents" / self.doc_id
        doc.mkdir(exist_ok=True, parents=True)
        self._lease = (doc / "reader.lock").open("a+b")
        try:
            acquire_lock(self._lease, blocking=False)
        except OSError as exc:
            self._lease.close()
            if isinstance(exc, BlockingIOError):
                raise ReaderError(
                    "这份讲稿已在另一个进程中打开。请使用原窗口。"
                ) from exc
            raise
        self.output = doc / "latest.html"
        self.model_file = doc / "model.txt"
        self.model = self._load_model()
        self.prefs = Preferences(data_dir / "preferences.json", self.doc_id)
        self.pref_error = ""
        self.pref_rev = None
        db = doc / "history.sqlite3"
        base = {i: item["text"] for i, item in self.info.items()}
        self.journal = Journal(str(db), base)
        self.message_edits = MessageEdits(db)
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.RLock()
        self.jobs = {}
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="reader")
        self.serial = 0
        self.warning = ""
        self.order = max(
            [0] + [c["request"].get("order", 0) for c in self.journal.state()["chat"]]
        )
        # No silent replay of old conversations, especially after a reset.
        self.snapshot(self.journal.state())

    def close(self):
        self.pool.shutdown(wait=True)
        if not self._lease.closed:
            try:
                release_lock(self._lease)
            finally:
                self._lease.close()

    def document(self, boot):
        return render_document(self.info, boot)

    def _load_model(self):
        # Keep an unavailable model selected. Never route a request to a
        # different provider just because a key is missing or the file is bad.
        try:
            model = self.model_file.read_text(encoding="ascii").strip()
        except FileNotFoundError:
            return model_catalog.default_model()
        except (OSError, UnicodeError):
            return None
        return model if model in model_catalog.LABELS else None

    def snapshot(self, state):
        # Current text only. Omitting the baseline also keeps deleted text
        # out of the offline copy. No chat, local settings or credentials.
        data = {k: dict(v, text=state["blocks"][k]) for k, v in self.info.items()}
        atomic_write(
            self.output,
            render_document(data, {"version": state["version"], "blocks": {}}),
        )

    def prompt_editor(self):
        config = packed(dict(token=self.token, items=self.templates.entries()))
        return themed_page("prompts.html").replace("{{CONFIG}}", config).encode()

    # Methods of Reader. Only the journal commit and range reservation need the lock.
    @staticmethod
    def blocks_at(state, version):
        if type(version) is not int or not 0 <= version <= state["version"]:
            raise Conflict()
        blocks = state["blocks"].copy()
        for entry in reversed(state["history"][version + 1 :]):
            for change in entry["changes"]:
                blocks[change["id"]] = change["before"]
        return blocks

    @staticmethod
    def source_of(item, state):
        req = item["request"]
        if "origin" in req:
            return req["origin"]
        version = item["version"]
        if (
            item["kind"] == "revision"
            and state["history"][version]["time"] == item["time"]
        ):
            version -= 1
        return {
            "version": version,
            "parts": req.get("parts", []),
            "quote": req.get("quote", ""),
        }

    def locate(self, origin, state):
        if not origin["parts"]:
            return []
        parts = rebase_parts(origin["parts"], state["history"], origin["version"])
        words = "\n".join(
            state["blocks"][p["id"]][p["start"] : p["end"]] for p in parts
        )
        if words != origin["quote"]:
            raise RangeConflict()
        return parts

    def active_parts(self, state, skip=None):
        for jid, job in self.jobs.items():
            if jid != skip and job["kind"] == "revision" and job["status"] != "error":
                yield from self.locate(job["request"]["origin"], state)

    def settings(self):
        try:
            return self.prefs.state()
        except (OSError, ReaderError, ValueError, KeyError, TypeError):
            self.pref_error = "偏好文件读取失败，保留原文件。当前仅使用默认规则。"
            return None

    def view(self, known=None):
        with self.lock:
            preferences = self.settings()
            rev = preferences["rev"] if preferences else -1
            if self.pref_rev is not None and self.pref_rev != rev:
                self.serial += 1
            self.pref_rev = rev
            if known == str(self.serial):
                return {"serial": self.serial}
            state = self.journal.state()
            self.message_edits.apply(self.doc_id, state["chat"], slides=True)
            for n, item in enumerate(state["chat"]):
                origin = self.source_of(item, state)
                item["sourceText"] = origin["quote"]
                try:
                    item["target"] = self.locate(origin, state)
                except RangeConflict:
                    item["target"] = None
            jobs = []
            for job in self.jobs.values():
                parts = []
                if job["kind"] == "revision" and job["status"] != "error":
                    parts = self.locate(job["request"]["origin"], state)
                jobs.append({**job, "locked": parts})
            state.update(
                documentId=self.doc_id,
                fileName=self.file_name,
                model=self.model,
                modelLabel=model_catalog.LABELS.get(self.model),
                models=model_catalog.choices(),
                jobs=jobs,
                serial=self.serial,
                preferences=preferences,
                warning=self.warning or self.pref_error,
            )
            return state

    def saved(self, updated, base):
        self.serial += 1
        if updated["version"] != base:
            try:
                self.snapshot(updated)
                self.warning = ""
            except (OSError, ReaderError):
                self.warning = (
                    "已保存版本历史，磁盘上的网页副本未同步。请使用“导出讲稿”另存一份。"
                )

    def reserve(self, parts, state):
        if overlaps(parts, list(self.active_parts(state))):
            raise ReaderError(
                "所选文字与进行中的修订重叠。你可以就此提问，或另选一段修订。"
            )

    def prepare(self, raw, state):
        base = raw.get("base")
        blocks = self.blocks_at(state, base)
        direct = raw["action"] == "replace"
        src = raw.get("answerRef")
        if direct and not src:
            raise ValueError("no answer")
        whole = "replacementText" in raw
        if whole and not direct:
            raise ValueError("invalid replacement")
        if src is None:
            kind, request = parse_input(raw, blocks, self.info)
            origin = dict(version=base, parts=request["parts"], quote=request["quote"])
        else:
            if type(src) is not dict:
                raise ValueError("invalid answer")
            idx, a, b = (src.get(k) for k in ("index", "start", "end"))
            if any(type(i) is not int for i in (idx, a, b)) or not 0 <= idx < len(
                state["chat"]
            ):
                raise ValueError("invalid answer")
            # Only the explicit citation uses the display copy. Unrelated private
            # edits stay out of the recent conversation sent to the model.
            item = state["chat"][idx]
            item["index"] = idx
            self.message_edits.apply(self.doc_id, [item], slides=True)
            revision = (
                item.get("messageEdits", {}).get("assistant", {}).get("revision", 0)
            )
            if (
                type(src.get("revision", 0)) is not int
                or src.get("revision", 0) != revision
            ):
                raise ReaderError("回答已编辑，请重新选择。")
            if not 0 <= a < b <= len(item["answer"]) or item["request"].get("direct"):
                raise ValueError("invalid answer text")
            if b - a > 18000:
                raise ReaderError("请选择回答中不超过 18,000 字的片段。")
            selected = clean_text(item["answer"][a:b], 18000)
            if raw.get("selectedAnswer") != selected:
                raise ReaderError("回答选区已更新，请重新选择。")
            origin = self.source_of(item, state)
            page = item["request"]["page"]
            msg = (
                "用回答选段替换原文"
                if direct
                else clean_text(raw.get("message"), 6000).strip()
            )
            kind = "revision" if direct or msg.startswith("Revise:") else "question"
            if not direct and kind == "revision" and not msg[7:].strip():
                raise ReaderError("请填写修改要求。")
            request = dict(
                page=page,
                message=msg,
                quote=origin["quote"] if direct else selected,
                parts=[],
                ids=[],
                answerRef=dict(index=idx, start=a, end=b),
                answerQuote=selected,
                direct=direct,
            )
            if revision:
                request["answerRef"]["revision"] = revision
            if direct:
                # Applying a past answer is local and belongs to its source
                # conversation, even if the picker has since changed.
                model = item["request"].get("model", model_catalog.CODEX)
                request.update(model=model, modelLabel=model_catalog.LABELS[model])
            if whole:
                if item["kind"] != "question" or a != 0 or b != len(item["answer"]):
                    raise ReaderError("请从问题下方选择完整回答。")
                replacement = clean_text(raw["replacementText"], 18000)
                edited = replacement != selected
                request.update(
                    wholeAnswer=True,
                    edited=edited,
                    message="编辑完整回答后替换原文"
                    if edited
                    else "用完整回答替换原文",
                )
        if kind == "revision":
            if not direct:
                check_scope(request["message"], request["page"])
            parts = self.locate(origin, state)
            if not parts:
                raise ReaderError("这条回答没有关联原文。请先在讲稿中选中目标文字。")
            if len({self.info[p["id"]]["page"] for p in parts}) > 1:
                raise ReaderError("请在同一页内选择修订内容。")
            self.reserve(parts, state)
            request["parts"] = parts
            request["ids"] = [p["id"] for p in parts]
            origin = dict(version=state["version"], parts=parts, quote=origin["quote"])
        elif src is not None:
            request["ids"] = [p["id"] for p in origin["parts"]]
        elif request["parts"]:
            try:
                request["parts"] = self.locate(origin, state)
            except RangeConflict:
                # Questions may quote old text, but offsets must never point at unrelated text.
                request["parts"] = []
                request["historicalQuote"] = True
        request["origin"] = origin
        request["job"] = clean_text(raw.get("job"), 80)
        request["sent"] = (
            _JournalClock.now().astimezone().isoformat(timespec="milliseconds")
        )
        self.order += 1
        request["order"] = self.order
        return kind, request

    def finish(self, job, answer, updates, initial):
        request = job["request"]
        kind = job["kind"]
        current = self.journal.state()
        version = current["version"]
        changes = {}
        if kind == "revision" and updates:
            selected = self.locate(request["origin"], current)
            raw = make_patches(initial["blocks"], updates, request["parts"])
            protected = list(self.active_parts(current, request["job"]))
            # Reject the full proposal if only a different occurrence changed.
            if not overlaps(raw, request["parts"]) and not any(
                p["start"] == p["end"]
                and p["id"] == part["id"]
                and p["start"] in (part["start"], part["end"])
                for p in raw
                for part in request["parts"]
            ):
                raise ReaderError(
                    "修改没有触及选中的位置。为避免改错同段的其他文字，未写入。"
                )
            # A conflicting optional edit also rejects the entire proposal.
            patches = rebase_patches(raw, current["history"], initial["version"])
            self.reserve_extras(patches, protected)
            changes = apply_patches(current["blocks"], patches)
            validate_changes(self.info, changes)
            request = {**request, "patches": patches, "parts": selected}
        self.saved(
            self.journal.record(version, kind, request, answer, changes), version
        )

    @staticmethod
    def reserve_extras(patches, locks):
        if overlaps(patches, locks):
            raise RangeConflict()
        for p in patches:
            if p["start"] == p["end"] and any(
                r["id"] == p["id"] and r["start"] < p["start"] < r["end"] for r in locks
            ):
                raise RangeConflict()

    def worker(self, jid, initial, settings, stamp, template):
        with self.lock:
            job = self.jobs[jid]
            job["status"] = "running"
            self.serial += 1
        error = ""
        try:
            answer, edits, signals = respond(
                initial, job["request"], job["kind"], self.info, settings, template
            )
            with self.lock:
                self.finish(job, answer, edits, initial)
                if settings["enabled"]:
                    # Preferences are supplementary. A failure must not undo a committed revision.
                    try:
                        self.prefs.learn(
                            job["request"],
                            signals,
                            stamp,
                            submitted_rev=settings["rev"],
                        )
                        self.pref_error = ""
                    except Exception as exc:
                        print("偏好未更新", type(exc).__name__, flush=True)
                        self.pref_error = (
                            "本次对话已保存，自动学习未完成。请检查偏好设置。"
                        )
                del self.jobs[jid]
                return
        except (Conflict, RangeConflict):
            error = "上下文已发生冲突，未写入。请核对最新原文后重试。"
        except ReaderError as exc:
            error = str(exc)
        except Exception as exc:
            print("未完成请求", type(exc).__name__, flush=True)
            error = f"无法保存本次回复，请检查 {job['request']['modelLabel']} 后重试。"
        with self.lock:
            job.update(status="error", error=error)
            self.serial += 1

    def action(self, raw):
        # Existing single-document clients have a per-reader token but no ID.
        if raw.get("documentId", self.doc_id) != self.doc_id:
            raise ReaderError("请求来自另一份文档，未写入。请切回原文档。")
        with self.lock:
            state = self.journal.state()
            ver = state["version"]
            action = raw.get("action")
            if action == "setModel":
                model = model_catalog.require(raw.get("model"))
                if raw.get("previousModel", self.model) != self.model:
                    raise ReaderError("模型已在其他窗口切换，请核对后重新选择。")
                # Explicitly selecting today's default must survive a key change.
                if model != self.model or not self.model_file.exists():
                    try:
                        atomic_write(self.model_file, model.encode("ascii"))
                    except OSError as exc:
                        raise ReaderError(
                            "无法保存讲稿的模型设置，请检查文件权限。"
                        ) from exc
                    self.model = model
                    self.serial += 1
            elif action == "editMessage":
                index = raw.get("index")
                if (
                    type(index) is not int
                    or not 0 <= index < len(state["chat"])
                    or state["chat"][index]["request"].get("direct")
                ):
                    raise ReaderError("找不到这条对话消息。")
                self.message_edits.save(self.doc_id, str(index), raw)
                self.serial += 1
            elif action in ("send", "replace"):
                if action == "send":
                    # Legacy clients without a picker only ever targeted Codex.
                    model = model_catalog.require(raw.get("model", model_catalog.CODEX))
                    if model != self.model:
                        raise ReaderError(
                            "模型已在其他窗口切换，请核对当前模型后重新提交。"
                        )
                jid = clean_text(raw.get("job"), 80)
                if jid in self.jobs or any(
                    c["request"].get("job") == jid for c in state["chat"]
                ):
                    return self.view()
                kind, req = self.prepare(raw, state)
                if action == "replace":
                    # Keep the quoted answer intact. Store the applied draft in the new event.
                    text = (
                        raw["replacementText"]
                        if req.get("wholeAnswer")
                        else req["answerQuote"]
                    )
                    if text == req["origin"]["quote"]:
                        raise ReaderError("替换内容与原文相同。")
                    patches = replacement_patches(
                        state["blocks"], req["parts"], text, self.info
                    )
                    self.reserve_extras(patches, list(self.active_parts(state)))
                    edits = apply_patches(state["blocks"], patches)
                    if all(state["blocks"][i] == v for i, v in edits.items()):
                        raise ReaderError("选中的回答与原文相同。")
                    validate_changes(self.info, edits)
                    req["patches"] = patches
                    result = self.journal.record(ver, kind, req, text, edits)
                    self.saved(result, ver)
                else:
                    req.update(model=model, modelLabel=model_catalog.LABELS[model])
                    settings = self.settings() or {"enabled": False, "items": []}
                    template, req["templates"] = self.templates.capture(
                        kind, bool(req.get("answerRef")), settings["enabled"]
                    )
                    self.jobs[jid] = dict(kind=kind, request=req, status="queued")
                    self.serial += 1
                    self.pool.submit(
                        self.worker, jid, state, settings, _now(), template
                    )
            elif action == "template":
                return self.templates.edit(raw)
            elif action in ("undo", "redo", "restore"):

                def guard(old, changes):
                    patches = make_patches(old, changes, [])
                    self.reserve_extras(patches, list(self.active_parts(state)))
                    return patches

                result = self.journal.move(
                    raw.get("base"), action, raw.get("target"), guard=guard
                )
                self.saved(result, ver)
            elif action == "preferences":
                try:
                    self.prefs.manual(raw)
                except OSError:
                    raise ReaderError("无法写入本机偏好文件，请检查文件权限。")
                self.pref_error = ""
                self.serial += 1
            elif action == "dismiss":
                key = raw.get("job")
                if key in self.jobs and self.jobs[key]["status"] == "error":
                    del self.jobs[key]
                    self.serial += 1
            else:
                raise ValueError("action")
            return self.view()


def workspace_build():
    """Match the installed server and its UI, independently of the open files."""
    digest = hashlib.sha256()
    for pattern in (
        "*.py",
        "frontend/*.html",
        "frontend/*.css",
        "frontend/*.js",
        "frontend/*.json",
        "frontend/*.png",
        "frontend/pdfjs.zip",
    ):
        for path in sorted(ROOT.glob(pattern)):
            digest.update(path.name.encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


class ReaderServer(ThreadingHTTPServer):
    # Windows SO_REUSEADDR allows a second listener on an active port.
    # A second launch must instead check /identity on the running instance.
    allow_reuse_address = sys.platform != "win32"
    build = None


class Handler(BaseHTTPRequestHandler):
    server_version = f"dolphin/{APP_VERSION}"

    def log_message(self, *args):
        pass

    def check(self):
        host = "127.0.0.1:" + str(self.server.server_port)
        return (
            self.headers.get("Host") == host
            and self.headers.get("Origin", "http://" + host) == "http://" + host
        )

    def _headers(self, status, mime, length, extra=()):
        self.send_response(status)
        viewer = hasattr(self.server.reader, "pdf_resource") and (
            self.path == "/" or self.path.startswith("/pdfjs/")
        )
        scripts = (
            "'unsafe-inline' 'self' 'wasm-unsafe-eval'" if viewer else "'unsafe-inline'"
        )
        extras = "worker-src 'self'; font-src 'self' data: blob:;" if viewer else ""
        player = self.path == "/" and hasattr(self.server.reader, "media_resource")
        media = "'self' data: blob:" if player else "data: blob:"
        for name, value in [
            ("Content-Type", mime),
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            ("X-Frame-Options", "DENY"),
            ("Referrer-Policy", "no-referrer"),
            ("Cross-Origin-Resource-Policy", "same-origin"),
            (
                "Content-Security-Policy",
                f"default-src 'none'; script-src {scripts}; {extras} style-src 'unsafe-inline'; img-src data: blob:; media-src {media}; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            ),
            ("Content-Length", str(length)),
            *extra,
        ]:
            self.send_header(name, value)
        self.end_headers()

    def reply(self, status, body, mime="application/json; charset=utf-8"):
        if not isinstance(body, bytes):
            body = packed(body).encode()
        self._headers(status, mime, len(body))
        if self.command == "HEAD":
            return
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def authorized(self):
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except Exception:
            return False
        val = jar.get("ww_reader_" + str(self.server.server_port))
        if not val or not secrets.compare_digest(val.value.encode(), self.server.auth):
            return False
        self.server.seen = time.monotonic()
        return True

    def enter(self):
        # One-time link from the local launcher. Redirect so the address bar
        # and ordinary exports never hold the browser's session credential.
        keyfile = self.server.keyfile
        with self.server.entry_lock:
            try:
                if time.time() - keyfile.stat().st_mtime > 180:
                    return False
                key = keyfile.read_bytes()
                if len(key) < 32 or not secrets.compare_digest(
                    b"/start/" + key, self.path.encode()
                ):
                    return False
                keyfile.unlink()
            except OSError:
                return False
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Set-Cookie",
            "ww_reader_%s=%s; Path=/; HttpOnly; SameSite=Lax"
            % (self.server.server_port, self.server.auth.decode()),
        )
        self.end_headers()
        return True

    def has_token(self):
        return secrets.compare_digest(
            self.headers.get("X-Reader", "").encode(), self.server.reader.token.encode()
        )

    def _media(self):
        r = self.server.reader
        path, _, query = self.path.partition("?")
        if not self.authorized() or not (
            self.has_token()
            or secrets.compare_digest(
                query.encode(), b"ticket=" + media_ticket(path, r.token).encode()
            )
        ):
            return self.reply(403, {})
        try:
            stream, mime = r.media_resource(path)
        except ReaderError as exc:
            return self.reply(409, {"error": str(exc)})
        # Do not keep a workspace lock while the browser plays or seeks.
        with stream:
            try:
                size = os.fstat(stream.fileno()).st_size
                status, start, stop = 200, 0, size
                extra = [("Accept-Ranges", "bytes")]
                if (
                    self.command == "GET"
                    and "Range" in self.headers
                    and "If-Range" not in self.headers
                ):
                    try:
                        start, stop = byte_range(self.headers["Range"], size)
                    except ValueError:
                        extra.append(("Content-Range", f"bytes */{size}"))
                        return self._headers(416, mime, 0, extra)
                    status = 206
                    extra.append(("Content-Range", f"bytes {start}-{stop - 1}/{size}"))
                remaining = stop - start
                self._headers(status, mime, remaining, extra)
                if self.command == "HEAD":
                    return
                stream.seek(start)
                while remaining:
                    chunk = stream.read(min(128 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except OSError:
                # Seeking often cancels an earlier request mid-stream.
                self.close_connection = True

    def do_HEAD(self):
        if not self.check():
            return self.reply(403, {})
        if hasattr(self.server.reader, "media_resource") and self.path.startswith(
            "/media/"
        ):
            return self._media()
        return self.reply(404, {})

    def do_GET(self):
        if not self.check():
            return self.reply(403, {})
        r = self.server.reader
        if self.path == "/identity":
            return self.reply(
                200,
                {
                    "id": self.server.identity,
                    "build": self.server.build,
                    "version": APP_VERSION,
                },
            )
        if self.path.startswith("/start/") and self.enter():
            return
        if hasattr(r, "media_resource") and self.path.startswith("/media/"):
            return self._media()
        if hasattr(r, "pdf_resource") and self.path.startswith("/pdfjs/"):
            if not self.authorized():
                return self.reply(403, {})
            name = self.path.removeprefix("/pdfjs/")
            # Look up a member by its exact archive name. Never extract to disk.
            try:
                with zipfile.ZipFile(ROOT / "frontend/pdfjs.zip") as assets:
                    data = assets.read(name)
            except (OSError, KeyError, zipfile.BadZipFile):
                return self.reply(404, {})
            mime = {
                ".mjs": "text/javascript",
                ".js": "text/javascript",
                ".wasm": "application/wasm",
            }
            return self.reply(
                200, data, mime.get(Path(name).suffix, "application/octet-stream")
            )
        if hasattr(r, "pdf_resource") and self.path.startswith("/pdf/"):
            if not self.authorized() or not self.has_token():
                return self.reply(403, {})
            try:
                resource = r.pdf_resource(self.path)
                if isinstance(resource, bytes):
                    return self.reply(200, resource, "application/pdf")
                return self.reply(200, resource)
            except ReaderError as exc:
                return self.reply(409, {"error": str(exc)})
        if hasattr(r, "agent_log") and self.path.startswith("/agent-log?"):
            if not self.authorized() or not self.has_token():
                return self.reply(403, {})
            try:
                return self.reply(200, r.agent_log(self.path.partition("?")[2]))
            except (ValueError, ReaderError):
                return self.reply(400, {"error": "请核对日志范围和打开的文件。"})
        if self.path.startswith("/updates?since="):
            # A new document on this port replaces the cookie in every tab.
            # Require the original page token before returning any document data.
            if not self.authorized() or not self.has_token():
                return self.reply(403, {})
            return self.reply(200, r.view(self.path.partition("=")[2]))
        if self.path == "/prompts" and self.authorized():
            try:
                return self.reply(200, r.prompt_editor(), "text/html; charset=utf-8")
            except ReaderError as e:
                return self.reply(422, {"error": str(e)})
        if self.path != "/" and not self.path.startswith("/start/"):
            return self.reply(404, {})
        if not self.authorized():
            if hasattr(r, "pdf_resource"):
                title = "文件工作台正在运行"
                hint = (
                    "此窗口尚未连接。请重新运行 open-workspace.command（macOS）或 "
                    "open-workspace.cmd（Windows），使用自动打开的窗口。"
                    "直接输入本机地址无法建立新会话。"
                )
            else:
                title = "重新打开讲稿对话"
                hint = (
                    "请用原来的启动器或命令重新打开这份讲稿，使用新打开的浏览器窗口。"
                )
            page = (
                '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
                f'<title>{title}</title><main style="font:18px/1.8 system-ui;'
                'margin:15vh auto;max-width:36em;padding:1em;color:#183a54">'
                f"<h2>{title}</h2>{hint}</main></html>"
            )
            return self.reply(403, page.encode(), "text/html; charset=utf-8")
        self.reply(
            200, r.document({**r.view(), "token": r.token}), "text/html; charset=utf-8"
        )

    def do_POST(self):
        r = self.server.reader
        if (
            not self.check()
            or not self.authorized()
            or self.path != "/action"
            or self.headers.get("Origin") != "http://" + self.headers.get("Host", "")
            or not self.has_token()
            or self.headers.get_content_type() != "application/json"
        ):
            return self.reply(403, {"error": "连接已更新，请刷新页面。"})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n < getattr(r, "request_limit", 160000):
                raise ValueError("size")
            self.connection.settimeout(15)
            req = json.loads(self.rfile.read(n))
            if not isinstance(req, dict):
                raise ValueError("object")
            self.reply(200, r.action(req))
        except (Conflict, RangeConflict):
            self.reply(
                409, {"error": "目标原文已修改，未写入。请重新选择要修改的文字。"}
            )
        except ReaderError as exc:
            self.reply(422, {"error": str(exc)})
        except (ValueError, TypeError, KeyError):
            self.reply(400, {"error": "无法核对选区或返回内容，请重新选择文字并重试。"})
        except Exception as ex:
            print("处理请求时发生错误", type(ex).__name__, flush=True)
            self.reply(500, {"error": "本地服务出现错误。请刷新页面核对最新版本。"})


def parse_args(argv=None):
    opt = argparse.ArgumentParser()
    opt.add_argument("--version", action="version", version=f"dolphin {APP_VERSION}")
    opt.add_argument(
        "files",
        nargs="*",
        type=Path,
        help="讲稿 JSON 或工作台 HTML，或多份 Markdown / HTML / TXT / PDF / 音视频文件",
    )
    modes = opt.add_mutually_exclusive_group()
    modes.add_argument(
        "--workspace",
        action="store_true",
        help="打开多文件工作台，接受编辑后自动写入文件",
    )
    modes.add_argument("--demo", action="store_true", help="打开五页示例，单独保存数据")
    modes.add_argument(
        "--quicksort",
        action="store_true",
        help="打开快速排序演示工作台，默认端口 45688",
    )
    opt.add_argument("--no-open", action="store_true")
    opt.add_argument("--port", type=int)
    opt.add_argument("--data-dir", type=Path)
    args = opt.parse_intermixed_args(argv)
    if args.quicksort:
        from algorithm_canvas import QUICKSORT

        args.workspace = True
        args.files.insert(0, QUICKSORT)
        if args.port is None:
            args.port = 45688
    if args.files and args.demo:
        opt.error("--demo 不能与文件路径一起使用")
    args.source = args.files[0] if args.files else None
    if not args.demo and args.source:
        suffix = args.source.suffix.lower()
        if (
            len(args.files) > 1
            or suffix in MEDIA_TYPES
            or suffix
            in (
                ".md",
                ".markdown",
                ".txt",
                ".pdf",
                ".htm",
            )
        ):
            args.workspace = True
        elif suffix == ".html" and not args.workspace:
            try:
                load_document(args.source.expanduser())
            except ReaderError:
                args.workspace = True
    if args.source is None and not args.workspace:
        args.source = (
            ROOT
            / "examples"
            / ("model-disagreement.json" if args.demo else "demo.json")
        )
    if args.port is None:
        args.port = 45685 if args.demo else 45687 if args.workspace else PORT
    if not 1 <= args.port <= 65535:
        opt.error("端口应为 1–65535")
    if args.data_dir is None:
        args.data_dir = default_data_dir()
        if args.demo:
            args.data_dir /= "Demo"
        elif args.quicksort:
            args.data_dir /= "Algorithms"
    return args


def main():
    args = parse_args()
    if sys.platform != "win32":
        os.umask(0o077)
    args.data_dir = args.data_dir.expanduser().resolve()
    args.data_dir.mkdir(exist_ok=True, parents=True, mode=0o700)
    if args.workspace:
        from workspace import Workspace

        paths = [path.expanduser().absolute() for path in args.files]
        binding = ["workspace", *[str(path) for path in paths]]
    else:
        source = args.source.expanduser().resolve()
        try:
            binding = document_id(source, load_document(source))
        except ReaderError as exc:
            raise SystemExit(str(exc))
    identity = hashlib.sha256(
        packed([str(args.data_dir), binding]).encode()
    ).hexdigest()
    build = workspace_build() if args.workspace else None
    url = "http://127.0.0.1:%d/" % args.port
    keyfile = args.data_dir / ("start-%s.key" % args.port)

    def launch():
        entry = secrets.token_urlsafe(32)
        atomic_write(keyfile, entry.encode())
        print("本机服务端口", args.port, flush=True)
        link = url + "start/" + entry
        if args.no_open or not open_browser(link):
            print("一次性入口（3 分钟有效，请勿转发）", link, flush=True)

    try:
        httpd = ReaderServer(("127.0.0.1", args.port), Handler)
    except OSError:
        try:
            local = http.client.HTTPConnection("127.0.0.1", args.port, timeout=2)
            local.request("GET", "/identity")
            info = json.loads(local.getresponse().read(256))
            if info.get("id") == identity:
                if args.workspace and info.get("build") != build:
                    raise SystemExit(
                        f"文件工作台已更新，端口 {args.port} 仍在运行旧版本。"
                        "请先保存草稿并处理待确认的修改，在原终端按 Ctrl+C 停止旧服务，然后重新启动。"
                    )
                launch()
                return
        except Exception:
            pass
        raise SystemExit("本地端口已占用，请关闭占用程序后再试。")
    try:
        httpd.keyfile = keyfile
        httpd.auth = secrets.token_urlsafe(32).encode()
        httpd.entry_lock = threading.Lock()
        httpd.identity = identity
        httpd.build = build
        if args.workspace:
            httpd.reader = Workspace(paths, args.data_dir)
            print(f"dolphin {APP_VERSION} · 文件工作台")
            print("接受修订后自动写回。PDF 另存为重排副本。")
            print("本机版本与恢复副本目录", args.data_dir / "files")
        else:
            httpd.reader = Reader(source, args.data_dir)
            print(f"dolphin {APP_VERSION} ·", source.name)
            print("本机讲稿副本与历史目录", httpd.reader.output.parent)
        print("保留此窗口以使用对话，按 Control + C 停止。")
        httpd.seen = time.monotonic()
        launch()
        httpd.timeout = 3
        while time.monotonic() - httpd.seen < 8 * 3600:
            httpd.handle_request()
    except KeyboardInterrupt:
        pass
    except ReaderError as exc:
        raise SystemExit(str(exc))
    finally:
        httpd.server_close()
        if hasattr(httpd, "reader"):
            httpd.reader.close()
        keyfile.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
