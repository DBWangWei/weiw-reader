"""Quicksort profile for self-contained HTML programs and validated snapshot exports."""

import hashlib
import json
import re
from dataclasses import dataclass

from document import ROOT, asset, packed, themed_page
from errors import ReaderError
from program_canvas import ProgramDocument, ProgramGrant, open_program
from workspace_model import validate_fields

QUICKSORT = ROOT / "examples" / "programs" / "quicksort.html"
EVENTS = ("compare", "swap", "place", "pivot", "call", "return", "done")
SPEEDS = ("0.5", "1", "2", "4")
_INVALID = "算法演示状态不完整，请回到画布重试。"
_EXPRESSION = re.compile(r"[A-Za-z0-9 +*/%().\[\]<>!=\-]{1,100}")


# Recognize copies of the original markerless build, including CRLF and UTF-8 BOM.
_LEGACY = "038c8af27f7111c3f58eb5fc6f8166592812630d4113b7ff58b59bf00a3af217"
_DEFAULT = dict(
    version=1,
    algorithm="quicksort",
    input={"seed": 42, "count": 12},
    step=0,
    speed=1,
    breakpoints=[],
    watches=[],
)
RUNTIME = ("quicksort.js", "algorithm_view.js", "algorithm_canvas.js")


def _validate_demo(data):
    """Validate the portable input independently of the isolated renderer."""
    if not _map(data, "version algorithm input step speed breakpoints watches"):
        raise ReaderError("演示文件的数据不完整。请重新导出 HTML。")
    if not _int(data["version"], 1, 1) or data["algorithm"] != "quicksort":
        raise ReaderError("当前仅支持快速排序演示格式 v1。")
    source = data["input"]
    stops, watches = data["breakpoints"], data["watches"]
    if not (
        (
            _array(source)
            or (
                _map(source, "seed count")
                and _int(source["seed"], 0, 2147483647)
                and _int(source["count"], 1, 64)
            )
        )
        and _int(data["step"], 0, 50000)
        and type(data["speed"]) in (float, int)
        and data["speed"] in (0.5, 1, 2, 4)
        and isinstance(stops, list)
        and len(stops) <= 16
        and all(_int(n, 1, 16) for n in stops)
        and len(set(stops)) == len(stops)
        and isinstance(watches, list)
        and len(watches) <= 12
        and all(isinstance(w, str) and _EXPRESSION.fullmatch(w) for w in watches)
        and len(set(watches)) == len(watches)
    ):
        raise ReaderError("演示数据有误，请检查输入、步号、速度、断点和监视表达式。")
    return data


def standalone_html(data):
    """Export using the installed template only, even when the source was imported."""
    return (
        themed_page("algorithm.html")
        .replace("{{ALGORITHM_CSS}}", asset("algorithm_view.css"))
        .replace("{{ALGORITHM_JS}}", "\n;\n".join(map(asset, RUNTIME)))
        .replace("{{PROGRAM_MANIFEST}}", asset("quicksort_program.json").strip())
        .replace("{{ALGORITHM_DATA}}", packed(_validate_demo(data)))
    )


def default_demo():
    return standalone_html(_DEFAULT)


class AlgorithmDocument(ProgramDocument):
    """A portable, read-only lab. Per-path history is separate from text-file access."""

    format = "algorithm"
    data_id = "dolphin-algorithm"
    doc_id = hashlib.sha256(b"dolphin:algorithm:quicksort").hexdigest()[:32]

    def __init__(self, path, data, raw=None, manifest=None):
        self.demo = _validate_demo(data)
        # Earlier standalone demos had no bridge. Import their data into the new shell.
        if manifest is None:
            raw = standalone_html(data)
            manifest = json.loads(asset("quicksort_program.json"))
        super().__init__(path, raw, manifest)
        # Preserve the original sample’s conversation ID after moving it into programs/.
        if path == QUICKSORT or (
            path.name.lower() == QUICKSORT.name
            and QUICKSORT.is_file()
            and path.is_file()
            and path.samefile(QUICKSORT)
        ):
            self.doc_id = type(self).doc_id

    def capture(self, raw):
        return capture_algorithm(raw)

    def grant(self, state, available):
        return ProgramGrant.discover(
            self.program, state, available, AlgorithmGrant.discover(state)
        )

    @classmethod
    def legacy(cls, path, raw):
        if hashlib.sha256(raw.encode()).hexdigest() == _LEGACY:
            return cls(path, _DEFAULT)
        return None

    @classmethod
    def from_file(cls, path):
        doc = open_program(path, (cls,))
        return doc if isinstance(doc, cls) else None


