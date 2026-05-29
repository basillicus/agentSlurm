"""EvalContext: the concrete `FactProvider` predicates run against.

Derives and caches facts from a `ScriptModel` — tools present, directive map, and the
path-aware Lustre facts (which directories `lfs setstripe` targets vs. which directories tools
write to) that let rules reason about *scope*, not just presence.
"""

from __future__ import annotations

import posixpath
import string
from functools import cached_property

from agentslurm.models.script import Command, ScriptModel
from agentslurm.parsing.tools import ToolRegistry, load_tool_registry

# lfs setstripe flags that consume a following value token.
_SETSTRIPE_VALUE_FLAGS = {
    "-c", "--stripe-count", "--count",
    "-S", "--stripe-size",
    "-i", "--stripe-index", "--index",
    "-p", "--pool",
    "-o", "--ost",
    "-L", "--layout",
    "-C", "--overstripe-count",
    "-E", "--component-end",
}
_OUTPUT_FLAGS = {"-o", "--output", "-O", "--out"}
_WRITE_OPS = {">", ">>", "&>", "&>>", ">|"}


class _SafeDict(dict[str, object]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def safe_format(template: str, mapping: dict[str, object]) -> str:
    """Format ``template`` leaving unknown ``{placeholders}`` intact."""
    try:
        return string.Formatter().vformat(template, (), _SafeDict(mapping))
    except (ValueError, IndexError, KeyError):
        return template


def _to_int(token: str) -> int | None:
    try:
        return int(token)
    except (TypeError, ValueError):
        return None


def _parse_setstripe(argv: list[str]) -> tuple[int | None, str | None]:
    """Return (stripe_count, target_dir) for an `lfs setstripe` argv."""
    count: int | None = None
    target: str | None = None
    toks = argv[2:]  # skip 'lfs', 'setstripe'
    j = 0
    while j < len(toks):
        t = toks[j]
        if t.startswith("--") and "=" in t:
            key, val = t.split("=", 1)
            if key in ("--stripe-count", "--count"):
                count = _to_int(val)
            j += 1
            continue
        if t in _SETSTRIPE_VALUE_FLAGS:
            nxt = toks[j + 1] if j + 1 < len(toks) else None
            if t in ("-c", "--stripe-count", "--count") and nxt is not None:
                count = _to_int(nxt)
            j += 2
            continue
        if t.startswith("-c") and len(t) > 2 and t[2:].isdigit():
            count = int(t[2:])
            j += 1
            continue
        if t.startswith("-"):
            j += 1
            continue
        target = t  # last non-flag positional wins
        j += 1
    return count, target


class EvalContext:
    def __init__(self, model: ScriptModel, tools: ToolRegistry | None = None) -> None:
        self.model = model
        self.tools = tools or load_tool_registry()

    # -- command/tool facts -------------------------------------------------------------------

    @cached_property
    def _command_categories(self) -> list[tuple[Command, str | None]]:
        out: list[tuple[Command, str | None]] = []
        for cmd in self.model.commands:
            info = self.tools.classify(cmd.name) or self.tools.classify(
                posixpath.basename(cmd.name)
            )
            out.append((cmd, info.category if info else None))
        return out

    def tools_present(
        self, *, names: list[str] | None = None, category: str | None = None
    ) -> bool:
        if names is None and category is None:
            return False
        name_set = set(names or [])
        for cmd, cat in self._command_categories:
            base = posixpath.basename(cmd.name)
            if name_set and (cmd.name in name_set or base in name_set):
                return True
            if category is not None and cat == category:
                return True
        return False

    def writes_large_files(self) -> bool:
        return self.tools_present(category="large_file")

    def command_present(self, name: str, subcommand: str | None = None) -> bool:
        for cmd in self.model.commands:
            matches_name = cmd.name == name or posixpath.basename(cmd.name) == name
            if matches_name and (subcommand is None or cmd.subcommand == subcommand):
                return True
        return False

    def command_raw_lines(self) -> list[str]:
        lines = [c.raw for c in self.model.commands]
        lines.extend(r.raw for r in self.model.unparsed_regions)
        return lines

    # -- directive facts ----------------------------------------------------------------------

    @cached_property
    def _directive_map(self) -> dict[str, str | None]:
        return {d.key: d.value for d in self.model.directives}

    def has_directive(self, key: str) -> bool:
        return key in self._directive_map

    def directive_value(self, key: str) -> str | None:
        return self._directive_map.get(key)

    # -- Lustre / striping facts --------------------------------------------------------------

    @cached_property
    def _setstripe_calls(self) -> list[tuple[int | None, str | None]]:
        return [
            _parse_setstripe(c.argv)
            for c in self.model.commands
            if c.name == "lfs" and c.subcommand == "setstripe"
        ]

    @cached_property
    def _tool_output_dirs(self) -> set[str]:
        dirs: set[str] = set()
        for cmd, cat in self._command_categories:
            if cat not in ("large_file", "small_file"):
                continue
            for path in self._output_paths(cmd):
                dirs.add(path)
                parent = posixpath.dirname(path)
                if parent:
                    dirs.add(parent)
        return dirs

    @staticmethod
    def _output_paths(cmd: Command) -> list[str]:
        paths: list[str] = []
        for r in cmd.redirects:
            if r.op in _WRITE_OPS and r.target:
                paths.append(r.target)
        toks = cmd.argv
        for j, t in enumerate(toks):
            if t in _OUTPUT_FLAGS and j + 1 < len(toks):
                paths.append(toks[j + 1])
            elif t.startswith("--output=") or t.startswith("--out="):
                paths.append(t.split("=", 1)[1])
        return paths

    def stripe_counts(self, scope: str) -> list[int]:
        if scope == "tool_output_dir":
            out_dirs = self._tool_output_dirs
            result: list[int] = []
            for count, target in self._setstripe_calls:
                if count is None or target is None:
                    continue
                if target in out_dirs or any(d.startswith(target) for d in out_dirs):
                    result.append(count)
            return result
        return [count for count, _ in self._setstripe_calls if count is not None]
