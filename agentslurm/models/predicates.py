"""The trigger DSL: a closed, serializable, safe predicate language.

Every rule trigger — built-in or learned-from-an-LLM — is one of these predicates. Because the
union is *closed* and *discriminated* by a ``type`` literal, a rule referencing an unknown
predicate fails to deserialize, so an LLM can never smuggle in arbitrary behavior. Evaluation is
a pure interpreter over a `FactProvider`; there is no ``eval``/``exec`` anywhere.

Adding a new primitive is a deliberate human act: add a class, add it to ``AnyPredicate``, bump
``PREDICATE_SCHEMA_VERSION``, and implement the corresponding fact on the engine's
``EvalContext``.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

PREDICATE_SCHEMA_VERSION = 1

_CompareOp = Literal["eq", "ne", "lt", "le", "gt", "ge"]


@runtime_checkable
class FactProvider(Protocol):
    """Facts the engine exposes to predicates. Implemented by ``engine.facts.EvalContext``.

    Keeping this a Protocol (not a concrete import) keeps ``models`` free of any dependency on
    ``engine``.
    """

    def tools_present(
        self, *, names: list[str] | None = None, category: str | None = None
    ) -> bool: ...

    def has_directive(self, key: str) -> bool: ...

    def directive_value(self, key: str) -> str | None: ...

    def command_present(self, name: str, subcommand: str | None = None) -> bool: ...

    def command_raw_lines(self) -> list[str]: ...

    def stripe_counts(self, scope: str) -> list[int]: ...

    def writes_large_files(self) -> bool: ...


def _apply_ordered(op: _CompareOp, a: float, b: float) -> bool:
    if op == "lt":
        return a < b
    if op == "le":
        return a <= b
    if op == "gt":
        return a > b
    if op == "ge":
        return a >= b
    if op == "eq":
        return a == b
    return a != b


def _compare_directive(actual: str | None, op: _CompareOp, expected: float | str) -> bool:
    if actual is None:
        return False
    if op in ("eq", "ne"):
        equal = str(actual) == str(expected)
        return equal if op == "eq" else not equal
    # Ordered comparison needs numbers. SLURM unit parsing (16G, 02:00:00) is refined on the
    # engine side in Phase 3; here we attempt a plain float coercion and fail closed.
    try:
        return _apply_ordered(op, float(actual), float(expected))
    except (TypeError, ValueError):
        return False


class Predicate(BaseModel):
    """Base class. Not instantiated directly; subclasses carry a ``type`` discriminator."""

    def evaluate(self, ctx: FactProvider) -> bool:  # pragma: no cover - overridden
        raise NotImplementedError


# --- combinators -----------------------------------------------------------------------------


class AllOf(Predicate):
    type: Literal["all_of"] = "all_of"
    operands: list[AnyPredicate]

    def evaluate(self, ctx: FactProvider) -> bool:
        return all(op.evaluate(ctx) for op in self.operands)


class AnyOf(Predicate):
    type: Literal["any_of"] = "any_of"
    operands: list[AnyPredicate]

    def evaluate(self, ctx: FactProvider) -> bool:
        return any(op.evaluate(ctx) for op in self.operands)


class Not(Predicate):
    type: Literal["not"] = "not"
    operand: AnyPredicate

    def evaluate(self, ctx: FactProvider) -> bool:
        return not self.operand.evaluate(ctx)


# --- leaf predicates -------------------------------------------------------------------------


class ToolPresent(Predicate):
    type: Literal["tool_present"] = "tool_present"
    tools: list[str] | None = None
    category: str | None = None

    def evaluate(self, ctx: FactProvider) -> bool:
        return ctx.tools_present(names=self.tools, category=self.category)


class DirectivePresent(Predicate):
    type: Literal["directive_present"] = "directive_present"
    key: str

    def evaluate(self, ctx: FactProvider) -> bool:
        return ctx.has_directive(self.key)


class DirectiveAbsent(Predicate):
    type: Literal["directive_absent"] = "directive_absent"
    key: str

    def evaluate(self, ctx: FactProvider) -> bool:
        return not ctx.has_directive(self.key)


class DirectiveCompare(Predicate):
    type: Literal["directive_compare"] = "directive_compare"
    key: str
    op: _CompareOp
    value: float | str

    def evaluate(self, ctx: FactProvider) -> bool:
        return _compare_directive(ctx.directive_value(self.key), self.op, self.value)


class CommandPresent(Predicate):
    type: Literal["command_present"] = "command_present"
    name: str
    subcommand: str | None = None

    def evaluate(self, ctx: FactProvider) -> bool:
        return ctx.command_present(self.name, self.subcommand)


class CommandMatches(Predicate):
    type: Literal["command_matches"] = "command_matches"
    pattern: str  # regex matched against each command's raw text

    def evaluate(self, ctx: FactProvider) -> bool:
        regex = re.compile(self.pattern)
        return any(regex.search(line) for line in ctx.command_raw_lines())


class StripeCount(Predicate):
    type: Literal["stripe_count"] = "stripe_count"
    op: _CompareOp
    value: int
    # "any": any lfs setstripe in the script; "tool_output_dir": only stripes targeting a
    # directory a detected tool writes to (path-aware; see engine facts).
    scope: Literal["any", "tool_output_dir"] = "any"

    def evaluate(self, ctx: FactProvider) -> bool:
        return any(
            _apply_ordered(self.op, count, self.value)
            for count in ctx.stripe_counts(self.scope)
        )


class WritesLargeFiles(Predicate):
    type: Literal["writes_large_files"] = "writes_large_files"

    def evaluate(self, ctx: FactProvider) -> bool:
        return ctx.writes_large_files()


AnyPredicate = Annotated[
    AllOf
    | AnyOf
    | Not
    | ToolPresent
    | DirectivePresent
    | DirectiveAbsent
    | DirectiveCompare
    | CommandPresent
    | CommandMatches
    | StripeCount
    | WritesLargeFiles,
    Field(discriminator="type"),
]

# Resolve the recursive forward references in the combinators.
AllOf.model_rebuild()
AnyOf.model_rebuild()
Not.model_rebuild()
