"""Explicit profile for stub CLI tests that require independent, tool-free turns."""

from workspace import Workspace


class ManualCodexWorkspace(Workspace):
    def _agent_defaults(self):
        return {"model": "codex"}
