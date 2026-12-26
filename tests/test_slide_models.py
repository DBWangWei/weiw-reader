"""Per-document slide model selection, with both model transports stubbed."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from document import html_data, packed
from errors import ReaderError
from reader import Reader
from tests.test_reader import send

FLASH = "deepseek-flash"
PRO = "deepseek-v4-pro"
KEY = "sk-fake-slide-test-only"


class SlideModelCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.source = self.home / "slides.json"
        blocks = {"a": dict(page=1, label="讲稿", group="speech", text="ABC")}
        self.source.write_text(packed(blocks), encoding="utf-8")
        self.env = self.mock(
            patch("deepseek_client.os", environ={"DEEPSEEK_API_KEY": KEY})
        ).environ
        self.codex = self.mock(
            patch("codex_client.run_codex", return_value={"answer": "Codex reply"})
        )
        self.deepseek = self.mock(
            patch("deepseek_client.complete", return_value={"answer": "Flash reply"})
        )
        self.reader = self.open_reader(self.source)

    def mock(self, context):
        obj = context.start()
        self.addCleanup(context.stop)
        return obj

    def open_reader(self, path):
        reader = Reader(path, self.home)
        self.addCleanup(reader.close)
        return reader

    def choose(self, model, **extra):
        return self.reader.action(dict(action="setModel", model=model, **extra))


class SlideModels(SlideModelCase):
    def test_choice_is_per_document_and_only_id_is_saved(self):
        initial = self.reader.view()
        self.assertEqual(initial["model"], FLASH)
        self.assertEqual(
            [m["label"] for m in initial["models"]],
            ["Codex", "DeepSeek Flash", "DeepSeek V4 Pro"],
        )
        self.choose(PRO, modelLabel="untrusted", apiKey=KEY)
        state = self.reader.view(str(initial["serial"]))
        self.assertEqual(state["modelLabel"], "DeepSeek V4 Pro")
        self.assertEqual(state["version"], 0)
        self.assertEqual(self.reader.model_file.read_text(encoding="ascii"), PRO)
        self.reader.close()
        reader = self.open_reader(self.source)
        self.assertEqual(reader.view()["model"], PRO)
        copy = self.home / "copy.json"
        copy.write_bytes(self.source.read_bytes())
        self.assertEqual(self.open_reader(copy).view()["model"], FLASH)
        html = reader.document(dict(reader.view(), token=reader.token))
        self.assertNotIn(KEY.encode(), html)
        offline = reader.output.read_text(encoding="utf-8")
        self.assertEqual(
            html_data(offline, "localSnapshot")["localSnapshot"],
            {"version": 0, "blocks": {}},
        )
        self.assertNotIn(PRO, offline)
        for path in self.home.rglob("*"):
            if path.is_file():
                self.assertNotIn(KEY.encode(), path.read_bytes())

    def test_no_key_defaults_to_codex_and_explicit_choice_survives_new_key(self):
        self.reader.close()
        self.env.clear()
        self.reader = self.open_reader(self.source)
        self.assertEqual(self.reader.view()["model"], "codex")
        self.choose("codex")
        self.reader.close()
        self.env["DEEPSEEK_API_KEY"] = KEY
        self.assertEqual(self.open_reader(self.source).view()["model"], "codex")

    def test_legacy_send_cannot_silently_use_flash(self):
        with self.assertRaisesRegex(ReaderError, "模型"):
            self.reader.action(send("legacy", "Question"))
        self.codex.assert_not_called()
        self.deepseek.assert_not_called()

    def test_legacy_answer_keeps_codex_attribution_after_switch(self):
        self.choose("codex")
        _, request = self.reader.prepare(send("legacy", "Original"), self.reader.view())
        self.reader.journal.record(0, "question", request, "Legacy reply", {})
        self.choose(FLASH)
        self.reader.action(send("new", "Question", model=FLASH))
        self.reader.close()
        self.assertNotIn("Legacy reply", self.deepseek.call_args.args[1])
        self.reader = self.open_reader(self.source)
        result = self.reader.action(
            dict(
                action="replace",
                base=0,
                job="local",
                answerRef=dict(index=0, start=0, end=6),
                selectedAnswer="Legacy",
            )
        )
        self.assertEqual(result["chat"][-1]["request"]["model"], "codex")
        self.assertEqual(result["history"][-1]["request"]["modelLabel"], "Codex")
        self.codex.assert_not_called()
        self.deepseek.assert_called_once()

    def test_missing_key_preserves_choice_and_blocks_sends(self):
        self.choose(FLASH)
        self.reader.close()
        self.env.clear()
        self.reader = self.open_reader(self.source)
        state = self.reader.view()
        self.assertEqual(state["model"], FLASH)
        self.assertEqual(
            [m["available"] for m in state["models"]], [True, False, False]
        )
        with self.assertRaisesRegex(ReaderError, "DEEPSEEK_API_KEY"):
            self.choose(PRO)
        with self.assertRaisesRegex(ReaderError, "DEEPSEEK_API_KEY"):
            self.reader.action(send("blocked", model=FLASH))
        self.assertEqual(self.choose("codex")["model"], "codex")
        self.codex.assert_not_called()
        self.deepseek.assert_not_called()

    def test_stale_unknown_and_failed_changes_do_not_dispatch(self):
        state = self.choose(PRO)
        with self.assertRaises(ReaderError):
            self.choose(FLASH, previousModel="codex")
        for invalid in ("unknown", None, [], KEY):
            with self.assertRaises(ReaderError):
                self.choose(invalid)
            with self.assertRaises(ReaderError):
                self.reader.action(send("unknown", model=invalid))
        for options in ({}, {"model": "codex"}, {"model": FLASH}):
            with self.assertRaisesRegex(ReaderError, "模型"):
                self.reader.action(send("stale", **options))
        with patch("reader.atomic_write", side_effect=OSError):
            with self.assertRaises(ReaderError):
                self.choose(FLASH)
        self.assertEqual(self.reader.view(), state)
        self.assertEqual(self.reader.model_file.read_text(encoding="ascii"), PRO)
        self.codex.assert_not_called()
        self.deepseek.assert_not_called()

    def test_invalid_saved_choice_requires_reselection(self):
        self.reader.close()
        self.reader.model_file.write_text(KEY, encoding="ascii")
        self.reader = self.open_reader(self.source)
        self.assertNotIn(KEY, packed(self.reader.view()))
        with self.assertRaises(ReaderError):
            self.reader.action(send("blocked", "问题"))
        self.assertEqual(self.choose("codex")["model"], "codex")
        self.codex.assert_not_called()

    def test_local_replacement_keeps_source_model_without_needing_a_key(self):
        self.choose(FLASH)
        self.reader.action(send("ask", "Alternative?", model=FLASH))
        self.reader.close()
        self.env.clear()
        self.reader = self.open_reader(self.source)
        self.choose("codex")
        result = self.reader.action(
            dict(
                action="replace",
                base=0,
                job="replace",
                answerRef=dict(index=0, start=0, end=5),
                selectedAnswer="Flash",
            )
        )
        self.assertEqual(result["blocks"]["a"], "Flash")
        self.assertEqual(result["chat"][-1]["request"]["model"], FLASH)
        self.codex.assert_not_called()
        self.deepseek.assert_called_once()

    def test_queued_jobs_keep_their_model_and_history_after_switching(self):
        def queue(body):
            with patch.object(self.reader.pool, "submit") as submit:
                self.reader.action(body)
                worker, *args = submit.call_args.args
                return lambda: worker(*args)

        self.choose("codex")
        queue(send("legacy", "Codex question"))()
        self.choose(FLASH)
        finish = queue(send("flash", "Follow up", model=FLASH, modelLabel="spoof"))
        state = self.choose(PRO)
        self.assertEqual(state["jobs"][0]["request"]["modelLabel"], "DeepSeek Flash")
        finish()
        self.assertEqual(self.deepseek.call_args.args[0], FLASH)
        self.assertNotIn("Codex reply", self.deepseek.call_args.args[1])
        self.deepseek.return_value = dict(
            answer="Done", edits=[dict(id="a", text="DEF")]
        )
        queue(send("pro", model=PRO))()
        self.assertEqual(self.deepseek.call_args.args[0], PRO)
        self.assertNotIn("Flash reply", self.deepseek.call_args.args[1])
        self.assertEqual(self.codex.call_count, 1)
        self.reader.close()
        state = self.open_reader(self.source).view()
        self.assertEqual(
            [c["request"]["modelLabel"] for c in state["chat"]],
            ["Codex", "DeepSeek Flash", "DeepSeek V4 Pro"],
        )
        self.assertEqual(state["history"][-1]["request"]["model"], PRO)
        self.assertEqual(state["blocks"]["a"], "DEF")
