"""User edits are a local display layer over the immutable conversation log."""

import sqlite3
from contextlib import closing

from document import clean_text
from errors import ReaderError


class MessageEdits:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS message_edits (
                    document TEXT NOT NULL, message TEXT NOT NULL, role TEXT NOT NULL,
                    revision INTEGER NOT NULL, body TEXT,
                    PRIMARY KEY (document, message, role)
                )
            """)

    def save(self, document, message, raw):
        role, revision = raw.get("role"), raw.get("revision")
        if (
            role not in ("user", "assistant")
            or type(revision) is not int
            or revision < 0
            or "text" not in raw
        ):
            raise ReaderError("消息编辑参数有误。")
        text = raw[
            "text"
        ]  # A null body restores the original without resetting revision.
        if text is not None:
            try:
                clean_text(text, 100_000)
            except ValueError as exc:
                raise ReaderError("消息不能为空或超过 10 万个字符。") from exc
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            key = (document, message, role)
            row = db.execute(
                "SELECT revision FROM message_edits WHERE document=? AND message=? AND role=?",
                key,
            ).fetchone()
            if revision != (row[0] if row else 0):
                raise ReaderError("这条消息已在别处修改，请重新打开编辑器。")
            db.execute(
                "INSERT OR REPLACE INTO message_edits VALUES (?,?,?,?,?)",
                (*key, revision + 1, text),
            )

    def apply(self, document, items, *, slides=False):
        """Overlay display copies only. Slide history shares its original request dict."""
        if not items:
            return
        by_id = {
            str(item.get("index", i)) if slides else item["id"]: item
            for i, item in enumerate(items)
        }
        with closing(sqlite3.connect(self.path)) as db:
            for key, role, rev, text in db.execute(
                "SELECT message, role, revision, body FROM message_edits WHERE document=?",
                (document,),
            ):
                item = by_id.get(key)
                if item is None:
                    continue
                item.setdefault("messageEdits", {})[role] = dict(
                    revision=rev, edited=text is not None
                )
                if text is not None:
                    if role == "assistant":
                        item["answer"] = text
                    elif slides:
                        item["request"] = dict(item["request"], message=text)
                    else:
                        item["instruction"] = text
