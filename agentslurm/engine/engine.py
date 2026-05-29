"""RuleEngine: the single executor for every rule, built-in or learned.

Built-in rules live as declarative YAML in ``engine/builtin/`` and are loaded into the same
``Rule`` objects the learning loop produces, so there is exactly one evaluation path.
"""

from __future__ import annotations

import importlib.resources as resources
from datetime import datetime

import yaml

from agentslurm.engine.facts import EvalContext, safe_format
from agentslurm.models.finding import Finding, UserProfile
from agentslurm.models.rule import Rule, RuleStatus
from agentslurm.models.script import ScriptModel
from agentslurm.parsing.tools import ToolRegistry, load_tool_registry

# Fixed timestamp so built-in rules load deterministically.
_BUILTIN_CREATED_AT = datetime(2026, 1, 1)


def load_builtin_rules() -> list[Rule]:
    rules: list[Rule] = []
    builtin_dir = resources.files("agentslurm.engine").joinpath("builtin")
    for entry in sorted(builtin_dir.iterdir(), key=lambda p: p.name):
        if not entry.name.endswith(".yaml"):
            continue
        for spec in yaml.safe_load(entry.read_text()) or []:
            spec.setdefault(
                "provenance",
                {"source": "builtin", "created_at": _BUILTIN_CREATED_AT.isoformat()},
            )
            rules.append(Rule.model_validate(spec))
    return rules


class RuleEngine:
    def __init__(self, rules: list[Rule], tools: ToolRegistry | None = None) -> None:
        self.rules = rules
        self.tools = tools or load_tool_registry()

    @classmethod
    def with_builtins(
        cls, extra: list[Rule] | None = None, tools: ToolRegistry | None = None
    ) -> RuleEngine:
        return cls(load_builtin_rules() + list(extra or []), tools)

    def evaluate(
        self, model: ScriptModel, profile: UserProfile, *, include_shadow: bool = False
    ) -> list[Finding]:
        ctx = EvalContext(model, self.tools)
        findings: list[Finding] = []
        for rule in self.rules:
            evaluated = rule.status == RuleStatus.ACTIVE or (
                include_shadow and rule.status == RuleStatus.SHADOW
            )
            if evaluated and rule.trigger.evaluate(ctx):
                findings.append(self._render(rule, ctx, profile))
        return findings

    @staticmethod
    def _render(rule: Rule, ctx: EvalContext, profile: UserProfile) -> Finding:
        fb = (
            rule.feedback.get(profile)
            or rule.feedback.get(UserProfile.MEDIUM)
            or next(iter(rule.feedback.values()))
        )
        placeholders: dict[str, object] = {
            "max_stripe": max(ctx.stripe_counts("any"), default=0),
        }
        source = "engine:learned" if rule.provenance.source == "llm" else "engine:builtin"
        return Finding(
            rule_id=rule.id,
            category=rule.category,
            severity=rule.severity,
            title=safe_format(fb.title, placeholders),
            message=safe_format(fb.message, placeholders),
            remediation=safe_format(fb.remediation, placeholders) if fb.remediation else None,
            confidence=1.0,
            source=source,
        )
