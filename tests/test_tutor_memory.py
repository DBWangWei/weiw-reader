"""An approval belongs to one version of one edge, independent of open tabs."""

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
from learning_store import LearningStore
from tutor_memory import TutorMemory

LINK = {"from": "二分查找", "relation": "依赖", "to": "单调性"}
TRANSFER = "在有序数组上找最小可行值，判定条件从假变真，如何缩小范围？"


class TutorMemoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "workspace.sqlite3"
        self.graph = LearningStore(self.path)
        self.memory = TutorMemory(self.path)

    def save(self, document="notes", **fields):
        raw = dict(
            LINK,
            action="saveConnection",
            id="",
            revision=self.graph.view(document)["revision"],
        )
        raw.update(fields)
        self.graph.change(document, raw)
        return next(
            edge["id"]
            for edge in self.graph.view(document)["edges"]
            if all(edge[k] == raw[k] for k in LINK)
        )

    def approve(self, document, edge, **extras):
        raw = dict(
            action="rememberEdge",
            revision=self.memory.view()["revision"],
            graphRevision=self.graph.view(document)["revision"],
            edgeId=edge,
        )
        self.memory.change(document, dict(raw, **extras))
        return next(i for i in self.memory.view()["items"] if i["edgeId"] == edge)

    def test_explicit_approval_survives_reopen_and_never_includes_chat(self):
        original = dict(
            id="private-job",
            documentId="notes",
            status="done",
            instruction="Private student explanation",
            quote="/private/source.txt",
            answer="Private answer",
            teach=dict(lesson="lesson", stage="explain"),
        )
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE messages (id TEXT, document TEXT, payload TEXT)")
            db.execute(
                "INSERT INTO messages VALUES ('private-job','notes',?)",
                (json.dumps(original),),
            )
        key = self.save(
            messageId=original["id"], reason="可以舍弃一半区间", boundary="判定条件固定"
        )
        self.save("elsewhere")
        self.assertEqual(self.memory.view(), dict(revision=0, items=[]))
        self.assertEqual(self.memory.recall(TRANSFER), [])

        item = self.approve(
            "notes", key, reason="forged", student="forged", created="forged"
        )
        self.assertTrue(item["id"])
        self.assertIsNotNone(datetime.fromisoformat(item["created"]).tzinfo)
        self.assertEqual(
            item,
            dict(
                LINK,
                id=item["id"],
                documentId="notes",
                edgeId=key,
                created=item["created"],
                reason="可以舍弃一半区间",
                boundary="判定条件固定",
            ),
        )
        reopened = TutorMemory(self.path)
        self.assertEqual(reopened.view(), dict(revision=1, items=[item]))
        self.assertEqual(reopened.recall(TRANSFER), [item])
        self.assertEqual(reopened.recall("Private student explanation"), [])

    def test_only_the_exact_edge_is_revoked_even_if_restored_before_recall(self):
        edge = self.save()
        first = self.approve("notes", edge)
        other = self.approve("other", self.save("other"))
        unrelated = self.save(to="区间折半")
        self.save(id=unrelated, to="区间折半", reason="unrelated change")
        self.assertEqual(self.memory.view(), dict(revision=2, items=[other, first]))

        self.save(id=edge, boundary="新的限制")
        self.save(id=edge)  # Restore the original before any view or recall.
        memory = TutorMemory(self.path)
        self.assertEqual(memory.view(), dict(revision=3, items=[other]))
        self.assertEqual(memory.recall(TRANSFER), [other])
        with self.assertRaises(ReaderError):
            memory.change("other", dict(action="clearMemories", revision=2))
        with self.assertRaises(ReaderError):
            self.approve("notes", edge, graphRevision=3)

        renewed = self.approve("notes", edge)
        self.assertNotEqual(renewed["id"], first["id"])
        self.assertEqual(memory.recall(TRANSFER), [renewed, other])
        self.graph.change("notes", dict(action="deleteConnection", id=edge, revision=5))
        self.save()  # Same wording, different edge, no approval.
        self.assertEqual(memory.view(), dict(revision=5, items=[other]))
        self.assertEqual(memory.recall(TRANSFER), [other])

    def test_graph_write_rollback_restores_approval_and_revision(self):
        edge = self.save()
        item = self.approve("notes", edge)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TRIGGER fail_history BEFORE INSERT ON learning_history
                BEGIN SELECT RAISE(ABORT, 'failed'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.save(id=edge, reason="not committed")
        self.assertEqual(self.memory.view(), dict(revision=1, items=[item]))

    def test_global_forget_and_clear_leave_local_graphs_intact(self):
        first = self.approve("notes", self.save())
        other = self.approve("other", self.save("other"))
        for doc in ("one", "two"):
            self.approve(doc, self.save(doc))
        graphs = {d: self.graph.view(d) for d in ("notes", "other", "one", "two")}
        forget = dict(action="forgetMemory", id=first["id"], revision=4)
        self.memory.change("other", forget)
        self.assertNotIn(first, self.memory.recall(TRANSFER, 10))
        self.assertIn(other, self.memory.view()["items"])
        for raw in (
            dict(forget, id=other["id"]),
            dict(forget, revision=5),
            dict(action="clearMemories", revision=4),
        ):
            with self.assertRaises(ReaderError):
                self.memory.change("other", raw)
        self.memory.change("another", dict(action="clearMemories", revision=5))
        reopened = TutorMemory(self.path)
        self.assertEqual(reopened.view(), dict(revision=6, items=[]))
        self.assertEqual(reopened.recall(TRANSFER), [])
        for document, graph in graphs.items():
            self.assertEqual(self.graph.view(document), graph)

    def test_invalid_stale_duplicate_and_cross_document_requests_are_atomic(self):
        key = self.save()
        other = self.save("other")
        raw = dict(action="rememberEdge", revision=0, edgeId=key, graphRevision=1)
        for request in (
            None,
            [],
            {},
            dict(raw, action="remember"),
            dict(raw, documentId="other"),
            dict(raw, edgeId=other),
            dict(raw, edgeId="missing"),
            dict(raw, edgeId=""),
            dict(raw, edgeId="\ud800"),
            dict(raw, edgeId=42),
            dict(raw, graphRevision=0),
            dict(raw, graphRevision=True),
            dict(raw, graphRevision="1"),
            dict(raw, graphRevision=None),
            dict(raw, revision=True),
            dict(raw, revision=-1),
            dict(raw, revision=1),
            dict(raw, revision=0.0),
            dict(action="forgetMemory", revision=0, id=None),
            dict(action="clearMemories", revision=False),
        ):
            with self.subTest(raw=request), self.assertRaises(ReaderError):
                self.memory.change("notes", request)
        self.assertEqual(self.memory.view(), dict(revision=0, items=[]))
        self.memory.change("notes", raw)
        approved = self.memory.view()
        with self.assertRaises(ReaderError):
            self.memory.change("notes", dict(raw, revision=1))
        self.assertEqual(self.memory.view(), approved)

    def test_two_documents_cannot_both_write_at_same_memory_revision(self):
        documents = ("a", "b")
        keys = {doc: self.save(doc) for doc in documents}
        start = Barrier(2)

        def approve(document):
            memory = TutorMemory(self.path)
            start.wait(timeout=10)
            try:
                memory.change(
                    document,
                    dict(
                        action="rememberEdge",
                        revision=0,
                        edgeId=keys[document],
                        graphRevision=1,
                    ),
                )
            except ReaderError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(approve, documents)), 1)
        state = self.memory.view()
        self.assertEqual(state["revision"], 1)
        self.assertEqual(len(state["items"]), 1)

    def test_transfer_and_rejection_of_weak_or_unrelated_overlap(self):
        item = self.approve(
            "notes", self.save(reason="有序数组上的查找", boundary="条件成立")
        )
        for query in (
            TRANSFER,
            "在有序数组中找最大可行解",
            "判定函数为什么必须单调？",
            "二分搜索",
            "BINARY SEARCH",
            "Explain monotonicity.",
            "Find the smallest feasible value in a sorted array.",
            "Find the first true when a predicate switches from false to true.",
        ):
            with self.subTest(query=query):
                self.assertEqual(self.memory.recall(query), [item])
        for query in (
            "",
            "？",
            "二分图最大匹配",
            "归并两个有序数组",
            "讲讲光合作用",
            "依赖哪个条件成立？",
            "Did the flag change from false to true?",
            "Explain binary trees",
            "How do I search a linked list?",
        ):
            with self.subTest(query=query):
                self.assertEqual(self.memory.recall(query), [])

    def test_other_topics_and_english_edges(self):
        fluid = self.approve(
            "physics",
            self.save(
                "physics", **{"from": "流体压强", "relation": "取决于", "to": "深度"}
            ),
        )
        algebra = self.approve(
            "math",
            self.save(
                "math",
                **{
                    "from": "Linear independence",
                    "relation": "requires",
                    "to": "nonzero vectors",
                },
            ),
        )
        search = self.approve(
            "other",
            self.save(
                "other",
                **{
                    "from": "Binary search",
                    "relation": "requires",
                    "to": "monotone predicate",
                },
            ),
        )
        self.assertEqual(self.memory.recall("流体压强如何计算？"), [fluid])
        self.assertEqual(self.memory.recall("如何测量深度？"), [fluid])
        self.assertEqual(
            self.memory.recall("How do I prove LINEAR INDEPENDENCE?"), [algebra]
        )
        self.assertEqual(self.memory.recall("How do linear equations work?"), [])
        self.assertEqual(self.memory.recall(TRANSFER), [search])

    def test_concept_ranking_limits_and_excerpts_do_not_change_stored_text(self):
        both = self.approve(
            "notes", self.save(reason="理" * 1200, boundary="界" * 1200)
        )
        for doc in ("a", "b", "c"):
            self.approve(doc, self.save(doc, to="不变量"))
        recalled = self.memory.recall("二分查找和单调性")
        self.assertEqual([i["documentId"] for i in recalled], ["notes", "c", "b"])
        self.assertEqual(
            recalled[0], dict(both, reason="理" * 239 + "…", boundary="界" * 239 + "…")
        )
        self.assertEqual(self.memory.recall("二分查找和单调性", limit=1), recalled[:1])
        self.assertEqual(self.memory.recall("二分查找", limit=0), [])
        self.assertIn(both, self.memory.view()["items"])
        for text, limit in ((None, 3), ("二分查找", -1), ("二分查找", True)):
            with self.assertRaises(ReaderError):
                self.memory.recall(text, limit=limit)


if __name__ == "__main__":
    unittest.main()
