"""Local, revocable approvals for sharing individual knowledge-map edges."""

import re
import secrets
import sqlite3
import unicodedata
from contextlib import closing

from document import clean_text
from errors import ReaderError
from learning_store import LearningStore, _excerpt
from learning_store import _revision as _graph_revision
from preferences import _now

_BAD_REQUEST = "请核对个人记忆的操作参数。"
_ACTIONS = ("rememberEdge", "forgetMemory", "clearMemories")

# Treat an implicit threshold search as such only with corroborating cues.
_SEARCH = re.compile(
    r"二分(?:查找|搜索|答案|法)|折半查找|(?<![a-z])binary[ _-]*search(?![a-z])"
)
_MONOTONE = re.compile(
    r"单调(?:性|递[增减]|不[增减]|(?=$|[^\u3400-\u9fff]|[的吗呢]))|"
    r"(?<![a-z])monoton(?:e|ic|icity)(?![a-z])"
)
_SORTED = re.compile(
    r"有序(?:数组|序列|列表)|\b(?:sorted|ordered) (?:array|list|sequence)\b"
)
_THRESHOLD = re.compile(
    r"最[大小]可行|第一个(?:为)?真|最后一个(?:为)?假|"
    r"\b(?:(?:minimum|maximum|smallest|largest) feasible|first true|last false)\b"
)
_FLIP = re.compile(
    r"假(?:变为?|转为?|到|后|→)真|真(?:变为?|转为?|到|后|→)假|"
    r"\bfalse[ -]*(?:to|then|→|>)[ -]*true\b|\btrue[ -]*(?:to|then|→|>)[ -]*false\b"
)
_STOP = frozenset(
    "a an and are as at be by for from in is of on or that the to with".split()
)


def _terms(text):
    """Case-fold words and use overlapping Chinese pairs without a segmenter."""
    text = unicodedata.normalize("NFKC", text).casefold()
    terms = set(re.findall(r"[a-z][a-z0-9]+", text)) - _STOP
    for run in re.findall(r"[\u3400-\u9fff]+", text):
        terms.update(run[i : i + 2] for i in range(len(run) - 1))
    cues = (_FLIP, _THRESHOLD, _SORTED)
    if _SEARCH.search(text) or sum(bool(cue.search(text)) for cue in cues) >= 2:
        terms.add("@binary-search")
    if _MONOTONE.search(text) or ("@binary-search" in terms and _FLIP.search(text)):
        terms.add("@monotone")
    return terms


def _score(item, query):
    # Require a concept match. Generic linking verbs and incidental overlap
    # in a long explanation must never trigger sharing on their own.
    score = 0
    for label in (item["from"], item["to"]):
        terms = _terms(label)
        hits = terms & query
        if hits and (
            hits == terms or len(hits) >= 2 or hits & {"@monotone", "@binary-search"}
        ):
            score += 4 + min(len(hits), 3)
    if score:
        score += min(2, len(query & _terms(item["reason"] + " " + item["boundary"])))
    return score


def _revision(db):
    return db.execute("SELECT revision FROM tutor_memory_state").fetchone()[0]


class TutorMemory:
    def __init__(self, path):
        self.path = path
        LearningStore(path)  # The graph must exist before installing its triggers.
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS tutor_memory_state (
                id INTEGER PRIMARY KEY CHECK (id = 1), revision INTEGER NOT NULL
            )""")
            db.execute("INSERT OR IGNORE INTO tutor_memory_state VALUES (1, 0)")
            db.execute("""CREATE TABLE IF NOT EXISTS tutor_memory (
                id TEXT PRIMARY KEY, document TEXT NOT NULL, edge TEXT NOT NULL,
                created TEXT NOT NULL, UNIQUE (document, edge)
            )""")
            # Revoke in the graph writer's transaction, even if no reader is
            # running. Editing back to the original wording cannot revive consent.
            for event in ("UPDATE", "DELETE"):
                db.execute(f"""
                    CREATE TRIGGER IF NOT EXISTS tutor_revoke_on_{event}
                    AFTER {event} ON learning_edges
                    WHEN EXISTS (SELECT 1 FROM tutor_memory
                                 WHERE document=OLD.document AND edge=OLD.id)
                    BEGIN
                        DELETE FROM tutor_memory WHERE document=OLD.document AND edge=OLD.id;
                        UPDATE tutor_memory_state SET revision=revision+1;
                    END
                """)

    def view(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN")
            revision = _revision(db)
            db.row_factory = sqlite3.Row
            rows = db.execute("""
                SELECT m.id, m.document AS documentId, m.edge AS edgeId,
                       e.subject AS "from", e.relation, e.object AS "to",
                       e.reason, e.boundary, m.created
                FROM tutor_memory m JOIN learning_edges e
                  ON e.document=m.document AND e.id=m.edge
                ORDER BY m.created DESC, m.id
            """)
            return dict(revision=revision, items=[dict(row) for row in rows])

    def change(self, document_id, raw):
        if (
            not isinstance(raw, dict)
            or raw.get("documentId", document_id) != document_id
        ):
            raise ReaderError(_BAD_REQUEST)
        action, revision = raw.get("action"), raw.get("revision")
        if action not in _ACTIONS or type(revision) is not int or revision < 0:
            raise ReaderError(_BAD_REQUEST)
        try:
            clean_text(document_id, 80)
            if action == "rememberEdge":
                edge = clean_text(raw.get("edgeId"), 80)
                graph = raw.get("graphRevision")
                if type(graph) is not int or graph < 0:
                    raise ReaderError(_BAD_REQUEST)
            elif action == "forgetMemory":
                key = clean_text(raw.get("id"), 80)
        except ValueError as exc:
            raise ReaderError(_BAD_REQUEST) from exc

        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if revision != _revision(db):
                raise ReaderError("个人记忆已在别处修改，请刷新后重试。")
            if action == "rememberEdge":
                if graph != _graph_revision(db, document_id):
                    raise ReaderError("知识图已在别处修改，请重新核对这条联系。")
                result = db.execute(
                    """INSERT OR IGNORE INTO tutor_memory (id, document, edge, created)
                       SELECT ?, document, id, ? FROM learning_edges
                       WHERE document=? AND id=?""",
                    (secrets.token_hex(16), _now(), document_id, edge),
                )
                if not result.rowcount:
                    raise ReaderError(
                        "这份文档中没有这条知识联系，或它已加入个人记忆。"
                    )
            elif action == "forgetMemory":
                if not db.execute(
                    "DELETE FROM tutor_memory WHERE id=?", (key,)
                ).rowcount:
                    raise ReaderError("找不到这条个人记忆。")
            else:
                db.execute("DELETE FROM tutor_memory")
            db.execute("UPDATE tutor_memory_state SET revision=revision+1")

    def recall(self, text, limit=3):
        """Return compact approved connections, strongest match then newest first."""
        if not isinstance(text, str) or type(limit) is not int or limit < 0:
            raise ReaderError(_BAD_REQUEST)
        query = _terms(text)
        if not query or not limit:
            return []
        matches = []
        for item in self.view()["items"]:
            for field in ("reason", "boundary"):
                item[field] = _excerpt(item[field], 240)
            score = _score(item, query)
            if score:
                matches.append((score, item))
        matches.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in matches[:limit]]
