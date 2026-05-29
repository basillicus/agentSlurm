"""RuleInducer: turn an LLM finding into a *candidate deterministic rule* in the closed DSL.

The model emits a rule in our predicate vocabulary; we validate it against the closed
discriminated union (so unknown predicate types are rejected) and build a `Rule`. Nothing
free-form becomes executable — the LLM's output is data that either validates or is discarded.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime

from pydantic import TypeAdapter, ValidationError

from agentslurm.llm.advisor import extract_json
from agentslurm.llm.provider import LLMProvider
from agentslurm.llm.schemas import LLMFinding
from agentslurm.models.predicates import AnyPredicate
from agentslurm.models.rule import FeedbackTemplate, Provenance, Rule, RuleStatus
from agentslurm.models.script import ScriptModel

_PREDICATE_VOCAB = """Allowed predicate JSON forms (use ONLY these "type" values):
- {"type":"all_of","operands":[<predicate>, ...]}
- {"type":"any_of","operands":[<predicate>, ...]}
- {"type":"not","operand":<predicate>}
- {"type":"tool_present","category":"large_file|small_file|filesystem"}  (or "tools":["bwa",...])
- {"type":"directive_present","key":"--mem"}
- {"type":"directive_absent","key":"--mem"}
- {"type":"directive_compare","key":"--nodes","op":"eq|ne|lt|le|gt|ge","value":4}
- {"type":"command_present","name":"lfs","subcommand":"setstripe"}
- {"type":"command_matches","pattern":"<regex over a command line>"}
- {"type":"stripe_count","op":"gt","value":1,"scope":"any|tool_output_dir"}
- {"type":"writes_large_files"}
Directive keys must be canonical long forms (e.g. --cpus-per-task, --mem, --time, --nodes)."""

_INDUCTION_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "category": {"type": "string"},
        "severity": {"type": "string", "enum": ["INFO", "WARNING", "ERROR"]},
        "trigger": {"type": "object"},
        "feedback": {"type": "object"},
    },
    "required": ["category", "severity", "trigger", "feedback"],
}

_pred_adapter: TypeAdapter[AnyPredicate] = TypeAdapter(AnyPredicate)


def _build_prompt(finding: LLMFinding, script: str) -> str:
    return f"""You are encoding a one-off HPC script finding as a REUSABLE deterministic rule.

Finding to generalize:
  title: {finding.title}
  message: {finding.message}
  category: {finding.category}

{_PREDICATE_VOCAB}

Write a rule whose "trigger" fires on ANY script exhibiting this general pattern (not this
script's literal paths). Provide "feedback" for BASIC, MEDIUM, and ADVANCED, each an object with
"title" and "message" (optional "remediation").

Respond with ONLY this JSON:
{{
  "category": "RESOURCE|LUSTRE|SHELL|PERFORMANCE|SECURITY|OTHER",
  "severity": "INFO|WARNING|ERROR",
  "trigger": <predicate>,
  "feedback": {{
    "BASIC": {{"title": "...", "message": "..."}},
    "MEDIUM": {{"title": "...", "message": "..."}},
    "ADVANCED": {{"title": "...", "message": "..."}}
  }}
}}

The script that produced the finding (for context only):
{script}
"""


class RuleInducer:
    def __init__(self, provider: LLMProvider) -> None:
        self.provider = provider

    def induce(self, finding: LLMFinding, model: ScriptModel) -> Rule | None:
        prompt = _build_prompt(finding, model.raw)
        try:
            raw = self.provider.complete(prompt, response_schema=_INDUCTION_SCHEMA)
            data = json.loads(extract_json(raw))
            trigger = _pred_adapter.validate_python(data["trigger"])
            feedback = {
                profile: FeedbackTemplate.model_validate(spec)
                for profile, spec in data["feedback"].items()
            }
        except (json.JSONDecodeError, ValidationError, KeyError, TypeError):
            return None  # invalid induction is discarded, never executed
        if not feedback:
            return None

        trigger_payload = json.dumps(trigger.model_dump(mode="json"), sort_keys=True)
        rule_id = "LEARNED-" + hashlib.sha256(trigger_payload.encode()).hexdigest()[:8].upper()
        sha = hashlib.sha256(model.raw.encode()).hexdigest()
        try:
            return Rule.model_validate(
                {
                    "id": rule_id,
                    "category": data["category"],
                    "severity": data["severity"],
                    "status": RuleStatus.CANDIDATE,
                    "trigger": trigger.model_dump(mode="json"),
                    "feedback": feedback,
                    "provenance": Provenance(
                        source="llm",
                        created_at=datetime.now(),
                        model=self.provider.model,
                        origin_script_sha256=sha,
                        origin_finding_id=finding.rule_id,
                    ),
                }
            )
        except ValidationError:
            return None
