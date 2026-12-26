"""Document-scoped configuration and an append-only log of the application/CLI boundary."""

import json
import os
import re
import sqlite3
import stat
import tempfile
import threading
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qs

import model_catalog
from document import packed
from errors import ReaderError
from preferences import _now

BASE_SWITCHES = ("session", "python", "bash", "autoMarks")
NETWORK_SWITCHES = ("pythonNetwork", "bashNetwork")
SWITCHES = (*BASE_SWITCHES, "shared", "web", *NETWORK_SWITCHES)


def _record(seq, job, stamp, kind, payload):
    """Keep multiline fields verbatim, especially the actual CLI stdin."""
    data = json.loads(payload)
    header = f"=== #{seq}  {stamp}  {kind}"
    if job:
        header += "  任务 " + json.dumps(job, ensure_ascii=False)
    lines = [header + " ==="]
    fields = data.items() if isinstance(data, dict) else [("", data)]
    for key, value in fields:
        if key:
            lines.append(f"[{key}]")
        lines.append(
            value
            if isinstance(value, str)
            else json.dumps(value, ensure_ascii=False, indent=2)
        )
    return ("\n".join(lines) + "\n\n").encode("utf-8")


def _file_info(path):
    """Never follow a link or open a device/pipe for writing."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise OSError("Unsafe log file")
    return info


def _rebuild(db, doc_id, path):
    # Stream SQLite history one event at a time into a private replacement.
    # A crash or interrupted append cannot leave permanent gaps or duplicates.
    rows = db.execute(
        "SELECT seq,job,time,kind,data FROM agent_events WHERE document=? ORDER BY seq",
        (doc_id,),
    )
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, prefix=".agent-"
    ) as out:
        tmp = Path(out.name)
        try:
            for row in rows:
                out.write(_record(*row))
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


class AgentJournal:
    def __init__(self, path):
        self.path = path
        self._root = Path(path).parent.resolve() / "files"
        self._write_lock = threading.Lock()
        self._mirrors = {}
        self._errors = {}
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS agent_config (
                    document TEXT PRIMARY KEY, config TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS agent_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, document TEXT NOT NULL,
                    job TEXT NOT NULL, time TEXT NOT NULL, kind TEXT NOT NULL,
                    data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS events_by_file ON agent_events(document, seq);
                CREATE INDEX IF NOT EXISTS events_by_job ON agent_events(document, job, seq);
            """)

    def _log_path(self, doc_id):
        if not re.fullmatch(r"[a-f0-9]{32}", doc_id):
            raise ValueError("Invalid document ID")
        return self._root / doc_id / "agent.log"

    def _mirror(self, db, doc_id, row=None):
        """Best-effort readable copy. The database transaction has already committed."""
        try:
            path = self._log_path(doc_id)
            for directory in (self._root, path.parent):
                directory.mkdir(mode=0o700, exist_ok=True)
                if directory.resolve() != directory:
                    raise OSError("Unsafe log directory")
            info = _file_info(path)
            prev = self._mirrors.get(doc_id)
            if (
                row is None
                or not prev
                or not info
                or not os.path.samestat(info, prev)
                or info.st_size != prev.st_size
                or info.st_mtime_ns != prev.st_mtime_ns
                or (os.name != "nt" and info.st_mode & 0o077)
            ):
                _rebuild(db, doc_id, path)
            else:
                flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
                flags |= getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
                with os.fdopen(os.open(path, flags), "ab") as out:
                    opened = os.fstat(out.fileno())
                    if not os.path.samestat(info, opened) or opened.st_nlink != 1:
                        raise OSError("Log file changed")
                    out.write(_record(*row))
            self._mirrors[doc_id] = _file_info(path)
            self._errors.pop(doc_id, None)
        except (OSError, ValueError, RuntimeError, sqlite3.Error):
            self._mirrors.pop(doc_id, None)
            self._errors[doc_id] = (
                "文本日志未能同步。记录已保存在 SQLite，请检查日志路径、权限和磁盘空间。"
            )

    def open(self, doc_id, *, defaults=None):
        # The workspace holds the document's exclusive lease before recovery.
        with closing(sqlite3.connect(self.path)) as db, db:
            row = db.execute(
                "SELECT config FROM agent_config WHERE document=?", (doc_id,)
            ).fetchone()
            active = db.execute(
                """
                SELECT job FROM agent_events WHERE document=? AND job != ''
                GROUP BY job HAVING SUM(kind='queued') > 0 AND
                SUM(kind IN ('done','error','discarded','interrupted'))=0
            """,
                (doc_id,),
            ).fetchall()
            for (job,) in active:
                db.execute(
                    "INSERT INTO agent_events(document,job,time,kind,data) VALUES (?,?,?,?,?)",
                    (
                        doc_id,
                        job,
                        _now(),
                        "interrupted",
                        packed("上次服务已退出。请核对文件与对话记录，未自动重试。"),
                    ),
                )
        with self._write_lock, closing(sqlite3.connect(self.path)) as db:
            self._mirror(db, doc_id)
        # Fill missing fields on previously saved profiles with their legacy values.
        config = dict.fromkeys(SWITCHES, False)
        config.update(
            revision=0,
            model=model_catalog.CODEX,
            id=None,
            sharedPath="",
            sharedIdentity=None,
        )
        if row:
            config.update(json.loads(row[0]))
        elif defaults is not None:
            config.update(defaults())
        if (
            not isinstance(config["model"], str)
            or config["model"] not in model_catalog.LABELS
        ):
            raise ReaderError("保存的模型 ID 无效，无法打开助手配置。")
        return config

    def network_usage(self, doc_id):
        """Include pre-upgrade web actions and dismissed or interrupted tasks."""
        usage = {}
        with closing(sqlite3.connect(self.path)) as db:
            for job, kind, data in db.execute(
                "SELECT job,kind,CASE WHEN kind='network.sent' THEN data END "
                "FROM agent_events WHERE document=? AND kind IN ('web.request','web.result','network.sent')",
                (doc_id,),
            ):
                tool = json.loads(data).get("tool") if data else "web"
                if tool in ("python", "bash", "web"):
                    usage.setdefault(job, set()).add(tool)
        return usage

    def save(self, doc_id, cfg):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO agent_config VALUES(?,?)", (doc_id, packed(cfg))
            )

    def configure(self, doc_id, old, raw, backend, *, folder=None):
        if type(raw.get("revision")) is not int or raw["revision"] != old["revision"]:
            raise ReaderError("设置已更新，请重新打开设置。")
        if (
            any(type(raw.get(k)) is not bool for k in BASE_SWITCHES)
            or any(
                type(raw.get(k, False)) is not bool
                for k in ("shared", "web", *NETWORK_SWITCHES)
            )
            or type(raw.get("reset", False)) is not bool
        ):
            raise ReaderError("请核对智能助手设置。")
        if (raw["python"] or raw["bash"]) and not backend:
            raise ReaderError("本机没有可用的隔离环境。未在宿主系统执行代码。")
        config = {k: raw.get(k, False) for k in SWITCHES}
        previous = old.get("model", model_catalog.CODEX)
        config["model"] = model_catalog.require(raw.get("model", previous))
        confirmed = raw.get("networkConfirmed", [])
        if not isinstance(confirmed, list) or any(
            k not in NETWORK_SWITCHES for k in confirmed
        ):
            raise ReaderError("请核对联网权限。")
        for key in NETWORK_SWITCHES:
            if config[key] and not config[key.removesuffix("Network")]:
                raise ReaderError("必须先开启相应的编程工具才能授权联网。")
            if config[key] and not old.get(key) and key not in confirmed:
                raise ReaderError("开启程序联网前请先确认风险提示。")
        if config["shared"] and folder is None:
            raise ReaderError("请先选择共享目录。")
        config["sharedPath"] = str(folder.path) if folder else old["sharedPath"]
        config["sharedIdentity"] = folder.identity if folder else old["sharedIdentity"]
        changed = any(
            config[k] != old.get(k, False) for k in ("shared", "web", *NETWORK_SWITCHES)
        ) or (config["shared"] and config["sharedIdentity"] != old["sharedIdentity"])
        reset = (
            raw.get("reset")
            or not config["session"]
            or changed
            or config["model"] != previous
        )
        config.update(revision=old["revision"] + 1, id=None if reset else old["id"])
        config["since"] = (
            _now() if reset or not old["session"] else old.get("since", "")
        )
        self.save(doc_id, config)
        self.append(
            doc_id,
            "",
            "session",
            {
                **{
                    k: config[k] for k in (*SWITCHES, "revision", "sharedPath", "model")
                },
                "reset": bool(reset),
                "id": None,
            },
        )
        return config

    def append(self, doc_id, job, kind, data):
        # Order the SQL commit and file append together across background tasks.
        with self._write_lock, closing(sqlite3.connect(self.path)) as db:
            row = (job, _now(), kind, packed(data))
            with db:
                cursor = db.execute(
                    "INSERT INTO agent_events(document,job,time,kind,data) VALUES(?,?,?,?,?)",
                    (doc_id, *row),
                )
            self._mirror(db, doc_id, (cursor.lastrowid, *row))

    def read(self, query, documents):
        params = parse_qs(query, max_num_fields=5)
        if any(len(v) != 1 for v in params.values()):
            raise ValueError("duplicate filter")
        args = {k: v[0] for k, v in params.items()}
        doc_id = args.get("documentId")
        if doc_id not in documents:
            raise ReaderError("请先打开对应文件。")
        sql = "SELECT seq, job, time, kind, data FROM agent_events WHERE document=?"
        values = [doc_id]
        if args.get("job"):
            sql += " AND job=?"
            values.append(args["job"])
        for key, sign in (("before", "<"), ("after", ">")):
            if key in args:
                n = int(args[key])
                if not 0 <= n < 2**63:
                    raise ValueError("cursor")
                sql += " AND seq" + sign + "?"
                values.append(n)
        order = "ASC" if "after" in args else "DESC"
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                sql + " ORDER BY seq " + order + " LIMIT 41", values
            ).fetchall()
        events = [
            dict(seq=n, job=job, time=t, kind=kind, data=json.loads(data))
            for n, job, t, kind, data in rows[:40]
        ]
        result = dict(
            events=events, more=len(rows) > 40, logPath=str(self._log_path(doc_id))
        )
        if error := self._errors.get(doc_id):
            result["logError"] = error
        return result
