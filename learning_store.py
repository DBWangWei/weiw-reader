"""Document-local, explicitly confirmed connections, separate from the chat log."""

import json
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

from document import clean_text, packed
from errors import ReaderError
from preferences import _now
from teaching import STAGES

_REQUIRED = ("from", "relation", "to")
_FIELDS = (*_REQUIRED, "reason", "boundary")
_BAD_CONNECTION = (
    "请填写两个概念和它们的关系，每项最多 80 字。理由和适用条件各限 1,200 字。"
)
_BAD_REQUEST = "请核对知识联系的编辑参数。"
_BAD_ORIGIN = "找不到这份文档中已完成的教学对话，请核对来源。"


def validate_connection(value):
    """An entirely blank model candidate means no connection was proposed."""
    if value is None:
        return None
    if not isinstance(value, dict) or value.keys() - _FIELDS:
        raise ReaderError(_BAD_CONNECTION)
    fields = {}
    for key in _FIELDS:
        text = value.get(key, "")
        if not isinstance(text, str):
            raise ReaderError(_BAD_CONNECTION)
        try:
            text = clean_text(text, len(text), empty=True).strip()
        except ValueError as exc:
            raise ReaderError(_BAD_CONNECTION) from exc
        if len(text) > (80 if key in _REQUIRED else 1200):
            raise ReaderError(_BAD_CONNECTION)
        fields[key] = text
    if not any(fields.values()):
        return None
    if not all(fields[key] for key in _REQUIRED):
        raise ReaderError(_BAD_CONNECTION)
    return fields


def _excerpt(text, limit):
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _origin(db, document, message):
    """Snapshot the original teaching turn, never the editable display copy."""
    if not message:
        return dict(source="", student="", stage="")
    try:
        row = db.execute(
            "SELECT payload FROM messages WHERE document=? AND id=?",
            (document, message),
        ).fetchone()
        item = json.loads(row[0]) if row else None
        if (
            not isinstance(item, dict)
            or item.get("documentId") != document
            or item.get("id") != message
            or item.get("status") != "done"
            or item.get("kind", "question") != "question"
            or not isinstance(item.get("teach"), dict)
            or item["teach"].get("stage") not in STAGES
        ):
            raise ReaderError(_BAD_ORIGIN)
        clean_text(item["teach"].get("lesson"), 80)
        instruction = clean_text(item.get("instruction"), 6000)
        quote = clean_text(item.get("quote"), 100_000, empty=True)
    except (ValueError, TypeError, RecursionError, sqlite3.Error) as exc:
        raise ReaderError(_BAD_ORIGIN) from exc
    return dict(
        source=_excerpt(quote, 240),
        student=_excerpt(instruction, 1200),
        stage=item["teach"]["stage"],
    )


def _revision(db, document):
    return db.execute(
        "SELECT COALESCE(MAX(revision), 0) FROM learning_history WHERE document=?",
        (document,),
    ).fetchone()[0]


def _save(db, document, key, message, fields, stamp):
    params = dict(fields, document=document, id=key)
    try:
        if key:
            db.execute(
                """UPDATE learning_edges
                   SET subject=:from, relation=:relation, object=:to,
                       reason=:reason, boundary=:boundary
                   WHERE document=:document AND id=:id""",
                params,
            )
        else:
            key = secrets.token_hex(16)
            params.update(
                id=key,
                messageId=message,
                created=stamp,
                **_origin(db, document, message),
            )
            db.execute(
                """INSERT INTO learning_edges VALUES
                   (:document, :id, :from, :relation, :to, :reason, :boundary,
                    :messageId, :source, :student, :stage, :created)""",
                params,
            )
    except sqlite3.IntegrityError as exc:
        raise ReaderError("这条知识联系已存在，请直接编辑。") from exc
    return key