def _int(value, lo, hi):
    return type(value) is int and lo <= value <= hi


def _array(items):
    return (
        isinstance(items, list)
        and 1 <= len(items) <= 64
        and all(_int(i, -9999, 9999) for i in items)
    )


def _map(obj, keys):
    return isinstance(obj, dict) and set(obj) == set(keys.split())


def _frame(frame, lines):
    return (
        _map(frame, "name line locals")
        and frame["name"] in ("quicksort", "partition")
        and _int(frame["line"], 1, lines)
        and isinstance(frame["locals"], dict)
        and all(
            k in ("lo", "hi", "p", "pivot", "i", "j") and _int(v, -9999, 9999)
            for k, v in frame["locals"].items()
        )
    )


def _watch(item):
    if not _map(item, "expression value error"):
        return False
    return (
        isinstance(item["expression"], str)
        and _EXPRESSION.fullmatch(item["expression"])
        and type(item["value"]) in (type(None), bool, int, float)
        and isinstance(item["error"], str)
        and len(item["error"]) <= 120
    )


def capture_algorithm(raw):
    """Receive one bounded projection, never the trace or an arbitrary operation list."""
    s = raw.get("algorithm")
    if (
        raw.get("view") != "preview"
        or raw.get("writeAccess", "view") != "view"
        or raw.get("scope") != "visible"
        or raw.get("selection") is not None
        or not _map(
            s,
            "runId initial array index last event line code stack frameIndex watches "
            "breakpoints playing direction speed selection nextEvents nextLines comparisons swaps",
        )
        or not isinstance(s["runId"], str)
        or not re.fullmatch("[0-9a-f-]{36}", s["runId"])
        or not _array(s["initial"])
        or not _array(s["array"])
        or sorted(s["array"]) != sorted(s["initial"])
        or not _int(s["last"], 1, 50000)
        or not _int(s["index"], 0, s["last"])
        or not isinstance(s["code"], list)
        or not 1 <= len(s["code"]) <= 80
        or not all(isinstance(v, str) and len(v) <= 160 for v in s["code"])
    ):
        raise ReaderError(_INVALID)
    lines = len(s["code"])
    if (
        s["event"] not in (*EVENTS, "step", "start")
        or not _int(s["line"], 0, lines)
        or type(s["playing"]) is not bool
        or not _int(s["direction"], -1, 1)
        or s["playing"] != bool(s["direction"])
        or type(s["speed"]) not in (int, float)
        or s["speed"] not in (0.5, 1, 2, 4)
        or not all(_int(s[k], 0, 50000) for k in ("comparisons", "swaps"))
        or not isinstance(s["stack"], list)
        or len(s["stack"]) > 66
        or not all(_frame(f, lines) for f in s["stack"])
        or not _int(s["frameIndex"], 0 if s["stack"] else -1, len(s["stack"]) - 1)
        or not isinstance(s["watches"], list)
        or len(s["watches"]) > 12
        or not all(_watch(item) for item in s["watches"])
        or not isinstance(s["breakpoints"], list)
        or len(s["breakpoints"]) > lines
        or not all(_int(n, 1, lines) for n in s["breakpoints"])
        or not isinstance(s["nextEvents"], dict)
        or not set(s["nextEvents"]).issubset(EVENTS)
        or not isinstance(s["nextLines"], dict)
        or not set(s["nextLines"]).issubset(str(i) for i in range(1, lines + 1))
        or not all(
            _int(i, s["index"] + 1, s["last"])
            for i in [*s["nextEvents"].values(), *s["nextLines"].values()]
        )
    ):
        raise ReaderError(_INVALID)
    quote = f"快速排序 · 第 {s['index']} 步 · {s['event']}"
    selection = s["selection"]
    if selection is not None:
        if not _map(selection, "kind index"):
            raise ReaderError(_INVALID)
        kind, i = selection["kind"], selection["index"]
        if kind == "index" and _int(i, 0, len(s["array"]) - 1):
            quote += f" · A[{i}] = {s['array'][i]}"
        elif kind == "line" and _int(i, 1, lines):
            quote += f" · 第 {i} 行 {s['code'][i - 1].strip()}"
        elif kind == "frame" and _int(i, 0, len(s["stack"]) - 1):
            quote += f" · 栈帧 {i} {s['stack'][i]['name']}"
        else:
            raise ReaderError(_INVALID)
    return s, quote


