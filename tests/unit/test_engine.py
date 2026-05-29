"""Phase 3 acceptance: the engine evaluates built-in rules end to end, with correct scoping."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
import yaml

from agentslurm.engine.engine import RuleEngine, load_builtin_rules
from agentslurm.engine.facts import EvalContext, _parse_setstripe
from agentslurm.models.finding import Severity, UserProfile
from agentslurm.models.predicates import CommandMatches, ToolPresent
from agentslurm.models.rule import FeedbackTemplate, Provenance, Rule, RuleStatus
from agentslurm.parsing.parser import ScriptParser

PARSER = ScriptParser()
ENGINE = RuleEngine.with_builtins()
CORPUS = Path(__file__).resolve().parents[1] / "corpus"


def _rule_ids(script: str, profile: UserProfile = UserProfile.MEDIUM) -> set[str]:
    model = PARSER.parse(script)
    return {f.rule_id for f in ENGINE.evaluate(model, profile)}


def test_builtin_rules_load() -> None:
    ids = {r.id for r in load_builtin_rules()}
    assert {"LUSTRE-001", "LUSTRE-002", "RESOURCE-001", "SHELL-001"} <= ids


def test_lustre001_fires_without_setstripe() -> None:
    ids = _rule_ids("#!/bin/bash\n#SBATCH --time=1:00:00\nset -e\nbwa mem ref.fa r.fq > o.sam\n")
    assert "LUSTRE-001" in ids


def test_lustre001_silent_with_setstripe() -> None:
    script = (
        "#!/bin/bash\n#SBATCH --time=1:00:00\nset -e\n"
        "lfs setstripe -c 4 -S 64M /scratch/out\n"
        "bwa mem ref.fa r.fq > /scratch/out/o.sam\n"
    )
    assert "LUSTRE-001" not in _rule_ids(script)


def test_lustre002_fires_on_wide_striping_small_files() -> None:
    script = (
        "#!/bin/bash\n#SBATCH --time=1:00:00\nset -e\n"
        "lfs setstripe -c 8 /tmp/out\nfastqc -o /tmp/out a.fq\n"
    )
    assert "LUSTRE-002" in _rule_ids(script)


def test_lustre002_silent_on_narrow_striping() -> None:
    script = (
        "#!/bin/bash\n#SBATCH --time=1:00:00\nset -e\n"
        "lfs setstripe -c 1 /tmp/out\nfastqc -o /tmp/out a.fq\n"
    )
    assert "LUSTRE-002" not in _rule_ids(script)


def test_resource001_missing_time() -> None:
    assert "RESOURCE-001" in _rule_ids("#!/bin/bash\nset -e\nls\n")
    assert "RESOURCE-001" not in _rule_ids("#!/bin/bash\n#SBATCH --time=1:00:00\nset -e\nls\n")
    # short flag normalizes, so -t also satisfies the directive_present check
    assert "RESOURCE-001" not in _rule_ids("#!/bin/bash\n#SBATCH -t 1:00:00\nset -e\nls\n")


def test_shell001_strict_mode_detection() -> None:
    assert "SHELL-001" in _rule_ids("#!/bin/bash\n#SBATCH --time=1:00:00\nls\n")
    assert "SHELL-001" not in _rule_ids(
        "#!/bin/bash\n#SBATCH --time=1:00:00\nset -euo pipefail\nls\n"
    )


def test_placeholder_rendered_in_message() -> None:
    script = (
        "#!/bin/bash\n#SBATCH --time=1:00:00\nset -e\n"
        "lfs setstripe -c 8 /tmp/out\nfastqc -o /tmp/out a.fq\n"
    )
    model = PARSER.parse(script)
    findings = {f.rule_id: f for f in ENGINE.evaluate(model, UserProfile.MEDIUM)}
    assert "stripe count of 8" in findings["LUSTRE-002"].message  # {max_stripe} filled
    assert findings["LUSTRE-002"].severity is Severity.WARNING
    assert findings["LUSTRE-002"].source == "engine:builtin"


def test_setstripe_parsing_ignores_stripe_size_value() -> None:
    # '-S 64M' must not be misread as the target dir (the old code's class of bug).
    count, target = _parse_setstripe(["lfs", "setstripe", "-c", "4", "-S", "64M", "/scratch/out"])
    assert count == 4
    assert target == "/scratch/out"


def test_stripe_count_scope_tool_output_dir() -> None:
    script = (
        "#!/bin/bash\nset -e\n"
        "lfs setstripe -c 8 /unrelated\n"          # wide stripe on a dir no tool writes to
        "bwa mem ref.fa r.fq > /scratch/out/o.sam\n"
    )
    ctx = EvalContext(PARSER.parse(script))
    assert ctx.stripe_counts("any") == [8]
    assert ctx.stripe_counts("tool_output_dir") == []  # /unrelated is not a tool output dir


def test_shadow_rules_excluded_unless_requested() -> None:
    shadow = Rule(
        id="SHADOW-X",
        category="OTHER",
        severity=Severity.INFO,
        status=RuleStatus.SHADOW,
        trigger=ToolPresent(category="large_file"),
        feedback={UserProfile.MEDIUM: FeedbackTemplate(title="t", message="m")},
        provenance=Provenance(source="llm", created_at=datetime(2026, 1, 1)),
    )
    engine = RuleEngine.with_builtins(extra=[shadow])
    model = PARSER.parse("#!/bin/bash\nbwa mem ref.fa r.fq > o.sam\n")
    assert "SHADOW-X" not in {f.rule_id for f in engine.evaluate(model, UserProfile.MEDIUM)}
    assert "SHADOW-X" in {
        f.rule_id for f in engine.evaluate(model, UserProfile.MEDIUM, include_shadow=True)
    }
    # a learned rule (provenance llm) renders with the learned source tag
    learned = [
        f for f in engine.evaluate(model, UserProfile.MEDIUM, include_shadow=True)
        if f.rule_id == "SHADOW-X"
    ][0]
    assert learned.source == "engine:learned"


@pytest.mark.parametrize("script_path", sorted(CORPUS.glob("*.slurm")))
def test_corpus_expectations(script_path: Path) -> None:
    expected = yaml.safe_load(script_path.with_suffix(".expected.yaml").read_text())
    fired = _rule_ids(script_path.read_text())
    for rule_id in expected.get("expect", []):
        assert rule_id in fired, f"{script_path.name}: expected {rule_id}, got {sorted(fired)}"
    for category in expected.get("known_good", []):
        offenders = {rid for rid in fired if rid.startswith(category)}
        assert not offenders, f"{script_path.name}: unexpected {category} findings {offenders}"


def test_command_matches_predicate_directly() -> None:
    model = PARSER.parse("#!/bin/bash\nset -euo pipefail\nls\n")
    ctx = EvalContext(model)
    assert CommandMatches(pattern=r"\bset\b\s+-\w*e\w*").evaluate(ctx)
