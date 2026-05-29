"""Phase 1 acceptance: models serialize round-trip, the DSL is closed, hashes are stable."""

from __future__ import annotations

import pytest
from pydantic import TypeAdapter, ValidationError

from agentslurm.models.finding import Finding, Severity, UserProfile
from agentslurm.models.predicates import (
    AllOf,
    AnyPredicate,
    DirectiveAbsent,
    FactProvider,
    StripeCount,
    ToolPresent,
)
from agentslurm.models.rule import (
    FeedbackTemplate,
    Provenance,
    Rule,
    RuleStatus,
)
from agentslurm.models.script import (
    Command,
    SbatchDirective,
    ScriptModel,
    normalize_directive_key,
)

_pred_adapter: TypeAdapter[AnyPredicate] = TypeAdapter(AnyPredicate)


class FakeFacts:
    """Minimal FactProvider for predicate evaluation tests."""

    def __init__(
        self,
        *,
        large_tools: bool = False,
        small_tools: bool = False,
        has_setstripe: bool = False,
        stripe: list[int] | None = None,
    ) -> None:
        self._large = large_tools
        self._small = small_tools
        self._has_setstripe = has_setstripe
        self._stripe = stripe or []

    def tools_present(
        self, *, names: list[str] | None = None, category: str | None = None
    ) -> bool:
        if category == "large_file":
            return self._large
        if category == "small_file":
            return self._small
        return False

    def has_directive(self, key: str) -> bool:
        return False

    def directive_value(self, key: str) -> str | None:
        return None

    def command_present(self, name: str, subcommand: str | None = None) -> bool:
        if name == "lfs" and subcommand == "setstripe":
            return self._has_setstripe
        return False

    def command_raw_lines(self) -> list[str]:
        return []

    def stripe_counts(self, scope: str) -> list[int]:
        return self._stripe

    def writes_large_files(self) -> bool:
        return self._large


def test_fakefacts_satisfies_protocol() -> None:
    assert isinstance(FakeFacts(), FactProvider)


def test_finding_roundtrip() -> None:
    f = Finding(rule_id="LUSTRE-001", category="LUSTRE", severity=Severity.WARNING, title="t",
                message="m")
    assert Finding.model_validate(f.model_dump()) == f
    # value == name guards the old severity-icon bug.
    assert Severity.WARNING.value == "WARNING"
    assert UserProfile.BASIC.value == "BASIC"


def test_script_roundtrip_and_normalization() -> None:
    model = ScriptModel(
        raw="#!/bin/bash\n",
        shebang="#!/bin/bash",
        directives=[SbatchDirective(key="--cpus-per-task", raw_key="-c", value="16", line=2,
                                    raw="#SBATCH -c 16")],
        commands=[Command(name="bwa", subcommand="mem", argv=["bwa", "mem"], line_start=5,
                          line_end=5, raw="bwa mem ref.fa")],
    )
    assert ScriptModel.model_validate(model.model_dump()) == model
    assert normalize_directive_key("-c") == "--cpus-per-task"
    assert normalize_directive_key("--mem") == "--mem"


def test_predicate_roundtrip_via_discriminator() -> None:
    pred = AllOf(operands=[
        ToolPresent(category="large_file"),
        DirectiveAbsent(key="--mem"),
    ])
    dumped = pred.model_dump(mode="json")
    restored = _pred_adapter.validate_python(dumped)
    assert isinstance(restored, AllOf)
    assert restored.model_dump(mode="json") == dumped


def test_unknown_predicate_type_rejected() -> None:
    with pytest.raises(ValidationError):
        _pred_adapter.validate_python({"type": "arbitrary_code", "payload": "rm -rf /"})


def test_lustre001_predicate_evaluates() -> None:
    # large-file tool present AND no `lfs setstripe`
    trigger = AllOf(operands=[
        ToolPresent(category="large_file"),
        Not_setstripe(),
    ])
    assert trigger.evaluate(FakeFacts(large_tools=True, has_setstripe=False)) is True
    assert trigger.evaluate(FakeFacts(large_tools=True, has_setstripe=True)) is False
    assert trigger.evaluate(FakeFacts(large_tools=False, has_setstripe=False)) is False


def test_lustre002_stripe_count_predicate() -> None:
    trigger = AllOf(operands=[
        ToolPresent(category="small_file"),
        StripeCount(op="gt", value=1),
    ])
    assert trigger.evaluate(FakeFacts(small_tools=True, stripe=[8])) is True
    assert trigger.evaluate(FakeFacts(small_tools=True, stripe=[1])) is False
    assert trigger.evaluate(FakeFacts(small_tools=True, stripe=[])) is False


def test_rule_roundtrip_and_stable_hash() -> None:
    from datetime import datetime

    rule = Rule(
        id="LUSTRE-001",
        category="LUSTRE",
        severity=Severity.WARNING,
        trigger=AllOf(operands=[ToolPresent(category="large_file"), Not_setstripe()]),
        feedback={UserProfile.MEDIUM: FeedbackTemplate(title="t", message="m")},
        provenance=Provenance(source="builtin", created_at=datetime(2026, 1, 1)),
    )
    restored = Rule.model_validate(rule.model_dump())
    assert restored == rule
    assert restored.status is RuleStatus.ACTIVE
    # Hash is stable across reconstruction and independent of object identity.
    assert rule.trigger_hash() == restored.trigger_hash()
    assert len(rule.trigger_hash()) == 16


# Helper kept at module bottom so the tests above read top-down.
def Not_setstripe() -> AnyPredicate:
    from agentslurm.models.predicates import CommandPresent, Not

    return Not(operand=CommandPresent(name="lfs", subcommand="setstripe"))
