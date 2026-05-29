"""Tool registry — the single source of truth for tool knowledge.

Shared by the parser (for subcommand detection) and the engine (for category facts), so the
parser and rules can never drift apart on which tools exist — the bug that silently disabled
rules in the previous implementation.
"""

from __future__ import annotations

import importlib.resources as resources
from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class ToolInfo:
    name: str
    category: str
    subcommands: tuple[str, ...] = ()


class ToolRegistry:
    def __init__(self, tools: dict[str, ToolInfo]):
        self._tools = tools

    @classmethod
    def from_yaml(cls, path: str | Path | None = None) -> ToolRegistry:
        if path is None:
            data = (
                resources.files("agentslurm.parsing").joinpath("data", "tools.yaml").read_text()
            )
        else:
            data = Path(path).read_text()
        raw = yaml.safe_load(data) or {}
        tools: dict[str, ToolInfo] = {}
        for name, spec in (raw.get("tools") or {}).items():
            spec = spec or {}
            tools[name] = ToolInfo(
                name=name,
                category=spec.get("category", "other"),
                subcommands=tuple(spec.get("subcommands", []) or []),
            )
        return cls(tools)

    def classify(self, name: str) -> ToolInfo | None:
        return self._tools.get(name)

    def names_in_category(self, category: str) -> set[str]:
        return {n for n, info in self._tools.items() if info.category == category}

    def is_subcommand(self, name: str, token: str) -> bool:
        info = self._tools.get(name)
        return bool(info and token in info.subcommands)


_default_registry: ToolRegistry | None = None


def load_tool_registry() -> ToolRegistry:
    """Return the process-wide default registry loaded from packaged ``tools.yaml``."""
    global _default_registry
    if _default_registry is None:
        _default_registry = ToolRegistry.from_yaml()
    return _default_registry
