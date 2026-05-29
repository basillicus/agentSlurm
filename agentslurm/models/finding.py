"""Core result types: severity, user profile, and findings.

Severity/UserProfile enum *values* equal their *names* on purpose — the previous
implementation used title-case values but looked them up with upper-case keys, so every
severity icon silently fell back to a bullet. Keeping value == name removes that whole class
of bug.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel


class Severity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class UserProfile(StrEnum):
    BASIC = "BASIC"
    MEDIUM = "MEDIUM"
    ADVANCED = "ADVANCED"


class Finding(BaseModel):
    """A single issue or suggestion produced by the engine or the LLM advisor."""

    rule_id: str
    category: str  # LUSTRE, RESOURCE, SHELL, PERFORMANCE, SECURITY, OTHER
    severity: Severity
    title: str
    message: str
    remediation: str | None = None
    line: int | None = None
    # 1.0 for deterministic rules; LLM findings carry the model's (validated) confidence.
    confidence: float = 1.0
    # "engine:builtin" | "engine:learned" | "llm" | "llm:unparsed"
    source: str = "engine:builtin"

    model_config = {"frozen": False}
