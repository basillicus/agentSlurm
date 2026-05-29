"""Structured shapes for LLM input/output.

LLM responses are always validated into these models; nothing free-form reaches the rest of the
system. Severity is coerced leniently (models are inconsistent about case), confidence is
clamped, and a `generalizable` flag marks findings worth trying to learn as rules.
"""

from __future__ import annotations

from pydantic import BaseModel, field_validator

from agentslurm.models.finding import Finding, Severity


class LLMFinding(BaseModel):
    rule_id: str | None = None
    severity: Severity = Severity.INFO
    title: str
    message: str
    line: int | None = None
    category: str = "OTHER"
    confidence: float = 0.5
    generalizable: bool = False

    @field_validator("severity", mode="before")
    @classmethod
    def _coerce_severity(cls, v: object) -> object:
        if isinstance(v, str):
            upper = v.strip().upper()
            return Severity[upper] if upper in Severity.__members__ else Severity.INFO
        return v

    @field_validator("confidence", mode="before")
    @classmethod
    def _clamp_confidence(cls, v: object) -> object:
        try:
            return max(0.0, min(1.0, float(v)))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 0.5

    def to_finding(self) -> Finding:
        return Finding(
            rule_id=self.rule_id or "LLM",
            category=self.category or "OTHER",
            severity=self.severity,
            title=self.title,
            message=self.message,
            line=self.line,
            confidence=self.confidence,
            source="llm",
        )


class LLMFindingsResponse(BaseModel):
    findings: list[LLMFinding] = []
