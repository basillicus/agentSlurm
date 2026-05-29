"""The `Rule`: built-in and learned rules are the same object, run by the same engine.

A rule pairs a serializable trigger (the predicate DSL) with profile-specific feedback plus the
provenance, validation, stats, and lifecycle status that make the learning loop auditable.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from agentslurm.models.finding import Severity, UserProfile
from agentslurm.models.predicates import PREDICATE_SCHEMA_VERSION, AnyPredicate


class RuleStatus(StrEnum):
    CANDIDATE = "candidate"  # induced; not evaluated in production
    SHADOW = "shadow"  # evaluated, findings logged but NOT shown to the user
    ACTIVE = "active"  # evaluated and shown
    RETIRED = "retired"  # disabled


class FeedbackTemplate(BaseModel):
    title: str
    message: str  # may contain {placeholders} filled from facts at render time
    remediation: str | None = None


class Provenance(BaseModel):
    source: Literal["builtin", "llm"]
    created_at: datetime
    model: str | None = None  # LLM model id, if learned
    origin_script_sha256: str | None = None
    origin_finding_id: str | None = None


class ValidationRecord(BaseModel):
    last_validated: datetime
    corpus_size: int
    true_positives: int
    false_positives: int
    precision: float
    reproduced_on_origin: bool


class RuleStats(BaseModel):
    hits: int = 0
    distinct_scripts_hit: int = 0
    false_positive_reports: int = 0


class Rule(BaseModel):
    id: str  # builtin: "LUSTRE-001"; learned: "LEARNED-<hash8>"
    schema_version: int = PREDICATE_SCHEMA_VERSION
    version: int = 1
    category: str
    severity: Severity
    status: RuleStatus = RuleStatus.ACTIVE
    trigger: AnyPredicate
    feedback: dict[UserProfile, FeedbackTemplate]
    provenance: Provenance
    validation: ValidationRecord | None = None
    stats: RuleStats = Field(default_factory=RuleStats)
    doc_url: str | None = None

    def trigger_hash(self) -> str:
        """Stable structural hash of the trigger, for dedup across learning runs."""
        payload = json.dumps(self.trigger.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
