"""Import text data only. Never serve scripts or HTML from the input file."""

import base64
import hashlib
import json
import os
import re
import tempfile
from html.parser import HTMLParser
from pathlib import Path

from errors import ReaderError
from version import APP_VERSION

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"


def packed(value):
    return (
        json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def clean_text(text, limit, empty=False):
    if (
        not isinstance(text, str)
        or len(text) > limit
        or (not empty and not text.strip())
        or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", text)
    ):
        raise ValueError("invalid text")
    return text


def atomic_write(path, data):
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, prefix=".reader-"
    ) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


class _DataScripts(HTMLParser):
    def __init__(self, ids):
        super().__init__()
        self.ids = ids
        self.values = {}
        self.key = None

    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        if (
            tag == "script"
            and props.get("type") == "application/json"
            and props.get("id") in self.ids
        ):
            self.key = props["id"]
            if self.key in self.values:
                raise ValueError("Duplicate data script")
            self.values[self.key] = ""

    def handle_data(self, data):
        if self.key:
            self.values[self.key] += data

    def handle_endtag(self, tag):
        if tag == "script":
            self.key = None


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate key")
        result[key] = value
    return result


def html_data(raw, *ids):
    """Read only named, non-executable JSON data blocks from an HTML document."""
    parser = _DataScripts(ids)
    parser.feed(raw)
    parser.close()
    return {
        key: json.loads(value, object_pairs_hook=_unique)
        for key, value in parser.values.items()
    }


def load_document(path):
    try:
        raw = path.read_text(encoding="utf-8-sig")
        if path.suffix.lower() == ".html":
            blocks = html_data(raw, "readerBlocks", "localSnapshot")
            info = blocks["readerBlocks"]
            changes = blocks.get("localSnapshot", {}).get("blocks", {})
            for key, text in changes.items():
                info[key]["text"] = text
        else:
            info = json.loads(raw, object_pairs_hook=_unique)
        if not isinstance(info, dict) or not 0 < len(info) <= 5000:
            raise ValueError("Invalid block list")
        result = {}
        prev = 0
        for key, item in info.items():
            page = item["page"]
            if (
                not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", key)
                or key.isdigit()
                or key in ("__proto__", "constructor", "prototype")
                or type(page) is not int
                or page < 1
                or page > 9999
                or page < prev
            ):
                raise ValueError("Invalid id or page")
            prev = page
            result[key] = dict(
                page=page,
                label=clean_text(item["label"], 200),
                group=clean_text(item["group"], 80),
                text=clean_text(item["text"], 18000, True),
            )
        validate_changes(result, {k: v["text"] for k, v in result.items()})
        return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ReaderError(
            "请指定可读取的讲稿 JSON，或含 readerBlocks 数据的工作台 HTML。请参照 examples/demo.json。"
        ) from exc


def validate_changes(info, changes):
    for key, text in changes.items():
        if len(text) > 18000:
            raise ReaderError("替换后单段超过 18,000 字，请缩短内容。")
        if not text.strip() and info[key]["group"].endswith(
            ("heading", "kind", "tech", "topic")
        ):
            raise ReaderError("标题需要保留内容，请改写标题或缩小选区。")


def document_id(source, info):
    # Equal contents in separate files must not leak edits or preferences to each other.
    return hashlib.sha256(packed([str(source.resolve()), info]).encode()).hexdigest()[
        :24
    ]


def asset(name):
    return (FRONTEND / name).read_text(encoding="utf-8")


def themed_page(name):
    """Inline common controls before inserting any user-provided document data."""
    icon = base64.b64encode((FRONTEND / "dolphin-icon.png").read_bytes()).decode(
        "ascii"
    )
    return (
        asset(name)
        .replace("{{BRAND}}", asset("brand.html"))
        .replace("{{ABOUT_BUTTON}}", asset("about_button.html"))
        .replace("{{ABOUT_DIALOG}}", asset("about.html"))
        .replace("{{ABOUT_CSS}}", asset("about.css"))
        .replace("{{APP_VERSION}}", APP_VERSION)
        .replace("{{APP_ICON}}", icon)
        .replace("{{THEME_CSS}}", asset("theme.css"))
        .replace("{{THEME_JS}}", asset("theme.js"))
        .replace("{{THEME_PICKER}}", asset("theme.html"))
    )


def render_document(info, boot):
    styles = ["dock.css"]
    scripts = ["preferences.js"]
    if boot.get("token"):
        styles.append("message_tools.css")
        scripts.extend(("chat_export.js", "message_tools.js"))
    scripts.append("chat.js")
    fragments = {
        "READER_BLOCKS": packed(info),
        "LOCAL_SNAPSHOT": packed(boot),
        "PANEL": asset("panel.html"),
        "SLIDE_CANVAS_JS": asset("slide_canvas.js"),
        "DOCK_CSS": "\n".join(map(asset, styles)),
        "CHAT_JS": "\n;\n".join(map(asset, scripts)),
    }
    return re.sub(
        r"\{\{([A-Z_]+)\}\}", lambda m: fragments[m[1]], themed_page("reader.html")
    ).encode()
