"""Bash-aware SLURM script parser: tree-sitter-bash AST -> ScriptModel.

One parser, one path. Where a subtree cannot be modeled, it is recorded as an
``UnparsedRegion`` (still keyword-scannable) rather than crashing or silently dropping content.
The AST handles the cases the old PEG parser broke: ``\\`` line continuations, ``#`` inside
quotes, ``${VAR#prefix}`` parameter expansion, heredoc bodies, and pipelines.
"""

from __future__ import annotations

import re

import tree_sitter_bash
from tree_sitter import Language, Node, Parser

from agentslurm.models.script import (
    AgentDirective,
    Command,
    Redirect,
    SbatchDirective,
    ScriptModel,
    UnparsedRegion,
    normalize_directive_key,
)
from agentslurm.parsing.tools import ToolRegistry, load_tool_registry

_AGENT_RE = re.compile(r"^#\s*agent\s*:\s*(.+)$", re.IGNORECASE)
_REDIRECT_OPS = {">", ">>", "<", "2>", "&>", "&>>", "<<", "<<<", "<<-", ">|"}
_REDIRECT_NODES = {"file_redirect", "heredoc_redirect", "herestring_redirect"}
# Node types whose text is a usable command argument token.
_ARG_NODES = {
    "word",
    "number",
    "string",
    "raw_string",
    "expansion",
    "simple_expansion",
    "concatenation",
    "command_substitution",
}


def _line(node: Node) -> tuple[int, int]:
    return node.start_point[0] + 1, node.end_point[0] + 1


def _text(node: Node) -> str:
    return node.text.decode("utf-8", errors="replace") if node.text is not None else ""


class ScriptParser:
    def __init__(self, tools: ToolRegistry | None = None) -> None:
        self.tools = tools or load_tool_registry()
        self._parser = Parser(Language(tree_sitter_bash.language()))

    def parse(self, text: str, source_path: str | None = None) -> ScriptModel:
        model = ScriptModel(raw=text, source_path=source_path)
        tree = self._parser.parse(text.encode("utf-8"))
        for child in tree.root_node.children:
            self._visit(child, model, in_pipeline=False)
        return model

    # -- dispatch -----------------------------------------------------------------------------

    def _visit(self, node: Node, model: ScriptModel, *, in_pipeline: bool) -> None:
        t = node.type
        if t == "comment":
            self._handle_comment(node, model)
        elif t == "variable_assignment" and node.parent and node.parent.type == "program":
            self._handle_assignment(node, model)
        elif t == "declaration_command" and node.parent and node.parent.type == "program":
            for c in node.children:
                if c.type == "variable_assignment":
                    self._handle_assignment(c, model)
        elif t == "command":
            model.commands.append(self._build_command(node, in_pipeline, []))
        elif t == "redirected_statement":
            self._handle_redirected(node, model, in_pipeline)
        elif t == "pipeline":
            self._handle_pipeline(node, model, [])
        elif t == "ERROR" or node.is_error:
            start, end = _line(node)
            model.unparsed_regions.append(
                UnparsedRegion(raw=_text(node), line_start=start, line_end=end)
            )
        else:
            # Compound statements (if/for/while/case/function/subshell, ...): descend to find
            # nested commands so tools used inside control flow are still detected.
            for c in node.children:
                self._visit(c, model, in_pipeline=in_pipeline)

    # -- handlers -----------------------------------------------------------------------------

    def _handle_comment(self, node: Node, model: ScriptModel) -> None:
        text = _text(node).strip()
        if model.shebang is None and node.start_point[0] == 0 and text.startswith("#!"):
            model.shebang = text
            return
        if text.startswith("#SBATCH"):
            directive = self._parse_sbatch(text, node.start_point[0] + 1)
            if directive:
                model.directives.append(directive)
            return
        m = _AGENT_RE.match(text)
        if m:
            model.agent_directives.append(
                AgentDirective(message=m.group(1).strip(), line=node.start_point[0] + 1)
            )

    def _parse_sbatch(self, text: str, line: int) -> SbatchDirective | None:
        body = text[len("#SBATCH"):].strip()
        if not body:
            return None
        first = body.split()[0]
        raw_key: str
        value: str | None
        if "=" in first:
            raw_key, rest = body.split("=", 1)
            raw_key, value = raw_key.strip(), rest.strip()
        else:
            parts = body.split(None, 1)
            raw_key = parts[0]
            value = parts[1].strip() if len(parts) > 1 else None
        return SbatchDirective(
            key=normalize_directive_key(raw_key),
            raw_key=raw_key,
            value=value,
            line=line,
            raw=text,
        )

    def _handle_assignment(self, node: Node, model: ScriptModel) -> None:
        name: str | None = None
        value = ""
        seen_eq = False
        for c in node.children:
            if c.type == "variable_name" and name is None:
                name = _text(c)
            elif c.type == "=":
                seen_eq = True
            elif seen_eq:
                value = _text(c)
        if name:
            model.variables[name] = value

    def _handle_redirected(self, node: Node, model: ScriptModel, in_pipeline: bool) -> None:
        redirects = self._redirects(node)
        inner = [c for c in node.children if c.type in ("command", "pipeline")]
        for ic in inner:
            if ic.type == "command":
                model.commands.append(self._build_command(ic, in_pipeline, redirects))
            else:
                self._handle_pipeline(ic, model, redirects)

    def _handle_pipeline(
        self, node: Node, model: ScriptModel, trailing: list[Redirect]
    ) -> None:
        cmd_nodes = [c for c in node.children if c.type in ("command", "redirected_statement")]
        for idx, c in enumerate(cmd_nodes):
            reds = trailing if idx == len(cmd_nodes) - 1 else []
            if c.type == "command":
                model.commands.append(self._build_command(c, True, reds))
            else:
                local = self._redirects(c) + reds
                for ic in c.children:
                    if ic.type == "command":
                        model.commands.append(self._build_command(ic, True, local))

    def _redirects(self, node: Node) -> list[Redirect]:
        out: list[Redirect] = []
        for c in node.children:
            if c.type in _REDIRECT_NODES:
                op = next((_text(g) for g in c.children if _text(g) in _REDIRECT_OPS), c.type)
                target = next(
                    (
                        _text(g)
                        for g in c.children
                        if g.type in _ARG_NODES or g.type == "heredoc_start"
                    ),
                    "",
                )
                out.append(Redirect(op=op, target=target))
        return out

    def _build_command(
        self, node: Node, in_pipeline: bool, redirects: list[Redirect]
    ) -> Command:
        name = ""
        argv: list[str] = []
        for c in node.children:
            if c.type == "command_name":
                name = _text(c)
                argv.append(name)
            elif c.type in _ARG_NODES:
                argv.append(_text(c))
            # variable_assignment prefixes (env vars) and redirects are intentionally ignored
        subcommand = None
        if len(argv) >= 2 and self.tools.is_subcommand(name, argv[1]):
            subcommand = argv[1]
        start, end = _line(node)
        return Command(
            name=name,
            subcommand=subcommand,
            argv=argv,
            redirects=redirects,
            in_pipeline=in_pipeline,
            line_start=start,
            line_end=end,
            raw=_text(node),
        )
