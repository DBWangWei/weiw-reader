"""Stable file identities, per-document versions and write-through recovery copies."""

import codecs
import hashlib
import json
import os
import re
import sqlite3
import stat
import tempfile
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

from document import atomic_write
from errors import ReaderError
from file_lock import acquire_lock
from pdf_reflow import extract_pages, page_spans, reflow_pdf

FORMATS = {
    ".md": "markdown",
    ".markdown": "markdown",
    ".html": "html",
    ".htm": "html",
    ".txt": "text",
    ".srt": "text",
    ".pdf": "pdf",
}
_CONFLICT = "文件已在工作台外改变，未覆盖。请保留草稿并重新打开文件。"


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _read(path):
    # Atomic replacement would detach other hard links or overwrite a symlink.
    stat_result = path.lstat()
    if not stat.S_ISREG(stat_result.st_mode) or stat_result.st_nlink > 1:
        raise ReaderError("请使用普通文件，不能直接编辑链接、文件夹或特殊文件。")
    with path.open("rb") as stream:
        if not os.path.samestat(stat_result, os.fstat(stream.fileno())):
            raise ReaderError(_CONFLICT)
        return stream.read()


def _normalized(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _decode(raw):
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError as exc:
        raise ReaderError("请先将文件另存为 UTF-8 编码。") from exc
    if "\0" in text:
        raise ReaderError("检测到二进制内容，请使用 UTF-8 文本文件。")
    return _normalized(text)


def _encode(text, original, span):
    # Browser textareas always use LF. Keep the file's existing line terminators
    # in order, using its dominant convention for new lines.
    endings = re.findall(rb"\r\n|\r|\n", original)
    if endings and set(endings) != {b"\n"}:
        default = max(dict.fromkeys(endings), key=endings.count)
        if span is not None:
            # In a mixed-ending file, inserting/removing lines in one selection
            # must not change the original line terminators in the suffix.
            first = text.count("\n", 0, span["start"])
            last = text.count("\n", 0, span["start"] + span["length"])
            delta = text.count("\n") - len(endings)
            if delta > 0:
                endings[first:first] = [default] * delta
            elif delta < 0:
                del endings[last : last - delta]
        previous = iter(endings)
        raw = re.sub(b"\n", lambda _: next(previous, default), text.encode("utf-8"))
    else:
        raw = text.encode("utf-8")
    return codecs.BOM_UTF8 + raw if original.startswith(codecs.BOM_UTF8) else raw


def _check_span(span, before, after):
    if span is None:
        return
    if isinstance(span, dict) and set(span) == {"start", "end", "length"}:
        a, b, size = span["start"], span["end"], span["length"]
        if (
            all(type(x) is int for x in (a, b, size))
            and 0 <= a <= b <= len(before)
            and 0 <= size <= len(after)
            and len(after) == len(before) - (b - a) + size
            and before[:a] == after[:a]
            and before[b:] == after[a + size :]
        ):
            return
    raise ReaderError("实际改动超出声明的范围，未保存。")


class StoredFile:
    """One workspace lease. Callers serialize operations across request threads."""

    def __init__(self, path: Path, data_dir: Path):
        self._lease = None
        try:
            path = Path(path).expanduser()
            if path.is_symlink():
                raise ReaderError("请选择原文件，不支持编辑符号链接。")
            self.path = path.resolve(strict=True)
            self.name = self.path.name
            self.format = FORMATS.get(self.path.suffix.lower())
            if not self.format:
                raise ReaderError("请打开 Markdown、HTML、TXT、SRT 或 PDF 文件。")
            self.doc_id = _digest(os.fsencode(os.path.normcase(self.path)))[:32]
            self.directory = data_dir / "files" / self.doc_id
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._lease = (self.directory / "reader.lock").open("a+b")
            try:
                acquire_lock(self._lease, blocking=False)
            except BlockingIOError as exc:
                raise ReaderError("文件已在另一个工作台打开。") from exc
            self._load()
        except (OSError, sqlite3.Error) as exc:
            self.close()
            raise ReaderError(
                "无法打开源文件或历史记录，请检查文件位置与权限。"
            ) from exc
        except Exception:
            self.close()
            raise

    def close(self):
        if self._lease is not None:
            self._lease.close()
            self._lease = None

    @contextmanager
    def _transaction(self):
        if self._lease is None:
            raise ReaderError("文件已关闭，请重新打开。")
        try:
            with closing(sqlite3.connect(self.directory / "history.sqlite3")) as db, db:
                db.row_factory = sqlite3.Row
                yield db
        except sqlite3.Error as exc:
            raise ReaderError("无法读写历史记录，请检查数据目录或磁盘空间。") from exc

    def _pdf_path(self, index):
        suffix = "" if index == 1 else f"-{index}"
        return self.path.with_name(f"{self.path.stem}.revised{suffix}.pdf")

    def _load(self):
        source = _read(self.path)
        self._source_hash = _digest(source)
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS versions (
                version INTEGER PRIMARY KEY, kind TEXT, time TEXT, text TEXT,
                source_hash TEXT, output_number INTEGER, output_hash TEXT,
                span TEXT, saved INTEGER NOT NULL)""")
            last = db.execute(
                "SELECT * FROM versions ORDER BY version DESC LIMIT 1"
            ).fetchone()
            if last and not last["saved"]:
                self._recover(db, last)
                last = db.execute(
                    "SELECT * FROM versions ORDER BY version DESC LIMIT 1"
                ).fetchone()
            self._number = 0
            self.pdf_spans = []
            self.output = self.path
            self._output_hash = self._source_hash
            if self.format == "pdf":
                self._number = last["output_number"] if last else 1
                self._output_hash = last["output_hash"] if last else None
                self.output = self._pdf_path(self._number)
                if not last or last["source_hash"] != self._source_hash:
                    self._output_hash = None
                if self._output_hash is None:
                    while os.path.lexists(self.output):
                        self._number += 1
                        self.output = self._pdf_path(self._number)
                    pages = extract_pages(source)
                else:
                    saved = _read(self.output) if self.output.exists() else None
                    if not saved or _digest(saved) != self._output_hash:
                        raise ReaderError(
                            "已重排的 PDF 在外部被移动或修改。请恢复该副本或另行打开。"
                        )
                    pages = extract_pages(saved)
            if last and last["source_hash"] == self._source_hash:
                self.version = last["version"]
                self.text = last["text"]
                if self.format == "pdf":
                    self.pdf_spans = page_spans(self.text, pages)
                return
            if self.format == "pdf":
                self.text = "\n\n".join(pages)
                self.pdf_spans = page_spans(self.text, pages)
            else:
                self.text = _decode(source)
            self.version = last["version"] + 1 if last else 0
            self._record(
                db,
                self.version,
                self.text,
                "external" if last else "initial",
                self._source_hash,
                self._output_hash,
                None,
                saved=True,
            )

    def _recover(self, db, pending):
        """Recover a crash between the SQLite intent, disk swap and final checkpoint."""
        destination = (
            self._pdf_path(pending["output_number"])
            if self.format == "pdf"
            else self.path
        )
        if (
            destination.exists()
            and _digest(_read(destination)) == pending["output_hash"]
        ):
            db.execute(
                "UPDATE versions SET saved=1 WHERE version=?", (pending["version"],)
            )
        else:
            # Keep a draft even when a third-party editor has since changed disk.
            recovery = self.directory / (
                "unsaved-" + _digest(pending["text"].encode())[:16] + ".txt"
            )
            atomic_write(recovery, pending["text"].encode())
            db.execute("DELETE FROM versions WHERE version=?", (pending["version"],))

    def _record(
        self, db, version, text, kind, source_hash, output_hash, span, *, saved
    ):
        db.execute(
            "INSERT INTO versions VALUES (?,?,?,?,?,?,?,?,?)",
            (
                version,
                kind,
                datetime.now().astimezone().isoformat(timespec="milliseconds"),
                text,
                source_hash,
                self._number,
                output_hash,
                json.dumps(span),
                int(saved),
            ),
        )

    def history(self):
        with self._transaction() as db:
            return [
                dict(row, span=json.loads(row["span"]))
                for row in db.execute(
                    "SELECT version,kind,time,span FROM versions WHERE saved=1 ORDER BY version"
                )
            ]

    def at(self, version):
        if type(version) is not int or not 0 <= version <= self.version:
            raise ReaderError("找不到该版本。")
        with self._transaction() as db:
            row = db.execute(
                "SELECT text FROM versions WHERE version=? AND saved=1", (version,)
            ).fetchone()
            if row is None:
                raise ReaderError("找不到该版本。")
            return row["text"]

    def _check_disk(self):
        if self.path.resolve(strict=True) != self.path:
            raise ReaderError(_CONFLICT)
        source = _read(self.path)
        if _digest(source) != self._source_hash:
            raise ReaderError(_CONFLICT)
        if self.output == self.path:
            return source
        if self._output_hash is None:
            if os.path.lexists(self.output):
                raise ReaderError(_CONFLICT)
            return source
        current = _read(self.output)
        if _digest(current) != self._output_hash:
            raise ReaderError(_CONFLICT)
        return current

    @property
    def pdf_revised(self):
        return self.format == "pdf" and self._output_hash is not None

    def pdf_bytes(self, original):
        """Only serve verified bytes from an already opened PDF, never a client path."""
        if self.format != "pdf" or self._lease is None:
            raise ReaderError("请先打开 PDF。")
        try:
            if original:
                data = _read(self.path)
                if _digest(data) != self._source_hash:
                    raise ReaderError(_CONFLICT)
                return data
            return self._check_disk()
        except OSError as exc:
            raise ReaderError("无法读取 PDF，请重新打开文件。") from exc

    def _swap(self, encoded):
        mode = None
        if self._output_hash is not None:
            mode = stat.S_IMODE(self.output.lstat().st_mode) & 0o777
            if not mode & 0o222 or not os.access(self.output, os.W_OK):
                raise ReaderError("文件为只读，未保存。")
        stream = tempfile.NamedTemporaryFile(
            dir=self.output.parent, prefix=".weiw-reader-", delete=False
        )
        tmp = Path(stream.name)
        try:
            with stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            if mode is not None:
                tmp.chmod(mode)
            self._check_disk()
            if mode is not None:
                os.replace(tmp, self.output)
            elif os.name == "nt":
                os.rename(tmp, self.output)  # Fails if destination already exists.
            else:
                os.link(tmp, self.output)  # Atomic no-clobber for a new PDF.
        finally:
            tmp.unlink(missing_ok=True)

    def commit(self, base, text, kind, *, span=None):
        if self._lease is None:
            raise ReaderError("文件已关闭，请重新打开。")
        if type(base) is not int or base != self.version:
            raise ReaderError("当前版本已改变，请重新核对后再保存。")
        if not isinstance(text, str) or "\0" in text or not isinstance(kind, str):
            raise ReaderError("无效的修改内容。")
        if self.format == "pdf" and not self.text.strip():
            raise ReaderError("此 PDF 没有可提取的文字，仅可阅读。")
        text = _normalized(text)
        _check_span(span, self.text, text)
        try:
            previous = self._check_disk()
            if text == self.text:
                return self.version
            spans = []
            encoded = (
                reflow_pdf(text, spans=spans)
                if self.format == "pdf"
                else _encode(text, previous, span)
            )
            output_hash = _digest(encoded)
            source_hash = self._source_hash if self.format == "pdf" else output_hash
            version = self.version + 1
            backups = self.directory / "backups"
            backups.mkdir(exist_ok=True, mode=0o700)
            atomic_write(backups / f"v{self.version:08d}{self.output.suffix}", previous)
            with self._transaction() as db:
                self._record(
                    db, version, text, kind, source_hash, output_hash, span, saved=False
                )
            try:
                self._swap(encoded)
            except Exception:
                with self._transaction() as db:
                    db.execute("DELETE FROM versions WHERE saved=0")
                raise
            try:
                with self._transaction() as db:
                    db.execute(
                        "UPDATE versions SET saved=1 WHERE version=?", (version,)
                    )
            except ReaderError as exc:
                self.close()
                raise ReaderError(
                    "已写入文件，但未能确认历史版本。请重新打开以恢复。"
                ) from exc
            self._source_hash, self._output_hash = source_hash, output_hash
            self.pdf_spans = spans
            self.version, self.text = version, text
            return version
        except (OSError, UnicodeError) as exc:
            raise ReaderError(
                "无法保存文件或恢复副本，请检查外部修改、文件权限与磁盘空间。"
            ) from exc
