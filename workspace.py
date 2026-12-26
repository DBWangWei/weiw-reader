"""One shared conversation, explicit read references and exactly one writable file per task."""

import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import agent_runtime
import codex_client
import deepseek_client
import file_links
import model_catalog
import sandbox_runner
from agent_journal import SWITCHES, AgentJournal
from algorithm_canvas import AlgorithmDocument, standalone_html
from annotations import MAX_ITEMS, AnnotationStore, check_mark
from canvas_edits import annotation_movement, plan_edit
from document import asset, clean_text, packed, themed_page
from errors import ReaderError
from file_exchange import READ_TOOLS, WRITE_TOOL, FileExchange
from file_store import StoredFile
from learning_store import LearningStore, validate_connection
from media_canvas import MediaGrant, MediaNotes, capture_media
from media_source import MEDIA_TYPES, MediaFile, media_url
from message_edits import MessageEdits
from pdf_reflow import page_geometry
from preferences import Preferences, _now
from program_canvas import NoAnnotations, ProgramDocument, ProgramGrant, open_program
from shared_files import SharedFolder, default_folder
from teaching import PRESENTATIONS, lesson_context, recall_for_turn
from templates import Templates
from tutor_memory import TutorMemory
from workspace_model import (
    CONTENT,
    MARKS,
    MAX_CONTEXT,
    act_grant,
    capture,
    current_span,
    plan,
    prepare,
)


def choose_files():
    """Only the native picker can grant additional paths. Never accept paths from HTTP."""
    if sys.platform == "darwin":
        command = [
            "/usr/bin/osascript",
            "-e",
            """
        set filesChosen to choose file with prompt "打开文档或音视频" with multiple selections allowed
        set paths to {}
        repeat with f in filesChosen
            set p to POSIX path of f
            if p contains linefeed or p contains return then error "invalid path"
            set end of paths to p
        end repeat
        set AppleScript's text item delimiters to linefeed
        return paths as text
        """,
        ]
    else:
        # Tk must own its main thread, independently of the HTTP worker.
        command = [
            sys.executable,
            "-I",
            "-X",
            "utf8",
            "-c",
            """
import json
import sys
from tkinter import Tk, filedialog
root = Tk()
root.withdraw()
root.attributes('-topmost', True)
documents = "*.md *.markdown *.txt *.srt *.html *.htm *.pdf"
media = " ".join("*"+x for x in sys.argv[1:])
filters = [("Documents and media", documents+" "+media), ("Media", media), ("All files","*")]
print(json.dumps(filedialog.askopenfilenames(parent=root, title="打开文档或音视频",filetypes=filters)))
""",
            *MEDIA_TYPES,
        ]
    try:
        result = subprocess.run(command, capture_output=True, timeout=300)
        if result.returncode:
            if b"(-128)" in result.stderr:
                return []
            raise OSError()
        names = (
            result.stdout.decode().splitlines()
            if sys.platform == "darwin"
            else json.loads(result.stdout)
        )
        return [Path(name) for name in names]
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise ReaderError(
            "无法打开系统文件选择器。请在启动命令后指定文件路径。"
        ) from exc


def choose_shared_folder():
    """The native directory picker is the only source of custom folder grants."""
    mac = sys.platform == "darwin"
    if mac:
        command = [
            "/usr/bin/osascript",
            "-e",
            'POSIX path of (choose folder with prompt "选择允许智能助手读写的共享文件夹")',
        ]
    else:
        command = [
            sys.executable,
            "-I",
            "-X",
            "utf8",
            "-c",
            """
import json
from tkinter import Tk, filedialog
root = Tk()
root.withdraw()
root.attributes('-topmost', True)
print(json.dumps(filedialog.askdirectory(parent=root, title="选择助手共享文件夹", mustexist=True)))
""",
        ]
    try:
        result = subprocess.run(command, capture_output=True, timeout=300)
        if result.returncode:
            if mac and b"(-128)" in result.stderr:
                return None
            raise OSError()
        name = (
            result.stdout.decode().removesuffix("\n")
            if mac
            else json.loads(result.stdout)
        )
        if not name:
            return None
        if "\n" in name or "\r" in name or not Path(name).is_absolute():
            raise ValueError()
        return Path(name)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise ReaderError("无法选择共享目录，请检查系统文件选择器。") from exc


def reveal_folder(path):
    """A user click may reveal the authorized folder, never open an individual file."""
    try:
        if sys.platform == "win32":
            os.startfile(str(path), "explore")
        else:
            program = "/usr/bin/open" if sys.platform == "darwin" else "xdg-open"
            subprocess.run(
                [program, str(path)], timeout=10, check=True, capture_output=True
            )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ReaderError("无法打开系统文件管理器，请复制共享路径。") from exc