class LearningStore:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS learning_edges (
                    document TEXT NOT NULL, id TEXT NOT NULL,
                    subject TEXT NOT NULL, relation TEXT NOT NULL, object TEXT NOT NULL,
                    reason TEXT NOT NULL, boundary TEXT NOT NULL,
                    messageId TEXT NOT NULL, source TEXT NOT NULL, student TEXT NOT NULL,
                    stage TEXT NOT NULL, created TEXT NOT NULL,
                    PRIMARY KEY (document, id),
                    UNIQUE (document, subject, relation, object)
                );
                CREATE TABLE IF NOT EXISTS learning_history (
                    document TEXT NOT NULL, revision INTEGER NOT NULL, id TEXT NOT NULL,
                    time TEXT NOT NULL, action TEXT NOT NULL, fields TEXT,
                    PRIMARY KEY (document, revision)
                );
            """)

    def view(self, document_id):
        with closing(sqlite3.connect(self.path)) as db, db:
            # The revision and edges must describe the same committed snapshot.
            db.execute("BEGIN")
            revision = _revision(db, document_id)
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT id, subject AS "from", relation, object AS "to",
                          reason, boundary, messageId, source, student, stage, created
                   FROM learning_edges WHERE document=? ORDER BY created, id""",
                (document_id,),
            )
            edges = [dict(row) for row in rows]
            # A later edit resets the schedule; old self-assessments stay in history.
            last = db.execute(
                """
                SELECT h.id,h.fields FROM learning_history h
                JOIN (SELECT id,MAX(revision) AS revision FROM learning_history
                      WHERE document=? GROUP BY id) latest
                ON latest.id=h.id AND latest.revision=h.revision
                WHERE h.document=? AND h.action='reviewConnection'""",
                (document_id, document_id),
            )
            schedule = {row["id"]: json.loads(row["fields"]) for row in last}
            for edge in edges:
                if edge["id"] in schedule:
                    edge["review"] = schedule[edge["id"]]
            return dict(revision=revision, edges=edges)

    def change(self, document_id, raw):
        if (
            not isinstance(raw, dict)
            or raw.get("documentId", document_id) != document_id
        ):
            raise ReaderError(_BAD_REQUEST)
        action, revision = raw.get("action"), raw.get("revision")
        if (
            action not in ("saveConnection", "deleteConnection", "reviewConnection")
            or type(revision) is not int
            or revision < 0
        ):
            raise ReaderError(_BAD_REQUEST)
        try:
            clean_text(document_id, 80)
            key = clean_text(raw.get("id"), 80, empty=action == "saveConnection")
            message = clean_text(raw.get("messageId", ""), 80, empty=True)
        except ValueError as exc:
            raise ReaderError(_BAD_REQUEST) from exc
        fields = None
        if action == "saveConnection":
            fields = validate_connection({k: raw[k] for k in _FIELDS if k in raw})
            if not fields:
                raise ReaderError(_BAD_CONNECTION)

        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if revision != _revision(db, document_id):
                raise ReaderError("知识图已在别处修改，请重新打开后再试。")
            if key:
                row = db.execute(
                    "SELECT messageId FROM learning_edges WHERE document=? AND id=?",
                    (document_id, key),
                ).fetchone()
                if not row:
                    raise ReaderError("这份文档中没有这条知识联系。")
                if message and message != row[0]:
                    raise ReaderError("不能更改已有知识联系的来源。")
                message = row[0]

            # Keep past wording without duplicating chat excerpts on every edit.
            stamp = _now()
            if action == "reviewConnection":
                result = raw.get("result")
                if result not in ("independent", "prompted", "retry"):
                    raise ReaderError("请选择本次自测的结果。")
                days = {"retry": 1, "prompted": 3, "independent": 7}[result]
                due = datetime.fromisoformat(stamp) + timedelta(days=days)
                payload = packed(dict(result=result, at=stamp, due=due.isoformat()))
            elif action == "deleteConnection":
                db.execute(
                    "DELETE FROM learning_edges WHERE document=? AND id=?",
                    (document_id, key),
                )
                payload = None
            else:
                key = _save(db, document_id, key, message, fields, stamp)
                payload = packed(dict(fields, messageId=message))
            db.execute(
                "INSERT INTO learning_history VALUES (?,?,?,?,?,?)",
                (document_id, revision + 1, key, stamp, action, payload),
            )
