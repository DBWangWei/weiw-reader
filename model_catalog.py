"""Workspace model IDs are a fixed allowlist. API endpoints and secrets stay server-side."""

import deepseek_client
from errors import ReaderError

CODEX = "codex"
DEFAULT = "deepseek-flash"
LABELS = {CODEX: "Codex", **deepseek_client.MODELS}


def default_model():
    """Pick a provider only for documents without a saved choice."""
    return DEFAULT if deepseek_client.available() else CODEX


def choices():
    ready = deepseek_client.available()
    return [
        dict(id=k, label=label, available=k == CODEX or ready)
        for k, label in LABELS.items()
    ]


def require(model):
    if not isinstance(model, str) or model not in LABELS:
        raise ReaderError("模型选项无效，请在助手设置中重新选择。")
    if model != CODEX and not deepseek_client.available():
        raise ReaderError(
            "未检测到 DEEPSEEK_API_KEY。请设置环境变量后重启工作台，或选择 Codex。"
        )
    return model
