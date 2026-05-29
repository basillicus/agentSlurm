"""Phase 4 acceptance: profile selection, focus filtering, and rendering."""

from __future__ import annotations

import json

import pytest

from agentslurm.models.finding import Finding, Severity, UserProfile
from agentslurm.reporting.profiles import apply_focus, organize, select_for_profile
from agentslurm.reporting.renderers import render


def _f(rule_id: str, category: str, severity: Severity) -> Finding:
    return Finding(rule_id=rule_id, category=category, severity=severity, title=f"{rule_id} title",
                   message="msg")


FINDINGS = [
    _f("LUSTRE-001", "LUSTRE", Severity.WARNING),
    _f("RESOURCE-001", "RESOURCE", Severity.WARNING),
    _f("SHELL-001", "SHELL", Severity.INFO),
    _f("PERF-001", "PERFORMANCE", Severity.INFO),
    _f("SEC-001", "SECURITY", Severity.ERROR),
]


def test_focus_filters_not_just_reorders() -> None:
    only_lustre = apply_focus(FINDINGS, ["LUSTRE"])
    assert {f.rule_id for f in only_lustre} == {"LUSTRE-001"}
    assert apply_focus(FINDINGS, []) == FINDINGS  # empty focus = everything


def test_basic_profile_caps_noncritical_keeps_critical() -> None:
    selected = select_for_profile(FINDINGS, UserProfile.BASIC)
    # 1 ERROR (always) + 3 non-critical max = 4
    assert len(selected) == 4
    assert any(f.severity is Severity.ERROR for f in selected)
    # ordering: ERROR first
    assert selected[0].severity is Severity.ERROR


def test_medium_profile_shows_all_ordered_by_severity() -> None:
    selected = select_for_profile(FINDINGS, UserProfile.MEDIUM)
    assert len(selected) == len(FINDINGS)
    ranks = [f.severity for f in selected]
    assert ranks[0] is Severity.ERROR  # error sorts before warnings/infos


def test_organize_builds_sections_and_counts() -> None:
    rm = organize(FINDINGS, UserProfile.MEDIUM, [], tools=["bwa"], source_path="x.slurm",
                  degraded_notes=[])
    assert rm.total_findings == 5
    assert rm.shown_findings == 5
    assert rm.tools == ["bwa"]
    categories = {s.category for s in rm.sections}
    assert "LUSTRE" in categories
    # descriptions only for Basic
    assert all(s.description is None for s in rm.sections)


def test_basic_sections_have_educational_descriptions() -> None:
    rm = organize(FINDINGS, UserProfile.BASIC, [], tools=[], source_path=None, degraded_notes=[])
    assert any(s.description for s in rm.sections)


def test_markdown_render_has_icons_and_rule_ids() -> None:
    rm = organize(FINDINGS, UserProfile.MEDIUM, [], tools=[], source_path=None, degraded_notes=[])
    md = render(rm, "md")
    assert "⚠️" in md and "❌" in md and "ℹ️" in md  # all icons render (old bug regression)
    assert "[LUSTRE-001]" in md


def test_json_render_parses_and_lists_findings() -> None:
    rm = organize(FINDINGS, UserProfile.MEDIUM, [], tools=["bwa"], source_path="x",
                  degraded_notes=[])
    data = json.loads(render(rm, "json"))
    assert {f["rule_id"] for f in data["findings"]} == {f.rule_id for f in FINDINGS}
    assert data["summary"]["tools"] == ["bwa"]


def test_no_findings_message() -> None:
    rm = organize([], UserProfile.MEDIUM, [], tools=[], source_path=None, degraded_notes=[])
    assert "No issues detected" in render(rm, "md")


def test_unknown_format_raises() -> None:
    rm = organize([], UserProfile.MEDIUM, [], tools=[], source_path=None, degraded_notes=[])
    with pytest.raises(ValueError, match="Unknown report format"):
        render(rm, "pdf")
