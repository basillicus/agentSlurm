"""Phase 6 PROOF: an LLM finding becomes a validated deterministic rule that later fires with
the LLM disabled. This is the differentiator the whole rebuild exists for.
"""

from __future__ import annotations

from pathlib import Path

from agentslurm.learning.knowledge_base import KnowledgeBase
from agentslurm.learning.promotion import PromotionPolicy
from agentslurm.learning.validator import load_corpus
from agentslurm.llm.providers.fake import FakeLLMProvider
from agentslurm.models.finding import UserProfile
from agentslurm.models.rule import RuleStatus
from agentslurm.pipeline.pipeline import build_default_pipeline, run_analysis

CORPUS = Path(__file__).resolve().parents[1] / "corpus"

# The script that triggers learning: lacks #SBATCH --mem.
ORIGIN = (
    "#!/bin/bash\n"
    "#SBATCH --time=01:00:00\n"
    "set -euo pipefail\n"
    "bwa mem ref.fa r.fq > /scratch/out/o.sam\n"
    "lfs setstripe -c 4 /scratch/out\n"
)

# A fresh script (also lacks --mem) analyzed later with NO LLM.
FRESH = "#!/bin/bash\n#SBATCH --time=01:00:00\nset -euo pipefail\necho hello\n"

# Scripted fake LLM: first call = advisor finding; second call = the induced DSL rule.
ADVISOR_RESPONSE = (
    '{"findings":[{"rule_id":"LLM-MEM","severity":"WARNING","title":"No memory requested",'
    '"message":"The job does not request memory with --mem.","category":"RESOURCE",'
    '"confidence":0.9,"generalizable":true}]}'
)
INDUCTION_RESPONSE = (
    '{"category":"RESOURCE","severity":"WARNING",'
    '"trigger":{"type":"directive_absent","key":"--mem"},'
    '"feedback":{'
    '"BASIC":{"title":"No memory requested","message":"Add #SBATCH --mem to request memory."},'
    '"MEDIUM":{"title":"Missing --mem","message":"Specify --mem for predictable scheduling."},'
    '"ADVANCED":{"title":"No --mem directive","message":"Set --mem or --mem-per-cpu."}}}'
)


def test_full_learning_loop(tmp_path: Path) -> None:
    kb = KnowledgeBase(path=tmp_path / "rules.yaml")
    corpus = load_corpus(CORPUS)

    # 1. LEARN: run the LLM pipeline with learning enabled on the origin script.
    provider = FakeLLMProvider(responses=[ADVISOR_RESPONSE, INDUCTION_RESPONSE])
    learn_ctx = run_analysis(
        ORIGIN,
        profile=UserProfile.MEDIUM,
        pipeline=build_default_pipeline(provider=provider, kb=kb, learn=True, corpus=corpus),
    )
    assert any(f.rule_id == "LEARNING-001" for f in learn_ctx.findings)

    # 2. PERSISTED as shadow (validated), not active yet -> invisible to users.
    stored = kb.load()
    assert len(stored) == 1
    learned = stored[0]
    assert learned.status is RuleStatus.SHADOW
    assert learned.provenance.source == "llm"
    assert learned.validation is not None
    assert learned.validation.reproduced_on_origin is True
    assert learned.validation.false_positives == 0  # clean on the known-good RESOURCE script

    # 3. Shadow rule does NOT show up in a normal analysis.
    shadow_ctx = run_analysis(
        FRESH, profile=UserProfile.MEDIUM, pipeline=build_default_pipeline(kb=kb)
    )
    assert all(f.rule_id != learned.id for f in shadow_ctx.findings)

    # 4. PROMOTE to active (simulating human approval).
    assert kb.set_status(learned.id, RuleStatus.ACTIVE)

    # 5. PROOF: the learned rule now fires deterministically with NO LLM provider at all.
    final_ctx = run_analysis(
        FRESH, profile=UserProfile.MEDIUM, pipeline=build_default_pipeline(kb=kb)
    )
    learned_findings = [f for f in final_ctx.findings if f.rule_id == learned.id]
    assert len(learned_findings) == 1
    assert learned_findings[0].source == "engine:learned"
    assert learned_findings[0].category == "RESOURCE"


def test_invalid_induction_is_not_learned(tmp_path: Path) -> None:
    kb = KnowledgeBase(path=tmp_path / "rules.yaml")
    # Induction returns a predicate with an unknown type -> must be rejected, nothing stored.
    bad_induction = (
        '{"category":"RESOURCE","severity":"WARNING",'
        '"trigger":{"type":"run_arbitrary_code","cmd":"rm -rf /"},'
        '"feedback":{"MEDIUM":{"title":"x","message":"y"}}}'
    )
    provider = FakeLLMProvider(responses=[ADVISOR_RESPONSE, bad_induction])
    run_analysis(
        ORIGIN,
        profile=UserProfile.MEDIUM,
        pipeline=build_default_pipeline(
            provider=provider, kb=kb, learn=True, corpus=load_corpus(CORPUS)
        ),
    )
    assert kb.load() == []  # the malicious/invalid rule never persisted


def test_promotion_policy() -> None:
    kb_rule_active_after_hits = PromotionPolicy(min_distinct_hits=3)
    # Build a shadow rule via the loop, then exercise the policy thresholds.
    from datetime import datetime

    from agentslurm.models.finding import Severity
    from agentslurm.models.predicates import DirectiveAbsent
    from agentslurm.models.rule import FeedbackTemplate, Provenance, Rule, RuleStats

    rule = Rule(
        id="LEARNED-X",
        category="RESOURCE",
        severity=Severity.WARNING,
        status=RuleStatus.SHADOW,
        trigger=DirectiveAbsent(key="--mem"),
        feedback={UserProfile.MEDIUM: FeedbackTemplate(title="t", message="m")},
        provenance=Provenance(source="llm", created_at=datetime(2026, 1, 1)),
        stats=RuleStats(distinct_scripts_hit=2),
    )
    assert not kb_rule_active_after_hits.should_activate(rule)
    rule.stats.distinct_scripts_hit = 3
    assert kb_rule_active_after_hits.should_activate(rule)
    rule.stats.false_positive_reports = 1
    assert not kb_rule_active_after_hits.should_activate(rule)
