"""Refresh the permission examples and bundled HTML catalogs in docs/canvas-api.md."""

import argparse
from types import SimpleNamespace

from algorithm_canvas import AlgorithmDocument
from document import ROOT
from file_store import FORMATS
from media_canvas import MediaGrant
from media_source import MEDIA_TYPES
from program_canvas import open_program
from workspace_model import COLORS, act_grant

GUIDE = ROOT / "docs" / "canvas-api.md"
BEGIN = "<!-- canvas-api:begin -->"
END = "<!-- canvas-api:end -->"


def names(items):
    return "、".join(f"`{item}`" for item in items)


def tables():
    yield f"文档扩展名有 {names(FORMATS)}。音视频扩展名有 {names(MEDIA_TYPES)}。"
    yield ""
    yield f"文字与时间批注共用颜色表，取值为 {names(COLORS)}。"
    yield ""
    yield "| 本轮场景 | 权限 | 可提议的动作 |"
    yield "| --- | --- | --- |"
    part = dict(start=1, end=3)
    whole = dict(start=0, end=6, whole=True)
    for label, fmt, view, target, access, mask in (
        ("阅读视图，无选区", "markdown", "preview", None, "view", "empty"),
        ("阅读视图，选区与遮盖重叠", "markdown", "preview", part, "view", "overlap"),
        ("PDF 阅读视图，精确选区", "pdf", "preview", part, "annotate", "empty"),
        ("Markdown 阅读视图，精确选区", "markdown", "preview", part, "edit", "empty"),
        ("HTML 阅读视图，精确选区", "html", "preview", part, "edit", "empty"),
        ("HTML 源码视图，精确选区", "html", "source", part, "edit", "empty"),
        ("全文，仅批注", "text", "source", whole, "annotate", "empty"),
        ("全文，允许修订", "text", "source", whole, "edit", "empty"),
    ):
        doc = SimpleNamespace(format=fmt, text="abcdef")
        grant = act_grant(doc, view, target, access, mask_state=mask)
        yield f"| {label} | `{grant.access}` | {names(grant.ops)} |"
    for paused, target in ((True, None), (False, dict(startMs=0, endMs=1000))):
        label = "已暂停，无选段" if paused else "播放中，已选时间段"
        state = dict(paused=paused, durationMs=9000)
        grant = MediaGrant.discover(state, target, "annotate")
        yield f"| 音视频，{label} | `{grant.access}` | {names(grant.ops)} |"
    yield ""
    yield "| 随仓库提供的 HTML 程序 | 清单声明的全部动作，实际可用项随状态变化 |"
    yield "| --- | --- |"
    groups = {}
    for path in sorted((ROOT / "examples" / "programs").glob("*.html")):
        doc = open_program(path, (AlgorithmDocument,))
        if doc:
            actions = tuple(doc.program["actions"])
            groups.setdefault(actions, []).append(
                f"[{path.name}](../examples/programs/{path.name})"
            )
    for actions, links in groups.items():
        yield f"| {'、'.join(links)} | {names(actions)} |"


def render(text):
    before, rest = text.split(BEGIN)
    _, after = rest.split(END)
    return f"{before}{BEGIN}\n\n" + "\n".join(tables()) + f"\n\n{END}{after}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    current = GUIDE.read_text(encoding="utf-8")
    updated = render(current)
    if args.check and updated != current:
        raise SystemExit(
            "Run python -m scripts.build_canvas_api to refresh docs/canvas-api.md"
        )
    if not args.check:
        GUIDE.write_bytes(updated.encode("utf-8"))
