"""Editable prompt fragments. Template text is never executed or interpolated."""

import hashlib
from contextlib import contextmanager

from document import ROOT, atomic_write, clean_text, packed
from errors import ReaderError
from file_lock import exclusive_lock

MODES = {
    "common": "通用规则",
    "question": "问答",
    "revision": "修订",
    "followup": "引用回答时的补充规则",
    "preferences": "应用已保存的偏好",
    "preference_extraction": "提取新偏好",
}
DEFAULTS = ROOT / "prompts"


class Templates:
    def __init__(self, directory, *, workspace=False):
        if directory.resolve() == DEFAULTS.resolve():
            raise ReaderError("数据目录不能是仓库根目录。请指定单独的 --data-dir。")
        self.workspace = workspace
        self.modes = (
            dict(
                MODES,
                question="Ask · 提问",
                teach="教 Agent · 讲解与追问",
                retell="教 Agent · 反讲与点评",
                observer="教 Agent · 下课评价",
                action="Act · 选择操作",
                media="音视频 · 时间与批注",
                algorithm="算法演示 · 快速排序",
                program="独立 HTML 程序",
                revision="Act · 正文修订补充",
            )
            if workspace
            else MODES
        )
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _locked(self):
        with (self.directory / ".lock").open("a+b") as f, exclusive_lock(f):
            yield

    def _filename(self, name):
        if name not in self.modes:
            raise ReaderError("未知的提示词模式。")
        prefix = (
            "workspace_"
            if self.workspace
            and name
            in (
                "common",
                "revision",
                "action",
                "media",
                "algorithm",
                "program",
                "teach",
                "retell",
                "observer",
            )
            else ""
        )
        return prefix + name + ".md"

    def _entry(self, name):
        filename = self._filename(name)
        override = self.directory / filename
        try:
            default = (DEFAULTS / filename).read_text(encoding="utf-8")
            custom = override.is_file()
            text = override.read_text(encoding="utf-8") if custom else default
            clean_text(text, 12000)
        except (OSError, ValueError) as exc:
            raise ReaderError(f"无法读取 {filename}。请检查编码、内容和长度。") from exc
        rev = hashlib.sha256(packed([default, custom, text]).encode()).hexdigest()
        return dict(
            name=name,
            label=self.modes[name],
            text=text,
            default=default,
            custom=custom,
            rev=rev,
        )

    def entries(self):
        with self._locked():
            return [self._entry(n) for n in self.modes]

    def edit(self, req):
        name = req.get("name")
        with self._locked():
            current = self._entry(name)
            if req.get("rev") != current["rev"]:
                raise ReaderError("该模板已在别处更改，请复制草稿后刷新。")
            path = self.directory / self._filename(name)
            if req.get("reset") is True:
                path.unlink(missing_ok=True)
            else:
                try:
                    text = clean_text(req.get("text"), 12000)
                except ValueError as exc:
                    raise ReaderError("请填写 1 至 12,000 字的提示词。") from exc
                atomic_write(path, text.encode("utf-8"))
            return self._entry(name)

    def capture(self, kind, followup, learn):
        names = ["common", "action", "revision"] if kind == "act" else ["common", kind]
        if followup:
            names.append("followup")
        names.append("preferences")
        if learn:
            names.append("preference_extraction")
        with self._locked():
            items = [self._entry(n) for n in names]
        return "\n\n".join(i["text"].strip() for i in items), {
            i["name"]: i["rev"] for i in items
        }
