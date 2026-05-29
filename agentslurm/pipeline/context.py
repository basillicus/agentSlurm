"""AnalysisContext — the blackboard every stage reads from and enriches."""

from __future__ import annotations

from dataclasses import dataclass, field

from agentslurm.llm.correction import CorrectionResult
from agentslurm.llm.schemas import LLMFinding
from agentslurm.models.finding import Finding, UserProfile
from agentslurm.models.script import ScriptModel
from agentslurm.reporting.profiles import ReportModel


@dataclass
class AnalysisContext:
    raw: str
    profile: UserProfile
    source_path: str | None = None
    focus: list[str] = field(default_factory=list)
    use_llm: bool = False
    model: ScriptModel | None = None
    findings: list[Finding] = field(default_factory=list)
    # Rich LLM findings (with generalizable/confidence) kept for the learning stage.
    llm_candidates: list[LLMFinding] = field(default_factory=list)
    agent_answers: list[tuple[str, str]] = field(default_factory=list)
    corrected: CorrectionResult | None = None
    degraded_notes: list[str] = field(default_factory=list)
    report_model: ReportModel | None = None