class Workspace:
    request_limit = 12_000_001  # UTF-8 manual source edits, up to 2M code points.

    def __init__(self, paths, data_dir):
        # Keep the browser bundle matched to the Python process even if the
        # checkout changes while this server has documents open.
        self._page = self._page_template()
        self._prompts = themed_page("prompts.html")
        self.directory = data_dir
        self.templates = Templates(data_dir / "prompts", workspace=True)
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.RLock()
        self.picker = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="workspace")
        self.docs = {}
        self.opened = {}
        self.annotations = {}
        self.chat = {}
        self.jobs = {}
        self.serial = 0
        self.log = data_dir / "workspace.sqlite3"
        with closing(sqlite3.connect(self.log)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY, document TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)
            row = db.execute(
                "SELECT value FROM settings WHERE name='approval'"
            ).fetchone()
            self.policy = (
                row[0]
                if row and row[0] in ("always", "outside", "never")
                else "outside"
            )
        self.learning = LearningStore(self.log)
        self.tutor_memory = TutorMemory(self.log)
        self.message_edits = MessageEdits(self.log)
        self.journal = AgentJournal(self.log)
        self.agents = {}
        self.network_usage = {}
        self.picked_folders = {}
        self.default_shared = str(default_folder())
        self.session_queues = {}
        self.retries = {}
        self.backend = sandbox_runner.backend()
        self.codex_model = codex_client.configured_model()
        try:
            for path in paths:
                self.open_file(path)
        except Exception:
            self.close()
            raise

    def close(self):
        self.pool.shutdown(wait=True)
        for doc in self.docs.values():
            doc.close()

    def open_file(self, path):
        path = path.expanduser().absolute()
        source = path.resolve()
        for existing in self.docs.values():
            if source == existing.path:
                return existing.doc_id
        if any(source == d.output for d in self.docs.values()):
            raise ReaderError(
                "这个文件已是当前 PDF 的输出副本，请从原始 PDF 继续编辑。"
            )
        is_media = source.suffix.lower() in MEDIA_TYPES
        lab = open_program(source, (AlgorithmDocument,))
        if lab and lab.doc_id in self.docs:
            return lab.doc_id
        doc = lab or (MediaFile if is_media else StoredFile)(path, self.directory)
        if any(doc.output in (d.path, d.output) for d in self.docs.values()):
            doc.close()
            raise ReaderError("输出文件已在工作台中打开，无法同时编辑。")
        try:
            config = self.journal.open(doc.doc_id, defaults=self._agent_defaults)
            self._migrate_shared(doc, config)
            self.agents[doc.doc_id] = config
            usage = self.journal.network_usage(doc.doc_id)
            self.network_usage[doc.doc_id] = set().union(*usage.values())
            self.annotations[doc.doc_id] = (
                NoAnnotations(doc.path)
                if lab
                else (MediaNotes if is_media else AnnotationStore)(doc)
            )
        except Exception:
            doc.close()
            raise
        self.docs[doc.doc_id] = doc
        self.opened[doc.doc_id] = self.serial + 1
        with closing(sqlite3.connect(self.log)) as db:
            for k, body in db.execute(
                "SELECT id,payload FROM messages WHERE document=?", (doc.doc_id,)
            ):
                self.chat[k] = json.loads(body)
                if k in usage:
                    self.chat[k]["networkUsed"] = sorted(usage[k])
        self.serial += 1
        return doc.doc_id

    def _agent_defaults(self):
        """One permission profile across providers, only for an unconfigured file."""
        sandbox = bool(self.backend)
        config = dict(
            model=model_catalog.default_model(),
            session=True,
            since=_now(),
            python=sandbox,
            bash=sandbox,
            pythonNetwork=sandbox,
            autoMarks=True,
        )
        try:
            folder = SharedFolder(Path(self.default_shared), self._protected)
        except ReaderError:
            # A missing or unsafe default must never grant access to its parent.
            return config
        config.update(
            shared=True, sharedPath=str(folder.path), sharedIdentity=folder.identity
        )
        return config

    def _migrate_shared(self, doc, config):
        """Rename only a previously authorized default. A collision never merges folders."""
        old = default_folder(legacy=True)
        new = default_folder()
        if config["sharedPath"] != str(old) or not config["sharedIdentity"]:
            return
        if old in doc.path.parents or any(
            old in d.path.parents for d in self.docs.values()
        ):
            return
        try:
            if old.exists():
                if new.exists() or new.is_symlink():
                    return
                prior = SharedFolder(old)
                if prior.identity != config["sharedIdentity"]:
                    return
                old.rename(new)
            elif not new.exists():
                return
            # Also handles a restart between rename and commit or another
            # document that used the same folder.
            if SharedFolder(new).identity != config["sharedIdentity"]:
                return
        except (ReaderError, OSError):
            return
        config.update(sharedPath=str(new), revision=config["revision"] + 1)
        with closing(sqlite3.connect(self.log)) as db, db:
            db.execute(
                "UPDATE agent_config SET config=? WHERE document=?",
                (packed(config), doc.doc_id),
            )
            rows = db.execute(
                "SELECT id,payload FROM messages WHERE document=? AND payload LIKE '%sharedWrites%'",
                (doc.doc_id,),
            ).fetchall()
            for job, body in rows:
                entry = json.loads(body)
                saved = [
                    json.loads(d)
                    for (d,) in db.execute(
                        "SELECT data FROM agent_events WHERE document=? AND job=? AND kind='shared.result' ORDER BY seq",
                        (doc.doc_id, job),
                    )
                ]
                for receipt in entry.get("sharedWrites", []):
                    if receipt.get("folder") != str(old):
                        continue
                    receipt.update(
                        folder=str(new), folderIdentity=config["sharedIdentity"]
                    )
                    for i, info in enumerate(saved):
                        if (
                            info.get("folder") == str(old)
                            and info.get("path") == receipt["path"]
                            and info.get("action") == WRITE_TOOL
                            and info.get("status") == "ok"
                        ):
                            receipt["sha256"] = info.get("sha256")
                            saved.pop(i)
                            break
                db.execute(
                    "UPDATE messages SET payload=? WHERE id=?", (packed(entry), job)
                )
        self.journal.append(
            doc.doc_id,
            "",
            "info",
            dict(action="migrateShared", previous=str(old), folder=str(new)),
        )

    def close_file(self, doc):
        """Drop the open lease and in-memory cards, retaining all persisted history."""
        for job in self.jobs.values():
            if job["documentId"] != doc.doc_id or job["status"] == "error":
                continue
            if job["status"] == "preview":
                raise ReaderError("请先确认或放弃待处理的修订，再关闭文件。")
            raise ReaderError("该文件有任务正在处理，请等待完成后再关闭。")
        for items in (self.jobs, self.chat):
            for key, item in list(items.items()):
                if item["documentId"] == doc.doc_id:
                    del items[key]
        doc.close()
        del self.docs[doc.doc_id]
        del self.opened[doc.doc_id]
        del self.annotations[doc.doc_id]
        del self.agents[doc.doc_id]
        del self.network_usage[doc.doc_id]
        self.picked_folders.pop(doc.doc_id, None)
        self.retries.pop(doc.doc_id, None)

    def agent_status(self, key):
        cfg = self.agents[key]
        busy = any(
            j["documentId"] == key and j["status"] in ("queued", "running")
            for j in self.jobs.values()
        )
        return dict(
            {k: cfg[k] for k in SWITCHES},
            revision=cfg["revision"],
            model=cfg["model"],
            modelLabel=model_catalog.LABELS[cfg["model"]],
            models=model_catalog.choices(),
            codexModel=self.codex_model,
            connected=bool(cfg["id"]),
            continueId=None
            if busy
            else self.retries.get(key, {}).get(self.docs[key].version),
            busy=busy,
            backend=self.backend,
            sharedPath=cfg["sharedPath"] or self.default_shared,
            defaultSharedPath=self.default_shared,
            networkUsed=sorted(self.network_usage[key]),
        )

    def _protected(self):
        # Resolve the current list at each operation, including tabs opened
        # while the model was thinking. Hold self.lock through host file I/O.
        paths = [self.directory, Path(__file__).resolve().parent]
        for doc in self.docs.values():
            paths.extend((doc.path, doc.output, self.annotations[doc.doc_id].path))
        return paths

    def _pick_shared(self, raw):
        with self.lock:
            doc = self.check_opened(raw)
        if not self.picker.acquire(blocking=False):
            raise ReaderError("文件选择器已打开。")
        try:
            path = choose_shared_folder()
            with self.lock:
                self.check_opened(raw)
                folder = SharedFolder(path, self._protected) if path else None
                if folder:
                    self.picked_folders[doc.doc_id] = (
                        str(folder.path),
                        folder.identity,
                    )
                return dict(
                    self.view(), pickedSharedPath=str(folder.path) if folder else None
                )
        finally:
            self.picker.release()

    def _authorize_folder(self, key, raw):
        old = self.agents[key]
        name = raw.get("sharedPath", old["sharedPath"] or self.default_shared)
        if not raw.get("shared") and name == (old["sharedPath"] or self.default_shared):
            return None
        picked, identity = self.picked_folders.get(key, (None, None))
        if not isinstance(name, str) or not name:
            raise ReaderError("请通过系统选择器指定共享文件夹。")
        if name == picked:
            expected = identity
        elif name == self.default_shared:
            expected = None
        elif name == old["sharedPath"] and old["sharedIdentity"]:
            expected = old["sharedIdentity"]
        else:
            raise ReaderError("请通过系统选择器指定共享文件夹。")
        folder = SharedFolder(Path(name), self._protected)
        if expected and folder.identity != expected:
            raise ReaderError("共享目录已改变，请重新选择。")
        return folder

    def _active_folder(self, cfg):
        if not cfg["shared"]:
            raise ReaderError("当前文件未启用共享文件夹。")
        folder = SharedFolder(Path(cfg["sharedPath"]), self._protected)
        if folder.identity != cfg["sharedIdentity"]:
            raise ReaderError("共享目录已变更。请打开助手设置，重新确认目录。")
        return folder

    def _reveal_shared(self, raw):
        with self.lock:
            key = self.check_opened(raw).doc_id
            folder = self._active_folder(self.agents[key])
            if raw.get("sharedPath") != str(folder.path):
                raise ReaderError("共享目录已切换，请核对设置。")
            fields = dict(action="reveal", folder=str(folder.path), origin="user")
            self.journal.append(key, "", "shared.request", fields)
        try:
            reveal_folder(folder.path)
        except ReaderError as exc:
            self.journal.append(
                key, "", "shared.result", dict(fields, status="error", message=str(exc))
            )
            raise
        self.journal.append(key, "", "shared.result", dict(fields, status="ok"))
        return self.view()

    def agent_log(self, query):
        with self.lock:
            return self.journal.read(query, self.docs)

    def event(self, job, kind, data):
        try:
            self.journal.append(job["documentId"], job["id"], kind, data)
        except sqlite3.Error:
            if kind in ("network.request", "network.sent"):
                raise ReaderError("无法记录程序联网操作，已取消请求。") from None
            if kind == "shared.request":
                raise ReaderError("无法记录共享文件操作，本次访问已取消。") from None
            with self.lock:
                job["warning"] = "未能完整保存日志，请检查磁盘空间和权限。"
        if kind in ("web.request", "web.result", "network.sent"):
            tool = "web" if kind.startswith("web.") else data["tool"]
            with self.lock:
                self.network_usage[job["documentId"]].add(tool)
                job["networkUsed"] = sorted({*job.get("networkUsed", []), tool})
                self.serial += 1
        phase = {
            "network.sent": "程序正在联网",
            "request": "等待模型",
            "cli.thread": "已连接会话",
            "cli.turn": "模型正在处理",
            "deepseek.start": "DeepSeek 正在处理",
            "tool": "正在沙箱执行",
            "shared.request": "正在访问共享目录",
            "web.request": "正在查阅网页",
            "output": "正在核对输出",
            "response": "正在核对回答",
        }.get(kind)
        if phase:
            with self.lock:
                job["phase"] = phase
                self.serial += 1

    def get(self, doc_id):
        if not isinstance(doc_id, str) or doc_id not in self.docs:
            raise ReaderError("请先打开目标文档。")
        return self.docs[doc_id]

    def check_opened(self, raw):
        doc = self.get(raw.get("documentId"))
        handle = raw.get("opened")
        if type(handle) is not int or handle != self.opened[doc.doc_id]:
            raise ReaderError("文件已重新打开，请核对标签页后重试。")
        return doc

    def label(self, doc):
        """Disambiguate identical basenames in local tabs and write confirmations."""
        others = [d.path for d in self.docs.values() if d is not doc]
        parts = doc.path.parts
        for n in range(1, len(parts) + 1):
            if all(parts[-n:] != p.parts[-n:] for p in others):
                return str(Path(*parts[-n:]))
        return str(doc.path)

    def media_resource(self, path):
        match = re.fullmatch(r"/media/([0-9a-f]{32})/([0-9]{1,16})/([0-9]{1,16})", path)
        if not match:
            raise ReaderError("无效的媒体地址。")
        doc_id, opened, version = match.groups()
        with self.lock:
            doc = self.check_opened(dict(documentId=doc_id, opened=int(opened)))
            self.check_base(doc, int(version))
            if not isinstance(doc, MediaFile):
                raise ReaderError("这个文件不是媒体。")
            return doc.open_stream(), doc.mime

    def pdf_resource(self, path):
        match = re.fullmatch(
            r"/pdf/([0-9a-f]{32})/([0-9]{1,16})/([0-9]{1,16})/"
            r"(current|original|geometry/([1-9][0-9]{0,7}))",
            path,
        )
        if not match:
            raise ReaderError("无效的 PDF 地址。")
        doc_id, opened, version, mode, page = match.groups()
        with self.lock:
            doc = self.get(doc_id)
            if self.opened[doc_id] != int(opened):
                raise ReaderError("文档已重新打开。")
            self.check_base(doc, int(version))
            if doc.format != "pdf":
                raise ReaderError("当前文件不是 PDF。")
            if page is None:
                return doc.pdf_bytes(mode == "original")
            number = int(page)
            if number > len(doc.pdf_spans):
                raise ReaderError("无法定位该 PDF 页面。")
            left, right = doc.pdf_spans[number - 1]
            data = doc.pdf_bytes(False)
            text = doc.text[left:right]
        # Release the workspace lock while measuring this immutable snapshot.
        return {"lines": page_geometry(data, number, text, left)}

    @staticmethod
    def _page_template():
        values = {
            "BOOT": "{{BOOT}}",
            "STYLES": "\n".join(
                asset(p)
                for p in (
                    "workspace.css",
                    "message_tools.css",
                    "learning_map.css",
                    "teach.css",
                    "file_links.css",
                    "text_canvas.css",
                    "pdf_canvas.css",
                    "media_canvas.css",
                    "canvas_marks.css",
                    "canvas_tools.css",
                )
            ),
            "TOOLS": asset("canvas_tools.html"),
            "DIALOGS": asset("canvas_dialogs.html") + asset("media_canvas.html"),
            "SCRIPTS": "\n;\n".join(
                asset(p)
                for p in (
                    "canvas_marks.js",
                    "text_canvas.js",
                    "pdf_canvas.js",
                    "media_canvas.js",
                    "program_canvas.js",
                    "canvas_actions.js",
                    "canvas_tools.js",
                    "agent_log.js",
                    "agent_panel.js",
                    "file_links.js",
                    "chat_export.js",
                    "message_tools.js",
                    "learning_map.js",
                    "lesson_voice.js",
                    "tutor.js",
                    "teach.js",
                    "workspace.js",
                )
            ),
        }
        return re.sub(
            r"\{\{([A-Z_]+)\}\}", lambda m: values[m[1]], themed_page("workspace.html")
        )

    def document(self, boot):
        return self._page.replace("{{BOOT}}", packed(boot)).encode()

    def prompt_editor(self):
        cfg = packed(dict(token=self.token, items=self.templates.entries()))
        return self._prompts.replace("{{CONFIG}}", cfg).encode()

    def view(self, known=None):
        with self.lock:
            if known == str(self.serial):
                return {"serial": self.serial}
            documents = [
                dict(
                    documentId=d.doc_id,
                    opened=self.opened[d.doc_id],
                    name=self.label(d),
                    format=d.format,
                    **(
                        dict(program=d.program)
                        if isinstance(d, ProgramDocument)
                        else {}
                    ),
                    mediaUrl=media_url(
                        d.doc_id, self.opened[d.doc_id], d.version, self.token
                    )
                    if isinstance(d, MediaFile)
                    else None,
                    version=d.version,
                    text=d.text,
                    output=d.output.name,
                    pdfSpans=d.pdf_spans,
                    pdfRevised=d.pdf_revised,
                    history=d.history(),
                    annotations=self.annotations[d.doc_id].view(),
                    learning=self.learning.view(d.doc_id),
                    agent=self.agent_status(d.doc_id),
                )
                for d in self.docs.values()
            ]
            histories = {d["documentId"]: d["history"] for d in documents}

            reviewing = {
                j.get("_origin") for j in self.jobs.values() if j.get("_origin")
            }

            def public(item):
                data = {k: v for k, v in item.items() if not k.startswith("_")}
                if (data.get("suggestion") or {}).get("op") == "changes":
                    data["suggestion"] = {
                        k: data["suggestion"][k] for k in ("version", "count", "op")
                    }
                if item.get("sharedWrites"):
                    data["sharedWrites"] = [
                        file_links.describe(write) for write in item["sharedWrites"]
                    ]
                if item["id"] in reviewing:
                    data["reviewing"] = True
                doc = self.docs[item["documentId"]]
                if isinstance(doc, MediaFile):
                    if item.get("mediaId") != doc.fingerprint:
                        data.update(
                            target=None,
                            suggestion=None,
                            warning="媒体已更换，原有时间定位与操作已失效。",
                        )
                else:
                    data["target"] = current_span(
                        item.get("_reserved", item.get("target")),
                        histories[item["documentId"]],
                    )
                return data

            chat = [
                public(j) for j in sorted(self.chat.values(), key=lambda j: j["time"])
            ]
            per_file = {}
            for item in chat:
                per_file.setdefault(item["documentId"], []).append(item)
            for doc_id, items in per_file.items():
                self.message_edits.apply(doc_id, items)
            return dict(
                serial=self.serial,
                policy=self.policy,
                documents=documents,
                tutorMemory=self.tutor_memory.view(),
                jobs=[public(j) for j in self.jobs.values()],
                chat=chat,
            )

    @staticmethod
    def check_base(doc, version):
        if type(version) is not int or version != doc.version:
            raise ReaderError("文档版本已变化，请核对最新正文后重试。")

    def check_locks(self, doc, span=None, skip=None):
        for j in self.jobs.values():
            if (
                j["id"] == skip
                or j["documentId"] != doc.doc_id
                or j["kind"] == "question"
                or (j["kind"] == "act" and j["writeAccess"] != "edit")
                or j["status"] == "error"
            ):
                continue
            other = current_span(j.get("_reserved", j["target"]), doc.history())
            if (
                not other
                or not span
                or span.get("whole")
                or other.get("whole")
                or (span["start"] < other["end"] and span["end"] > other["start"])
            ):
                raise ReaderError(
                    "目标与未完成的修订重叠。仍可提问，或先处理待确认的修改。"
                )

    def action(self, raw):
        action = raw.get("action")
        if action == "checkDeepSeek":
            with self.lock:
                key = self.check_opened(raw).doc_id
            # Do not hold the workspace lock during a network request.
            try:
                deepseek_client.check_connection()
            except ReaderError as exc:
                self.journal.append(
                    key, "", "deepseek.check", dict(ok=False, message=str(exc))
                )
                raise
            self.journal.append(key, "", "deepseek.check", dict(ok=True))
            return dict(ok=True)
        if action == "sharedFile":
            return file_links.handle(self, raw)
        if action == "revealShared":
            return self._reveal_shared(raw)
        if action == "pickShared":
            return self._pick_shared(raw)
        if action == "open":
            if not self.picker.acquire(blocking=False):
                raise ReaderError("文件选择器已打开。")
            try:
                paths = choose_files()
                with self.lock:
                    selected = [self.open_file(path) for path in paths]
                    result = self.view()
                    if selected:
                        result["selectedDocument"] = selected[0]
                    return result
            finally:
                self.picker.release()
        with self.lock:
            if action == "programFrame":
                doc = self.check_opened(raw)
                if not isinstance(doc, ProgramDocument):
                    raise ReaderError("请打开支持交互的 HTML 程序。")
                return dict(html=doc.frame())
            if action == "exportAlgorithm":
                doc = self.check_opened(raw)
                if not isinstance(doc, AlgorithmDocument):
                    raise ReaderError("请先打开一个算法演示。")
                return dict(html=standalone_html(raw.get("demo")))
            if action == "template":
                return self.templates.edit(raw)
            if (
                action in ("close", "annotate", "canvasEdit", "adopt", "agentSettings")
                or "opened" in raw
            ):
                doc = self.check_opened(raw)
            if action == "agentSettings":
                key = doc.doc_id
                if self.agent_status(key)["busy"]:
                    raise ReaderError("请等本文件的任务完成后再更改助手设置。")
                self.agents[key] = self.journal.configure(
                    key,
                    self.agents[key],
                    raw,
                    self.backend,
                    folder=self._authorize_folder(key, raw),
                )
                self.picked_folders.pop(key, None)
                self.retries.pop(key, None)
            elif action == "close":
                self.check_base(doc, raw.get("base"))
                self.close_file(doc)
            elif action == "adopt":
                self.check_base(doc, raw.get("base"))
                self.adopt(doc, raw)
            elif action in ("annotate", "canvasEdit"):
                if isinstance(doc, ProgramDocument):
                    raise ReaderError("交互程序不支持修改正文或批注。")
                self.check_base(doc, raw.get("base"))
                if raw.get("view") not in ("preview", "source") or (
                    doc.format == "pdf" and not doc.text.strip()
                ):
                    raise ReaderError("当前视图只读。")
                if isinstance(doc, MediaFile):
                    if (
                        action != "annotate"
                        or raw.get("view") != "preview"
                        or "marks" in raw
                        or raw.get("kind", "note") != "note"
                    ):
                        raise ReaderError("媒体只支持时间批注。")
                    self.annotations[doc.doc_id].edit(raw)
                    self.serial += 1
                    return self.view()
                if action == "annotate" and raw.get("op") == "add" and "marks" in raw:
                    records = raw["marks"]
                    if (
                        not isinstance(records, list)
                        or not 1 <= len(records) <= MAX_ITEMS
                    ):
                        raise ReaderError("请一次提交 1 到 2,000 条批注。")
                    marks = [check_mark(record, doc.text) for record in records]
                    added = self.annotations[doc.doc_id].add_marks(
                        raw.get("revision"), marks
                    )
                    self.serial += 1
                    return dict(self.view(), batch=dict(count=len(marks), added=added))
                if action == "annotate":
                    self.annotations[doc.doc_id].edit(raw)
                else:
                    self.canvas_edit(doc, raw)
            elif action == "policy":
                value = raw.get("policy")
                if value not in ("always", "outside", "never"):
                    raise ValueError("policy")
                with closing(sqlite3.connect(self.log)) as db, db:
                    db.execute(
                        "INSERT OR REPLACE INTO settings VALUES('approval',?)", (value,)
                    )
                self.policy = value
            elif action in ("edit", "restore"):
                doc = self.get(raw.get("documentId"))
                self.check_base(doc, raw.get("base"))
                if isinstance(doc, ProgramDocument):
                    raise ReaderError("交互程序不支持修改正文。")
                if isinstance(doc, MediaFile):
                    raise ReaderError("无法修改媒体原件。")
                self.check_locks(doc)
                if action == "restore":
                    version = raw["version"]
                    if type(version) is not int or not 0 <= version <= doc.version:
                        raise ValueError("version")
                    text = doc.at(version)
                else:
                    text = clean_text(raw.get("text"), 2_000_000, True)
                doc.commit(doc.version, text, action)
                self.annotations[doc.doc_id].changed()
            elif action in ("confirm", "discard", "dismiss"):
                job = self.jobs.get(raw.get("job"))
                expected = "error" if action == "dismiss" else "preview"
                if (
                    not job
                    or job["status"] != expected
                    or raw.get("documentId", job["documentId"]) != job["documentId"]
                ):
                    raise ReaderError("该任务已处理，请核对当前状态。")
                if action == "confirm":
                    doc = self.get(job["documentId"])
                    span = current_span(job["_reserved"], doc.history())
                    if (
                        not span
                        or doc.text[span["start"] : span["end"]]
                        != job["preview"]["before"]
                    ):
                        raise ReaderError("预览中的原文已变化，请放弃后重新提交。")
                    self.write(job, doc, span, job["preview"]["after"])
                else:
                    self.event(job, "discarded", dict(action=action))
                    del self.jobs[job["id"]]
            elif action in ("rememberEdge", "forgetMemory", "clearMemories"):
                doc = self.check_opened(raw)
                self.tutor_memory.change(doc.doc_id, raw)
                self.journal.append(
                    doc.doc_id,
                    "",
                    "info",
                    dict(
                        action=action,
                        revision=raw.get("revision"),
                        id=raw.get("id") or raw.get("edgeId"),
                    ),
                )
            elif action in ("saveConnection", "deleteConnection", "reviewConnection"):
                doc = self.check_opened(raw)
                self.learning.change(doc.doc_id, raw)
            elif action == "editMessage":
                doc = self.check_opened(raw)
                key = raw.get("messageId")
                item = self.chat.get(key) if isinstance(key, str) else None
                if (
                    not item
                    or item["documentId"] != doc.doc_id
                    or item["kind"] not in ("question", "revision", "act")
                ):
                    raise ReaderError("未找到这份文件中已完成的对话。")
                self.message_edits.save(doc.doc_id, key, raw)
            elif action in ("send", "replace"):
                self.submit(raw)
            else:
                raise ValueError("action")
            self.serial += 1
            return self.view()

    def adopt(self, doc, raw):
        """Use only the saved suggestion and its own original target, once."""
        key = raw.get("suggestionId")
        entry = self.chat.get(key) if isinstance(key, str) else None
        if (
            not entry
            or not entry.get("suggestion")
            or entry["documentId"] != doc.doc_id
        ):
            raise ReaderError("找不到本文件的动作建议。")
        if entry.get("adopted") or any(
            j.get("_origin") == key for j in self.jobs.values()
        ):
            raise ReaderError("已经采用或正在核对这条建议。")
        suggestion = entry["suggestion"]
        op = suggestion["op"]
        if isinstance(doc, ProgramDocument):
            if raw.get("runId") != suggestion["runId"]:
                raise ReaderError("这条建议来自另一组数据。")
            self.event(entry, doc.format + ".applied", suggestion)
            self.record_adoption(key)
            return
        if isinstance(doc, MediaFile):
            if (
                op != "note"
                or entry.get("mediaId") != doc.fingerprint
                or not entry.get("target")
            ):
                raise ReaderError("媒体或原始时间段无效。")
            self.annotations[doc.doc_id].add_suggestion(
                raw.get("revision"), entry["target"], suggestion
            )
            self.record_adoption(key)
            return
        if op in ("marks", "changes"):
            self.check_base(doc, suggestion["version"])
            if op == "marks":
                entry["added"] = self.annotations[doc.doc_id].add_marks(
                    raw.get("revision"), suggestion["marks"]
                )
                self.record_adoption(key)
            else:
                if not (entry.get("target") or {}).get("whole"):
                    raise ReaderError("未授权全文修订。")
                edit = (
                    dict(op="patches", changes=suggestion["changes"])
                    if "changes" in suggestion
                    else dict(op="replace", text=suggestion["text"])
                )
                self.canvas_edit(doc, dict(edit, whole=True, view="source"), origin=key)
            return
        target = current_span(entry["target"], doc.history())
        if not target or target.get("whole"):
            raise ReaderError("原文已变化，请重新选取并请求动作。")
        a, b = target["start"], target["end"]
        if op in MARKS:
            self.annotations[doc.doc_id].edit(
                dict(
                    op="add",
                    revision=raw.get("revision"),
                    kind=op,
                    color=suggestion["color"],
                    note=suggestion["text"],
                    start=a,
                    end=b,
                    quote=doc.text[a:b],
                )
            )
            self.record_adoption(key)
        else:
            self.canvas_edit(
                doc,
                dict(
                    suggestion,
                    view=entry["view"],
                    start=a,
                    end=b,
                    quote=doc.text[a:b],
                    whole=bool(target.get("whole")),
                ),
                origin=key,
            )

    def record_adoption(self, key):
        entry = self.chat[key]
        entry["adopted"] = True
        self.event(
            entry,
            "adopted",
            dict(
                added=entry.get("added"), version=self.docs[entry["documentId"]].version
            ),
        )
        try:
            with closing(sqlite3.connect(self.log)) as db, db:
                db.execute(
                    "UPDATE messages SET payload=? WHERE id=?", (packed(entry), key)
                )
        except sqlite3.Error:
            entry["warning"] = (
                "内容已保存，但采用状态未能写入历史库。重启后请勿重复采用。"
            )

    def canvas_edit(self, doc, raw, *, origin=None):
        """Local tools use the same locks, preview policy and history as a revision."""
        labels = {
            "replace": "替换",
            "insertBefore": "前插",
            "insertAfter": "后插",
            "delete": "删除",
            "move": "移动",
            "patches": "多处替换",
        }
        scope, span, text = plan_edit(doc, raw)
        self.check_locks(doc, span)
        op = raw["op"]
        job = dict(
            id=secrets.token_urlsafe(20),
            documentId=doc.doc_id,
            kind="canvas",
            _op=op,
            _origin=origin,
            _movement=annotation_movement(raw),
            view=raw["view"],
            instruction=labels[op],
            target=span,
            time=_now(),
            quote=doc.text[span["start"] : min(span["start"] + 500, span["end"])],
            status="queued",
            _policy="always"
            if origin and self.chat[origin]["suggestion"]["op"] == "changes"
            else self.policy,
            answer="已执行本地编辑。",
        )
        self.propose(job, doc, scope, span, text)

    def references(self, raw, doc):
        refs = raw.get("refs", [])
        if not isinstance(refs, list):
            raise ValueError("refs")
        data = []
        seen = {doc.doc_id}
        for ref in refs:
            if not isinstance(ref, dict):
                raise ValueError("reference")
            other = (
                self.check_opened(ref)
                if "opened" in ref
                else self.get(ref.get("documentId"))
            )
            self.check_base(other, ref.get("version"))
            if isinstance(other, ProgramDocument):
                raise ReaderError("请在程序标签中直接提问。")
            if isinstance(other, MediaFile):
                raise ReaderError("音视频没有可供引用的正文。")
            if other.format == "pdf" and not other.text.strip():
                raise ReaderError("引用的 PDF 没有文字层，无法提供给模型。")
            if other.doc_id in seen:
                raise ReaderError("请勿重复引用文件。")
            seen.add(other.doc_id)
            data.append(dict(name=other.name, text=other.text))
        return data

    def submit(self, raw):
        doc = self.get(raw.get("documentId"))
        jid = clean_text(raw.get("job"), 80)
        existing = self.jobs.get(jid) or self.chat.get(jid)
        if existing and existing["documentId"] == doc.doc_id:
            return
        with closing(sqlite3.connect(self.log)) as db:
            if (
                existing
                or db.execute("SELECT 1 FROM messages WHERE id=?", (jid,)).fetchone()
            ):
                raise ReaderError("任务编号已用于其他文件，请重新提交。")
        direct = raw["action"] == "replace"
        if not direct:
            self.check_base(doc, raw.get("base"))
        instruction = (
            "用回答替换原文" if direct else clean_text(raw.get("message"), 6000).strip()
        )
        # Explicit Ask always stays read-only, even when quoting a Revise: command.
        # Older clients omitted mode. Keep their prefix and inert proposal protocol.
        legacy = "mode" not in raw
        mode = raw.get("mode")
        if not legacy and (
            direct or mode not in ("ask", "act") or raw.get("suggestAction")
        ):
            raise ReaderError("请使用 Ask 或 Act 提交。")
        if mode == "ask" and (
            raw.get("continueId") or raw.get("writeAccess") not in (None, "view")
        ):
            raise ReaderError("Ask 只允许提问。")
        lesson = None
        if "teach" in raw:
            if mode != "ask" or direct or raw.get("answerId") or raw.get("refs"):
                raise ReaderError("学习模式仅限本文件的只读讲解。")
            self.check_opened(raw)
            teach, lesson = lesson_context(doc.doc_id, jid, raw["teach"], self.chat)
        revision = direct or (legacy and instruction.startswith("Revise:"))
        suggest = mode == "act" or (legacy and raw.get("suggestAction") is True)
        if suggest and (
            revision
            or (legacy and raw.get("answerId"))
            or raw.get("view") == "original"
        ):
            raise ReaderError("请直接选择当前文档的内容，再请求动作建议。")
        if not instruction or (
            not direct and (revision or mode == "act") and instruction == "Revise:"
        ):
            raise ReaderError("请填写问题或修改要求。")
        if doc.format == "pdf" and not doc.text.strip():
            raise ReaderError("此 PDF 没有可提取的文字，仅可阅读。")
        view = raw.get("view", "preview")
        if view == "original":
            if (
                not doc.pdf_revised
                or revision
                or raw.get("scope") == "document"
                or raw.get("answerId")
            ):
                raise ReaderError("对照原件时仅可就选区或可见内容提问。")
        elif view not in ("preview", "source"):
            raise ValueError("view")
        lab = isinstance(doc, ProgramDocument)
        program_state = None
        if lab:
            self.check_opened(raw)
            if legacy or direct:
                raise ReaderError("交互程序只接受 Ask 或 Act。")
        media = isinstance(doc, MediaFile)
        media_state = None
        if media:
            self.check_opened(raw)
            if (
                view != "preview"
                or legacy
                or direct
                or raw.get("scope") not in ("selection", "visible")
            ):
                raise ReaderError("媒体仅支持对播放位置或时间段使用 Ask / Act。")
        parent = None
        surroundings = None
        if direct or raw.get("answerId") is not None:
            item = self.chat.get(raw.get("answerId"))
            if (
                not item
                or item["documentId"] != doc.doc_id
                or item["kind"] == "replace"
            ):
                raise ReaderError("回答不属于这份文档。")
            if media and item.get("mediaId") != doc.fingerprint:
                raise ReaderError("原回答对应的媒体文件已变化。")
            target = (
                item.get("target")
                if media
                else current_span(item.get("target"), doc.history())
            )
            # An earlier whole-file read grants no authority to resend the file.
            if target and target.get("whole"):
                target = None
            quote = item["quote"]
            if mode == "act" and item["view"] != view:
                raise ReaderError("请切回引用回答时的原始视图，再提交 Act。")
            view = item["view"]
            if not direct:
                item = item.copy()
                self.message_edits.apply(doc.doc_id, [item])
                excerpt = clean_text(
                    raw.get("answerQuote") or item["answer"], MAX_CONTEXT
                )
                if excerpt not in item["answer"]:
                    raise ReaderError("无法核对回答选段。")
                parent = dict(
                    answerExcerpt=excerpt,
                    priorQuestion=item["instruction"],
                    parentAnswer=item["answer"][:4500],
                    originalPassage=quote,
                )
            if (
                not media
                and not lab
                and (revision or suggest)
                and (not target or view == "original")
            ):
                raise ReaderError("没有有效的原文选区，请重新选择要替换的文字。")
        else:
            target = None
        if lab:
            program_state, quote = doc.capture(raw)
            target = None
        elif media:
            media_state, target, quote = capture_media(doc, raw, target)
        elif not parent and not direct:
            target, quote = capture(doc, raw)
            if view == "original" and target:
                raise ReaderError("对照原件不能指定当前正文的坐标。")
            if (
                view in ("preview", "original")
                and raw.get("scope") == "selection"
                and (not target or doc.format == "html")
            ):
                surroundings = raw["selection"].get("surroundings")
        if revision:
            if not target:
                raise ReaderError("请先选择能准确对应源码的文字或明确选择全文。")
            self.check_locks(doc, target)
        references = self.references(raw, doc)
        kind = (
            "replace"
            if direct
            else "revision"
            if revision
            else "act"
            if mode == "act"
            else "question"
        )
        job = dict(
            id=jid,
            documentId=doc.doc_id,
            kind=kind,
            suggestAction=suggest,
            _base=doc.version,
            view=view,
            instruction=instruction,
            quote=quote,
            target=target,
            time=_now(),
            refs=[self.label(self.get(r["documentId"])) for r in raw.get("refs", [])],
            status="queued",
            _policy=self.policy,
        )
        if media:
            job["mediaId"] = doc.fingerprint
        if direct:
            edit = {"id": "selection", "text": raw.get("text")}
            proposal = plan(doc, {"selection": target}, {"edits": [edit]}, view)
            job["answer"] = edit["text"]
            self.propose(job, doc, *proposal)
            return
        cfg = self.agents[doc.doc_id]
        model = model_catalog.require(cfg["model"])
        if raw.get("model", model_catalog.CODEX) != model:
            raise ReaderError("模型已在其他窗口切换，请核对当前模型后重新提交。")
        job.update(model=model, modelLabel=model_catalog.LABELS[model])
        if lesson:
            root = self.chat.get(teach["lesson"])
            if root and root.get("model", model_catalog.CODEX) != model:
                raise ReaderError(
                    "这次讲解使用了另一模型。请另起话题，或切回原模型再继续。"
                )
            if any(
                j["documentId"] == doc.doc_id
                and j.get("teach", {}).get("lesson") == teach["lesson"]
                and j["status"] in ("queued", "running")
                for j in self.jobs.values()
            ):
                raise ReaderError("请等待本话题的上一次回答，或另起话题。")
            recall_for_turn(self.tutor_memory, teach, lesson, instruction, quote or "")
            job["teach"] = teach
            cfg = dict(
                cfg, session=False, python=False, bash=False, web=False, shared=False
            )
        persistent = cfg["session"] and view != "original"
        tools = tuple(t for t in ("python", "bash") if cfg[t] and view != "original")
        if tools and not self.backend:
            raise ReaderError("沙箱不可用，请检查隔离环境或关闭编程工具。")
        whole = bool(target and target.get("whole"))
        # A short acknowledgement can continue an unanswered action on this file.
        # It never grants write permission, adopts a proposal or inherits a scope.
        retry = None
        if raw.get("continueId"):
            previous = self.chat.get(self.agent_status(doc.doc_id)["continueId"])
            if (
                not previous
                or raw["continueId"] != previous["id"]
                or revision
                or parent
                or references
                or view == "original"
                or whole
                or not re.fullmatch(
                    r"(ok(?:ay)?|yes|好的?|可以|行|同意|确认|接受)[！!。.]?",
                    instruction,
                    re.I,
                )
            ):
                raise ReaderError("上次动作或请求范围已变化，请核对后重新提交。")
            retry = dict(
                previousRequest=previous["instruction"],
                previousReply=previous["answer"][:4500],
            )
            suggest = job["suggestAction"] = True
            job["continued"] = previous["id"]
        # Ask sees capabilities as data. Only Act receives a grant to propose one.
        discovery = doc.grant(program_state, raw.get("available", [])) if lab else None
        grant = None
        if suggest:
            grant = (
                discovery
                if lab
                else MediaGrant.discover(
                    media_state, target, raw.get("writeAccess", "view")
                )
                if media
                else act_grant(
                    doc,
                    view,
                    target,
                    raw.get("writeAccess", "edit" if legacy else "view"),
                    legacy=legacy,
                    mask_state=raw.get("maskState", "empty"),
                )
            )
            job["writeAccess"] = grant.access
            if mode == "act" and grant.access == "edit":
                self.check_locks(doc, target)
                if retry:
                    job["_policy"] = "always"
        has_sandbox = bool(tools)
        web = model == model_catalog.CODEX and cfg["web"] and view != "original"
        network = tuple(t for t in tools if cfg[t + "Network"])
        exchange = None
        if cfg["shared"] and view != "original":
            folder = self._active_folder(cfg)
            writable = mode == "act" and not retry
            exchange = FileExchange(folder, self.lock, writable)
            tools += READ_TOOLS
            if writable:
                tools += (WRITE_TOOL,)
        prefs = Preferences(self.directory / "preferences.json", doc.doc_id)
        settings = prefs.state()
        if lesson:
            settings["enabled"] = False
        template, _ = self.templates.capture(
            "observer"
            if lesson and teach["stage"] == "review"
            else "retell"
            if lesson and teach["stage"] in (*PRESENTATIONS, "comment")
            else "teach"
            if lesson
            else doc.format
            if lab
            else "media"
            if media
            else "act"
            if mode == "act"
            else "action"
            if suggest
            else kind,
            bool(parent),
            settings["enabled"],
        )
        prompt, allowed = prepare(
            doc,
            target,
            quote,
            view,
            "用户回复「"
            + instruction
            + "」。请结合上次未执行的动作和答复提出可执行建议，沿用这次的权限范围。"
            if retry
            else instruction,
            references,
            parent or retry,
            revision,
            template,
            settings,
            surroundings=surroundings,
            lesson=lesson,
            media=media_state,
            program_state=program_state,
            program_actions=discovery.actions if discovery else None,
            grant=grant,
            has_sandbox=has_sandbox,
            tool_rules=agent_runtime.rules(
                tools, grant, whole, web=web, network=network
            )
            if tools or web
            else "",
        )
        job.update(
            session=persistent,
            _auto=bool(grant and grant.may_mark and cfg["autoMarks"] and not retry),
            _annotation_revision=self.annotations[doc.doc_id].revision,
            phase="等待前一轮会话"
            if persistent and doc.doc_id in self.session_queues
            else "等待执行",
        )
        snapshot = SimpleNamespace(
            text=doc.text, format=doc.format, version=doc.version
        )
        self.event(
            job,
            "queued",
            dict(
                instruction=instruction,
                model=model,
                modelLabel=job["modelLabel"],
                version=doc.version,
                session=persistent,
                tools=tools,
                web=web,
                network=network,
                sharedPath=cfg["sharedPath"] if exchange else None,
                scope=raw.get("scope"),
                action=suggest,
                mode="teach" if lesson else mode or kind,
                teaching=job.get("teach"),
                writeAccess=grant.access if grant else "edit" if revision else "view",
                operations=grant.ops if grant else (),
                policy=job["_policy"],
                autoMarks=job["_auto"],
            ),
        )
        self.retries.pop(doc.doc_id, None)
        self.jobs[jid] = job
        args = (
            job,
            prompt,
            allowed,
            prefs,
            settings,
            snapshot,
            tools,
            persistent,
            whole,
            grant,
            exchange,
            web,
            network,
        )
        if not persistent:
            self.pool.submit(self.worker, *args)
            return
        queue = self.session_queues.setdefault(doc.doc_id, deque())
        queue.append(args)
        if len(queue) == 1:
            self.pool.submit(self._drain, doc.doc_id)

    def _drain(self, key):
        # A queue per thread avoids concurrent resumes and blocked pool workers.
        while True:
            with self.lock:
                queue = self.session_queues[key]
                args = queue[0]
            self.worker(*args)
            with self.lock:
                queue.popleft()
                if not queue:
                    del self.session_queues[key]
                    return

    def session_context(self, key):
        counts = Counter(
            f"{m['color']} {m['kind']}"
            for m in self.annotations[key].view()["items"]
            if not m["orphaned"]
        )
        latest = max(
            (
                m
                for m in self.chat.values()
                if m["documentId"] == key
                and m.get("suggestAction")
                and m["time"] >= self.agents[key].get("since", "")
            ),
            key=lambda item: item["time"],
            default=None,
        )
        context = dict(currentVersion=self.docs[key].version, activeMarks=counts)
        cfg = self.agents[key]
        if cfg["model"] != model_catalog.CODEX and cfg["id"]:
            # DeepSeek chat completions are stateless. Replay only this file's
            # completed ordinary turns in the current locally delimited session.
            turns = sorted(
                (
                    m
                    for m in self.chat.values()
                    if m["documentId"] == key
                    and m.get("session")
                    and m.get("model") == cfg["model"]
                    and m["time"] >= cfg["since"]
                ),
                key=lambda m: m["time"],
            )
            context["recentTurnsAsData"] = [
                dict(user=m["instruction"][:2000], assistant=m["answer"][:3000])
                for m in turns[-6:]
            ]
        if latest:
            suggestion = latest.get("suggestion") or {}
            context["lastAction"] = dict(
                op=latest.get("operation", suggestion.get("op")),
                count=suggestion.get("count"),
                adopted=bool(latest.get("adopted") or latest.get("version")),
                added=latest.get("added"),
            )
        return context

    def suggest(self, job, doc, suggestion, program):
        job["suggestion"] = suggestion
        if not suggestion:
            return
        op = suggestion["op"]
        if program:
            self.check_base(doc, job["_base"])
            suggestion["version"] = doc.version
            if op == "changes":
                return
            marks = program["marks"]
            first = marks[0]
            suggestion["first"] = dict(start=first["start"], end=first["end"])
        elif op in MARKS:
            target = job["target"]
            marks = [
                dict(
                    start=target["start"],
                    end=target["end"],
                    kind=op,
                    color=suggestion["color"],
                    note=suggestion["text"],
                )
            ]
        else:
            return
        store = self.annotations[doc.doc_id]
        if (
            job["_auto"]
            and doc.version == job["_base"]
            and store.revision == job["_annotation_revision"]
        ):
            job["added"] = store.add_marks(store.revision, marks)
            job["adopted"] = True
            self.event(job, "adopted", dict(added=job["added"], automatic=True))
            job["answer"] += (
                f"\n工作台已核对 {len(marks)} 处，新增 {job['added']} 条批注。"
            )

    def act(self, job, doc, snapshot, grant, allowed, result, program):
        """Use the same host-side edit planner and policy for every Act response."""
        if job["kind"] == "act" and result.get("edits"):
            raise ReaderError("Act 返回了多余的修订指令，未执行。")
        suggestion = program or grant.validate(result.get("canvasAction"))
        op = suggestion["op"] if suggestion else "none"
        job["operation"] = op
        if isinstance(grant, ProgramGrant):
            if program:
                raise ReaderError("交互程序不能采用工具生成的文档改动。")
            job["suggestion"] = suggestion
            return None
        if isinstance(grant, MediaGrant):
            if program:
                raise ReaderError("不能将程序写入媒体。")
            doc.assert_current()
            job["suggestion"] = suggestion
            if op == "note":
                suggestion["durationMs"] = grant.duration_ms
                store = self.annotations[doc.doc_id]
                if job["_auto"] and store.revision == job["_annotation_revision"]:
                    store.add_suggestion(store.revision, job["target"], suggestion)
                    job.update(adopted=True, added=1)
                    self.event(job, "adopted", dict(added=1, automatic=True))
            return None
        if program:
            self.check_base(doc, snapshot.version)
            if op == "marks" and grant.may_mark:
                end = grant.offset + (
                    len(snapshot.text) if grant.whole else len(job["quote"])
                )
                if not all(
                    grant.offset <= m["start"] < m["end"] <= end
                    for m in program["marks"]
                ):
                    raise ReaderError("程序批注超出授权范围。")
            elif op != "changes" or not grant.may_replace_source:
                raise ReaderError("程序操作超出本轮权限。")
        if job["kind"] != "act" or (op not in CONTENT and op != "changes"):
            self.suggest(job, doc, suggestion, program)
            return None
        if op == "changes":
            # Program edits always require one full diff review, even under 'never'.
            job["_policy"] = "always"
            raw = (
                dict(op="patches", changes=program["changes"])
                if "changes" in program
                else dict(op="replace", text=program["text"])
            )
            job["_movement"] = annotation_movement(raw)
            return plan_edit(snapshot, dict(raw, whole=True, view="source"))
        if op in ("rewriteNearby", "rewriteDocument"):
            scope = "nearby" if op == "rewriteNearby" else "document"
            return plan(
                doc,
                allowed,
                {"edits": [{"id": scope, "text": suggestion["text"]}]},
                job["view"],
            )
        span = allowed["selection"]
        job["_op"] = op
        return plan_edit(
            snapshot,
            dict(
                suggestion,
                start=span["start"],
                end=span["end"],
                quote=job["quote"],
                view=job["view"],
            ),
        )

    def worker(
        self,
        job,
        prompt,
        allowed,
        prefs,
        settings,
        snapshot,
        tools,
        persistent,
        whole,
        grant,
        exchange,
        web,
        network,
    ):
        revision = job["kind"] == "revision"
        key = job["documentId"]

        def event(kind, data):
            if (
                kind == "shared.result"
                and data.get("status") == "ok"
                and data.get("action") == WRITE_TOOL
            ):
                with self.lock:
                    receipt = {
                        k: data[k]
                        for k in ("folder", "path", "bytes", "created", "sha256")
                    }
                    receipt["folderIdentity"] = exchange.folder.identity
                    job.setdefault("sharedWrites", []).append(receipt)
                    self.serial += 1
            self.event(job, kind, data)

        try:
            with self.lock:
                job["status"] = "running"
                self.serial += 1
                cfg = self.agents[key]
                model = job["model"]
                session = None
                if persistent and model == model_catalog.CODEX:
                    session = {"id": cfg["id"]} if cfg["id"] else {}
                if persistent:
                    prompt = (
                        "Current workspace facts override earlier turns. Apply only this turn's permissions.\n"
                        + packed(self.session_context(key))
                        + "\n\n"
                        + prompt
                    )
            event("started", dict(version=snapshot.version))
            source = snapshot.text if whole else job["quote"]
            result, program = agent_runtime.run_turn(
                prompt,
                revision,
                settings["enabled"],
                grant,
                tools,
                session,
                event,
                snapshot,
                source,
                whole,
                exchange=exchange,
                model=model,
                teaching=bool(job.get("teach")),
                web=web,
                network=network,
            )
            with self.lock:
                next_id = session["id"] if session else cfg["id"]
                if persistent and model != model_catalog.CODEX and not next_id:
                    next_id = "local-" + secrets.token_hex(16)
                if cfg["id"] != next_id:
                    updated = dict(cfg, id=next_id)
                    self.journal.save(key, updated)
                    self.agents[key] = updated
                doc = self.get(key)
                job["answer"] = clean_text(
                    result["answer"], MAX_CONTEXT, empty=bool(program)
                )
                if job.get("teach") and job["teach"]["stage"] not in (
                    *PRESENTATIONS,
                    "review",
                ):
                    try:
                        job["connection"] = validate_connection(
                            result.get("connection")
                        )
                    except (ValueError, ReaderError):
                        job["warning"] = "候选联系格式无效，仍可手动整理这次讲解。"
                proposal = None
                if grant:
                    proposal = self.act(
                        job, doc, snapshot, grant, allowed, result, program
                    )
                elif revision:
                    proposal = plan(doc, allowed, result, job["view"])
                if proposal:
                    self.propose(job, doc, *proposal)
                else:
                    self.finish(job)
                self.serial += 1
            if settings["enabled"]:
                try:
                    prefs.learn(
                        {"message": job["instruction"]},
                        result.get("signals", []),
                        job["time"],
                        submitted_rev=settings["rev"],
                    )
                except Exception as exc:
                    print("偏好未更新", type(exc).__name__, flush=True)
        except Exception as exc:
            with self.lock:
                job.update(
                    status="error",
                    error=str(exc)
                    if isinstance(exc, ReaderError)
                    else "未能处理本次请求，请核对返回格式和文件权限。",
                )
                event("error", dict(message=job["error"], type=type(exc).__name__))
                self.serial += 1

    def propose(self, job, doc, scope, span, text):
        moved = current_span(span, doc.history())
        if not moved:
            raise ReaderError("原文已变化，未应用修改。")
        self.check_locks(doc, moved, job["id"])
        before = doc.text[moved["start"] : moved["end"]]
        if before == text:
            if job["kind"] == "canvas":
                raise ReaderError("正文没有变化。")
            self.finish(job)
            return
        policies = (job["_policy"], self.policy)
        if "always" in policies or ("outside" in policies and scope != "selection"):
            job.update(
                status="preview",
                _reserved=moved,
                preview=dict(before=before, after=text, scope=scope),
            )
            self.event(job, "preview", dict(scope=scope, origin=job.get("_origin")))
            self.jobs[job["id"]] = job
            return
        self.write(job, doc, moved, text)

    def write(self, job, doc, span, text):
        self.check_locks(doc, span, job["id"])
        a, b = span["start"], span["end"]
        updated = doc.text[:a] + text + doc.text[b:]
        change = dict(start=a, end=b, length=len(text))
        # Reserve the selection until acceptance, but log the actual insertion
        # so references to the unchanged words can survive.
        if job.get("_op") in ("insertBefore", "insertAfter"):
            at = a if job["_op"] == "insertBefore" else b
            change = dict(start=at, end=at, length=len(text) - (b - a))
        doc.commit(span["version"], updated, job["kind"], span=change)
        self.annotations[doc.doc_id].changed(job.get("_movement"))
        job["version"] = doc.version
        if job.get("_origin"):
            self.record_adoption(job["_origin"])
        self.finish(job)

    def finish(self, job):
        entry = {
            k: v for k, v in job.items() if not k.startswith("_") and k != "preview"
        }
        entry["status"] = "done"
        try:
            with closing(sqlite3.connect(self.log)) as db, db:
                db.execute(
                    "INSERT INTO messages VALUES(?,?,?)",
                    (job["id"], job["documentId"], packed(entry)),
                )
        except sqlite3.Error:
            # The file has its own durable version. Never offer to apply it twice.
            entry["warning"] = "本条对话未能写入历史库，关闭工作台前请复制保存。"
        if job["kind"] in ("question", "revision", "act"):
            self.event(
                job,
                "done",
                dict(
                    answer=job["answer"],
                    model=job.get("model"),
                    version=job.get("version"),
                    operation=job.get("operation"),
                    suggestion=job.get("suggestion"),
                    adopted=bool(job.get("adopted")),
                    sharedWrites=job.get("sharedWrites", []),
                ),
            )
        key = job["documentId"]
        self.retries.pop(key, None)
        if (
            job.get("suggestAction")
            and not job.get("suggestion")
            and job.get("operation") == "none"
            and not job.get("continued")
            and not job.get("sharedWrites")
            and not job["refs"]
            and not (job.get("target") or {}).get("whole")
            and not any(
                m["documentId"] == key and m["time"] > job["time"]
                for m in self.chat.values()
            )
        ):
            self.retries[key] = {job["_base"]: job["id"]}
        self.chat[job["id"]] = entry
        self.jobs.pop(job["id"], None)
