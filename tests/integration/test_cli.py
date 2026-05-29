"""Phase 4 acceptance: the analyze CLI end to end."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from agentslurm.cli import app

runner = CliRunner()
CORPUS = Path(__file__).resolve().parents[1] / "corpus"


def test_analyze_default_markdown() -> None:
    result = runner.invoke(app, ["analyze", str(CORPUS / "large_no_stripe.slurm")])
    assert result.exit_code == 0
    assert "[LUSTRE-001]" in result.stdout
    assert "AgentSlurm" in result.stdout


def test_analyze_json_format_parses() -> None:
    result = runner.invoke(
        app, ["analyze", str(CORPUS / "large_no_stripe.slurm"), "--format", "json"]
    )
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    ids = {f["rule_id"] for f in data["findings"]}
    assert {"LUSTRE-001", "RESOURCE-001", "SHELL-001"} <= ids


def test_analyze_focus_filters() -> None:
    result = runner.invoke(
        app,
        ["analyze", str(CORPUS / "large_no_stripe.slurm"), "--focus", "LUSTRE", "--format", "json"],
    )
    assert result.exit_code == 0
    ids = {f["rule_id"] for f in json.loads(result.stdout)["findings"]}
    assert ids == {"LUSTRE-001"}  # RESOURCE/SHELL filtered out


def test_analyze_writes_output_file(tmp_path: Path) -> None:
    out = tmp_path / "report.md"
    result = runner.invoke(
        app, ["analyze", str(CORPUS / "small_wide_stripe.slurm"), "-o", str(out)]
    )
    assert result.exit_code == 0
    assert out.exists()
    assert "[LUSTRE-002]" in out.read_text()


def test_analyze_clean_script_reports_no_issues() -> None:
    result = runner.invoke(
        app, ["analyze", str(CORPUS / "large_proper_stripe.slurm"), "--focus", "LUSTRE"]
    )
    assert result.exit_code == 0
    assert "No issues detected" in result.stdout


def test_invalid_profile_exits_2() -> None:
    result = runner.invoke(
        app, ["analyze", str(CORPUS / "large_no_stripe.slurm"), "--profile", "Wizard"]
    )
    assert result.exit_code == 2


def test_missing_file_errors() -> None:
    result = runner.invoke(app, ["analyze", "/no/such/script.slurm"])
    assert result.exit_code != 0
