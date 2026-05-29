"""Renderers: ReportModel -> markdown / plain text / JSON.

Severity icons are keyed on the `Severity` enum directly, so the old value/key case mismatch
(which silently turned every icon into a bullet) cannot recur.
"""

from __future__ import annotations

import json

from agentslurm.models.finding import Finding, Severity
from agentslurm.reporting.profiles import ReportModel

_ICON: dict[Severity, str] = {
    Severity.INFO: "ℹ️",
    Severity.WARNING: "⚠️",
    Severity.ERROR: "❌",
}

_TITLE = "AgentSlurm — Analysis Report"


def _line_ref(f: Finding) -> str:
    return f" (line {f.line})" if f.line is not None else ""


def render_markdown(rm: ReportModel) -> str:
    out: list[str] = [f"# {_TITLE}", ""]
    if rm.source_path:
        out.append(f"_Script: `{rm.source_path}`_\n")

    if not rm.sections:
        out.append("✅ No issues detected with your SLURM script!\n")
    for section in rm.sections:
        out.append(f"## {section.category.replace('_', ' ').title()}")
        if section.description:
            out.append(f"\n{section.description}\n")
        for f in section.findings:
            out.append(f"- {_ICON[f.severity]} **[{f.rule_id}] {f.title}{_line_ref(f)}**")
            out.append(f"  {f.message}")
            if f.remediation:
                out.append(f"  _Suggested:_ `{f.remediation}`")
        out.append("")

    for question, answer in rm.agent_answers:
        out.append(f"## In-script question\n\n> {question}\n\n{answer}\n")

    if rm.corrected_script is not None:
        cleared = ", ".join(rm.corrected_cleared) or "none"
        residual = ", ".join(rm.corrected_residual) or "none"
        out.append("## Corrected Script")
        out.append(f"_Verified cleared: {cleared}. Residual: {residual}._\n")
        out.append("```bash")
        out.append(rm.corrected_script)
        out.append("```\n")

    out.append("## Summary")
    out.append(f"- Findings shown: {rm.shown_findings} of {rm.total_findings}")
    out.append(f"- Profile: {rm.profile.value}")
    out.append(f"- Tools detected: {', '.join(rm.tools) if rm.tools else 'None detected'}")
    for note in rm.degraded_notes:
        out.append(f"- ⚠️ {note}")
    return "\n".join(out) + "\n"


def render_text(rm: ReportModel) -> str:
    out: list[str] = [_TITLE, "=" * len(_TITLE), ""]
    if rm.source_path:
        out.append(f"Script: {rm.source_path}\n")

    if not rm.sections:
        out.append("No issues detected with your SLURM script.\n")
    for section in rm.sections:
        out.append(f"[{section.category}]")
        if section.description:
            out.append(section.description)
        for i, f in enumerate(section.findings, 1):
            out.append(f"  {i}. {f.severity.value} {f.rule_id}: {f.title}{_line_ref(f)}")
            out.append(f"     {f.message}")
            if f.remediation:
                out.append(f"     suggested: {f.remediation}")
        out.append("")

    out.append("Summary")
    out.append("-------")
    out.append(f"Findings shown: {rm.shown_findings} of {rm.total_findings}")
    out.append(f"Profile: {rm.profile.value}")
    out.append(f"Tools detected: {', '.join(rm.tools) if rm.tools else 'None detected'}")
    for note in rm.degraded_notes:
        out.append(f"WARNING: {note}")
    return "\n".join(out) + "\n"


def render_json(rm: ReportModel) -> str:
    payload = {
        "profile": rm.profile.value,
        "source_path": rm.source_path,
        "summary": {
            "shown": rm.shown_findings,
            "total": rm.total_findings,
            "tools": rm.tools,
        },
        "degraded_notes": rm.degraded_notes,
        "findings": [
            f.model_dump(mode="json")
            for section in rm.sections
            for f in section.findings
        ],
        "agent_answers": [{"question": q, "answer": a} for q, a in rm.agent_answers],
        "corrected": (
            {
                "script": rm.corrected_script,
                "cleared": rm.corrected_cleared,
                "residual": rm.corrected_residual,
            }
            if rm.corrected_script is not None
            else None
        ),
    }
    return json.dumps(payload, indent=2) + "\n"


_RENDERERS = {
    "md": render_markdown,
    "markdown": render_markdown,
    "text": render_text,
    "txt": render_text,
    "json": render_json,
}


def render(rm: ReportModel, fmt: str) -> str:
    try:
        return _RENDERERS[fmt.lower()](rm)
    except KeyError:
        raise ValueError(
            f"Unknown report format '{fmt}'. Choose from: {', '.join(sorted(_RENDERERS))}"
        ) from None