@dataclass(frozen=True)
class AlgorithmGrant:
    state: dict
    ops: tuple
    access = "view"
    may_mark = program_marks = may_replace_source = False

    @classmethod
    def discover(cls, state):
        ops = ["none", "seek", "speed", "breakpoint"]
        if state["index"]:
            ops += ["stepBack", "reset"]
        if state["playing"]:
            ops.append("pause")
        elif state["index"]:
            ops.append("reverse")
        if state["index"] < state["last"]:
            ops += ["stepInto", "stepOver", "stepOut"]
            if not state["playing"]:
                ops.append("play")
        if state["nextEvents"]:
            ops += ["runTo", "playUntil"]
        if state["nextLines"]:
            ops.append("runToLine")
        if len(state["watches"]) < 12:
            ops.append("watch")
        if state["watches"]:
            ops.append("unwatch")
        return cls(state, tuple(ops))

    rules = """Return ONE canvasAction={op,query,text,color}. Use only canvasActions.
Leave text and color empty. Use query as follows (all arguments are strings):
- runTo jumps to and pauses at the next event. playUntil animates to it. Choose an exact key from nextEvents:
compare, swap (actual exchange), place (pivot reaches its final index), pivot (choose pivot), call, return, done.
- runToLine jumps to the next visit to a 1-based code line from nextLines.
- breakpoint toggles a 1-based code line. Check breakpoints before toggling. Use none if already in the requested state. seek uses an absolute step from 0 through last.
- watch adds one short arithmetic or comparison expression in query, e.g. A[j] <= pivot, hi - lo + 1, A.length.
unwatch takes the exact watched expression. No calls, assignments or scripts.
- speed takes 0.5, 1, 2 or 4.
- play, reverse (play backwards), pause, stepInto (one step), stepOver (skip deeper calls), stepOut (finish current function),
reset (same input), none take empty query. For unsupported actions and tool calls use none.
Never claim a proposal has already run. Explain its effect and what to notice in Chinese."""

    def validate(self, item):
        op = validate_fields(item, self.ops)
        s = self.state
        q = item["query"].strip()
        if item["text"] or item["color"] or len(q) > 100:
            raise ReaderError("动画动作只接受一个参数。")
        if op in ("runTo", "playUntil"):
            valid = q in s["nextEvents"]
        elif op == "runToLine":
            valid = q in s["nextLines"]
        elif op in ("seek", "breakpoint"):
            lo, hi = (0, s["last"]) if op == "seek" else (1, len(s["code"]))
            valid = re.fullmatch("[0-9]{1,5}", q) and lo <= int(q) <= hi
        elif op == "speed":
            valid = q in SPEEDS
        elif op in ("watch", "unwatch"):
            present = any(w["expression"] == q for w in s["watches"])
            valid = (present == (op == "unwatch")) and _EXPRESSION.fullmatch(q)
            if re.search(
                r"\b(?!A\b|length\b|pivot\b|lo\b|hi\b|p\b|i\b|j\b)[a-zA-Z]+", q
            ):
                valid = False
        else:
            valid = not q
        if not valid:
            raise ReaderError("动作参数无效或当前步骤之后没有该事件，请调整指令。")
        if op == "none":
            return None
        proposal = dict(op=op, query=q, runId=s["runId"], origin=s["index"])
        if op == "breakpoint":
            proposal["wasSet"] = int(q) in s["breakpoints"]
        return proposal
