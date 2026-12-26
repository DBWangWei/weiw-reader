"""Local confirmation, attribution and revision isolation for concept connections."""

import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path
from threading import Barrier

from errors import ReaderError
from learning_store import LearningStore, validate_connection
from message_edits import MessageEdits

LINK = {"from": "单调有界", "relation": "推出", "to": "收敛"}
SAVE = dict(LINK, action="saveConnection", id="", revision=0, messageId="")


class ConnectionValidation(unittest.TestCase):
    def test_trim_and_distinguish_absent_from_partial(self):
        blank = dict.fromkeys([*LINK, "reason", "boundary"], " \n\u3000")
        for value in (None, {}, blank):
            self.assertIsNone(validate_connection(value))
        raw = {key: " \n" + value + "\u3000" for key, value in LINK.items()}
        original = raw.copy()
        self.assertEqual(validate_connection(raw), dict(LINK, reason="", boundary=""))
        self.assertEqual(raw, original)
        self.assertEqual(
            validate_connection(
                dict(raw, reason=" 第一步\n第二步 ", boundary=" 实数 ")
            ),
            dict(LINK, reason="第一步\n第二步", boundary="实数"),
        )
        for value in (
            False,
            1,
            "",
            [],
            {"reason": "缺少概念"},
            {"subject": "?"},
            dict(LINK, extra=""),
            dict(LINK, to=" "),
            dict(LINK, relation=None),
            dict(LINK, reason={}),
            dict(LINK, boundary=1),
            dict(LINK, to="\udc00"),
            dict(LINK, reason="错\x00误"),
        ):
            with self.subTest(value=value), self.assertRaises(ReaderError):
                validate_connection(value)

    def test_code_point_limits_apply_to_trimmed_text(self):
        for key in (*LINK, "reason", "boundary"):
            maximum = 80 if key in LINK else 1200
            text = "🐬" * maximum
            with self.subTest(key=key):
                self.assertEqual(
                    validate_connection({**LINK, key: " " + text})[key], text
                )
                with self.assertRaises(ReaderError):
                    validate_connection({**LINK, key: text + "字"})


class LearningStoreTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "workspace.sqlite3"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE messages (
                id TEXT PRIMARY KEY, document TEXT NOT NULL, payload TEXT NOT NULL
            )""")
        self.store = LearningStore(self.path)

    def message(self, key, document="doc", **changes):
        item = dict(
            id=key,
            documentId=document,
            kind="question",
            status="done",
            instruction="我认为要有上界",
            quote="单调递增且有上界",
            teach=dict(lesson=key, stage="explain"),
            answer="为什么？",
        )
        item.update(changes)
        payload = json.dumps(item)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO messages VALUES (?,?,?)", (key, document, payload))
        return payload

    def test_manual_create_update_delete_and_reopen(self):
        self.assertEqual(self.store.view("doc"), dict(revision=0, edges=[]))
        self.store.change(
            "doc", dict(SAVE, source="伪造", student="伪造", stage="hint")
        )
        state = LearningStore(self.path).view("doc")
        self.assertEqual(state["revision"], 1)
        (edge,) = state["edges"]
        self.assertTrue(edge["id"])
        self.assertIsNotNone(datetime.fromisoformat(edge["created"]).tzinfo)
        self.assertEqual(
            edge,
            dict(
                LINK,
                reason="",
                boundary="",
                id=edge["id"],
                created=edge["created"],
                messageId="",
                source="",
                student="",
                stage="",
            ),
        )
        key = edge["id"]
        self.store.change("doc", dict(SAVE, revision=1, id=key, reason="  上确界  "))
        self.assertEqual(
            self.store.view("doc"),
            dict(revision=2, edges=[dict(edge, reason="上确界")]),
        )
        with self.assertRaises(ReaderError):
            self.store.change(
                "doc", dict(action="deleteConnection", id=key, revision=1)
            )
        self.store.change("doc", dict(action="deleteConnection", id=key, revision=2))
        self.assertEqual(
            LearningStore(self.path).view("doc"), dict(revision=3, edges=[])
        )
        with self.assertRaises(ReaderError):
            self.store.change("doc", SAVE)
        self.store.change("doc", dict(SAVE, revision=3))
        self.assertNotEqual(self.store.view("doc")["edges"][0]["id"], key)

    def test_origin_uses_the_original_teaching_turn_and_survives_edits(self):
        payload = self.message("job")
        MessageEdits(self.path).save(
            "doc", "job", dict(role="user", revision=0, text="用户修改后的文字")
        )
        self.store.change(
            "doc",
            dict(SAVE, messageId="job", student="改写", source="伪造", stage="hint"),
        )
        (edge,) = self.store.view("doc")["edges"]
        self.assertEqual(edge["student"], "我认为要有上界")
        self.assertEqual(edge["source"], "单调递增且有上界")
        self.assertEqual(edge["stage"], "explain")
        self.assertEqual(edge["messageId"], "job")
        self.assertNotIn("answer", edge)
        self.message("other")
        edit = dict(SAVE, revision=1, id=edge["id"], to="存在极限", created="假时间")
        with self.assertRaises(ReaderError):
            self.store.change("doc", dict(edit, messageId="other"))
        self.store.change("doc", edit)
        self.assertEqual(self.store.view("doc")["edges"], [dict(edge, to="存在极限")])
        self.store.change("doc", dict(edit, revision=2, action="deleteConnection"))
        with closing(sqlite3.connect(self.path)) as db:
            history = db.execute(
                """SELECT fields FROM learning_history
                   WHERE document=? AND id=? ORDER BY revision""",
                ("doc", edge["id"]),
            ).fetchall()
            saved = dict(LINK, reason="", boundary="", messageId="job")
            self.assertEqual(
                [json.loads(body) if body else None for (body,) in history],
                [saved, dict(saved, to="存在极限"), None],
            )
            (original,) = db.execute(
                "SELECT payload FROM messages WHERE id='job'"
            ).fetchone()
            self.assertEqual(original, payload)
            self.assertEqual(
                db.execute("SELECT body FROM message_edits").fetchone(),
                ("用户修改后的文字",),
            )

    def test_original_excerpts_are_limited_and_whole_document_quotes_can_be_empty(self):
        self.message("long", quote="引" * 5000, instruction="🐬" * 6000)
        self.message("whole", quote="", teach=dict(lesson="long", stage="transfer"))
        self.store.change("doc", dict(SAVE, messageId="long"))
        self.store.change(
            "doc", dict(SAVE, revision=1, messageId="whole", relation="保证")
        )
        long, whole = self.store.view("doc")["edges"]
        self.assertEqual(long["student"], "🐬" * 1199 + "…")
        self.assertEqual(long["source"], "引" * 239 + "…")
        self.assertEqual(whole["source"], "")
        self.assertEqual(whole["stage"], "transfer")

    def test_missing_cross_document_and_invalid_teaching_turns(self):
        self.message("elsewhere", document="other", documentId="doc")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO messages VALUES ('bad', 'doc', '{')")
        keys = ["absent", "elsewhere", "bad"]
        for i, changes in enumerate(
            (
                dict(documentId="other"),
                dict(id="renamed"),
                dict(status="running"),
                dict(kind="act"),
                dict(teach=None),
                dict(teach=[]),
                dict(teach={}),
                dict(teach={"stage": "hint"}),
                dict(teach=dict(lesson="x", stage="invalid")),
                dict(teach=dict(lesson="", stage="explain")),
                dict(instruction=" "),
                dict(instruction=None),
                dict(quote=[]),
            )
        ):
            key = str(i)
            self.message(key, **changes)
            keys.append(key)
        for key in keys:
            with self.subTest(key=key), self.assertRaises(ReaderError):
                self.store.change("doc", dict(SAVE, messageId=key))
        self.assertEqual(self.store.view("doc"), dict(revision=0, edges=[]))

    def test_document_scope_and_duplicate_triples(self):
        self.store.change("doc", SAVE)
        self.store.change("other", SAVE)
        a = self.store.view("doc")
        b = self.store.view("other")
        self.assertNotEqual(a, b)
        for action in ("saveConnection", "deleteConnection"):
            with self.assertRaises(ReaderError):
                self.store.change(
                    "doc", dict(SAVE, action=action, revision=1, id=b["edges"][0]["id"])
                )
        with self.assertRaises(ReaderError):
            self.store.change(
                "doc", dict(SAVE, revision=1, to=" 收敛 ", reason="另一个理由")
            )
        self.assertEqual(self.store.view("doc"), a)
        self.assertEqual(self.store.view("other"), b)
        self.store.change("doc", dict(SAVE, revision=1, relation="保证"))
        state = self.store.view("doc")
        with self.assertRaises(ReaderError):
            self.store.change("doc", dict(SAVE, revision=2, id=state["edges"][1]["id"]))
        self.assertEqual(self.store.view("doc"), state)

    def test_malformed_changes_are_atomic(self):
        for raw in (
            None,
            [],
            {},
            {"action": "saveConnection", "revision": 0, "id": ""},
            dict(SAVE, action="deleteConnection"),
            dict(SAVE, action="other"),
            dict(SAVE, revision=True),
            dict(SAVE, revision=False),
            dict(SAVE, revision=-1),
            dict(SAVE, revision="0"),
            dict(SAVE, revision=0.0),
            dict(SAVE, id=1),
            dict(SAVE, id="unknown"),
            dict(SAVE, id="\ud800"),
            dict(SAVE, documentId="other"),
            dict(SAVE, messageId=None),
            dict(SAVE, to=""),
            dict(SAVE, reason=42),
        ):
            with self.subTest(raw=raw), self.assertRaises(ReaderError):
                self.store.change("doc", raw)
        self.assertEqual(self.store.view("doc"), dict(revision=0, edges=[]))

    def test_history_write_failure_rolls_back_the_edge(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TRIGGER reject_history BEFORE INSERT ON learning_history
                          BEGIN SELECT RAISE(ABORT, 'history unavailable'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.change("doc", SAVE)
        self.assertEqual(self.store.view("doc"), dict(revision=0, edges=[]))

    def test_concurrent_writers_cannot_both_commit_the_same_revision(self):
        start = Barrier(6)

        def save(i):
            store = LearningStore(self.path)
            start.wait(timeout=10)
            try:
                store.change("doc", dict(SAVE, relation=str(i)))
            except ReaderError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sum(pool.map(save, range(6))), 1)
        state = self.store.view("doc")
        self.assertEqual(state["revision"], 1)
        self.assertEqual(len(state["edges"]), 1)


if __name__ == "__main__":
    unittest.main()
