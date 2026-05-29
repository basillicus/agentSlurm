"""Phase 6 unit tests: knowledge base persistence/dedup and the validator gate."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from agentslurm.learning.knowledge_base import KnowledgeBase
from agentslurm.learning.validator import RuleValidator, load_corpus
from agentslurm.models.finding import Severity, UserProfile
from agentslurm.models.predicates import DirectiveAbsent, ToolPresent
from agentslurm.models.rule import FeedbackTemplate, Provenance, Rule, RuleStatus
from agentslurm.parsing.parser import ScriptParser

PARSER = ScriptParser()
CORPUS = Path(__file__).resolve().parents[1] / "corpus"


def _rule(rule_id: str, trigger, category: str = "RESOURCE") -> Rule:
    return Rule(
        id=rule_id,
        category=category,
        severity=Severity.WARNING,
        trigger=trigger,
        feedback={UserProfile.MEDIUM: FeedbackTemplate(title="t", message="m")},
        provenance=Provenance(source="llm", created_at=datetime(2026, 1, 1)),
    )


def test_kb_roundtrip_and_active_filter(tmp_path: Path) -> None:
    kb = KnowledgeBase(path=tmp_path / "rules.yaml")
    assert kb.load() == []  # missing file -> empty
    r1 = _rule("LEARNED-A", DirectiveAbsent(key="--mem"))
    r1.status = RuleStatus.ACTIVE
    r2 = _rule("LEARNED-B", ToolPresent(category="large_file"))
    r2.status = RuleStatus.SHADOW
    kb.save([r1, r2])

    loaded = kb.load()
    assert {r.id for r in loaded} == {"LEARNED-A", "LEARNED-B"}
    assert {r.id for r in kb.active_rules()} == {"LEARNED-A"}


def test_kb_dedup_by_trigger_hash(tmp_path: Path) -> None:
    kb = KnowledgeBase(path=tmp_path / "rules.yaml")
    kb.add(_rule("LEARNED-A", DirectiveAbsent(key="--mem")))
    # Same trigger, different id -> deduplicated; original returned.
    stored = kb.add(_rule("LEARNED-B", DirectiveAbsent(key="--mem")))
    assert stored.id == "LEARNED-A"
    assert len(kb.load()) == 1


def test_kb_set_status_and_stats(tmp_path: Path) -> None:
    kb = KnowledgeBase(path=tmp_path / "rules.yaml")
    kb.add(_rule("LEARNED-A", DirectiveAbsent(key="--mem")))
    assert kb.set_status("LEARNED-A", RuleStatus.ACTIVE)
    assert kb.get("LEARNED-A").status is RuleStatus.ACTIVE  # type: ignore[union-attr]
    kb.record_false_positive("LEARNED-A")
    assert kb.get("LEARNED-A").stats.false_positive_reports == 1  # type: ignore[union-attr]


def test_validator_passes_clean_rule() -> None:
    validator = RuleValidator()
    corpus = load_corpus(CORPUS)
    origin = PARSER.parse("#!/bin/bash\n#SBATCH --time=1:00:00\nbwa mem r.fa\n")  # no --mem
    rule = _rule("LEARNED-A", DirectiveAbsent(key="--mem"))
    ok, record = validator.validate(rule, origin, corpus)
    assert ok
    assert record.reproduced_on_origin
    assert record.false_positives == 0


def test_validator_rejects_rule_that_hits_known_good() -> None:
    validator = RuleValidator()
    corpus = load_corpus(CORPUS)
    # A LUSTRE rule that fires whenever a large-file tool is present will hit
    # large_proper_stripe.slurm, which is declared known-good for LUSTRE -> false positive.
    origin = PARSER.parse("#!/bin/bash\nbwa mem r.fa\n")
    rule = _rule("LEARNED-BAD", ToolPresent(category="large_file"), category="LUSTRE")
    ok, record = validator.validate(rule, origin, corpus)
    assert not ok
    assert record.false_positives >= 1


def test_validator_rejects_rule_not_reproducing_on_origin() -> None:
    validator = RuleValidator()
    origin = PARSER.parse("#!/bin/bash\n#SBATCH --mem=8G\nbwa mem r.fa\n")  # HAS --mem
    rule = _rule("LEARNED-A", DirectiveAbsent(key="--mem"))
    ok, record = validator.validate(rule, origin, [])
    assert not ok
    assert not record.reproduced_on_origin
