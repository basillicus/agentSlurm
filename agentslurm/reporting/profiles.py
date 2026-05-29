"""Profile-aware selection and organization of findings into a renderable report model.

This is where `--focus` actually *filters* (not merely reorders, the old bug) and where the
Basic profile is capped and given educational framing.
"""

from __future__ import annotations

from collections.abc import Iterable

from pydantic import BaseModel

from agentslurm.models.finding import Finding, Severity, UserProfile

_SEVERITY_RANK: dict[Severity, int] = {
    Severity.ERROR: 0,
    Severity.WARNING: 1,
    Severity.INFO: 2,
}

_BASIC_NON_CRITICAL_LIMIT = 3

_EDUCATIONAL: dict[str, str] = {
    "LUSTRE": (
        "Lustre is the high-performance file system used on many HPC clusters. Configuring it "
        "for your job's I/O pattern can substantially improve performance."
    ),
    "RESOURCE": (
        "Requesting resources (CPU, memory, time) accurately helps your job schedule sooner and "
        "avoids wasting the shared cluster."
    ),
    "SHELL": (
        "Your job script is a shell script. A few robustness habits make it fail fast and "
        "predictably instead of silently continuing after an error."
    ),
    "PERFORMANCE": "These suggestions aim to make your job run faster and more efficiently.",
    "SECURITY": "These suggestions concern the security of your job and data.",
    "OTHER": "General suggestions for improving your job script.",
}


class Section(BaseModel):
    category: str
    description: str | None = None
    findings: list[Finding]


class ReportModel(BaseModel):
    profile: UserProfile
    sections: list[Section]
    total_findings: int  # after focus filter, before the Basic cap
    shown_findings: int
    tools: list[str]
    source_path: str | None = None
    degraded_notes: list[str] = []
    # Optional LLM extras (Phase 7).
    agent_answers: list[tuple[str, str]] = []
    corrected_script: str | None = None
    corrected_cleared: list[str] = []
    corrected_residual: list[str] = []


def apply_focus(findings: Iterable[Finding], focus: list[str]) -> list[Finding]:
    if not focus:
        return list(findings)
    wanted = {c.upper() for c in focus}
    return [f for f in findings if (f.category or "OTHER").upper() in wanted]


def _ordered(findings: Iterable[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda f: (_SEVERITY_RANK[f.severity], f.category or "", f.rule_id))


def select_for_profile(findings: Iterable[Finding], profile: UserProfile) -> list[Finding]:
    ordered = _ordered(findings)
    if profile is UserProfile.BASIC:
        critical = [f for f in ordered if f.severity is Severity.ERROR]
        rest = [f for f in ordered if f.severity is not Severity.ERROR]
        return critical + rest[:_BASIC_NON_CRITICAL_LIMIT]
    return ordered


def organize(
    findings: Iterable[Finding],
    profile: UserProfile,
    focus: list[str],
    *,
    tools: Iterable[str],
    source_path: str | None,
    degraded_notes: Iterable[str],
) -> ReportModel:
    filtered = apply_focus(findings, focus)
    selected = select_for_profile(filtered, profile)

    grouped: dict[str, list[Finding]] = {}
    order: list[str] = []
    for f in selected:
        category = f.category or "OTHER"
        if category not in grouped:
            grouped[category] = []
            order.append(category)
        grouped[category].append(f)

    sections = [
        Section(
            category=category,
            description=_EDUCATIONAL.get(category) if profile is UserProfile.BASIC else None,
            findings=grouped[category],
        )
        for category in order
    ]
    return ReportModel(
        profile=profile,
        sections=sections,
        total_findings=len(filtered),
        shown_findings=len(selected),
        tools=sorted(set(tools)),
        source_path=source_path,
        degraded_notes=list(degraded_notes),
    )
