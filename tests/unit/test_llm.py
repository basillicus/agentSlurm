"""Phase 5 acceptance: provider abstraction, structured parsing, advisor stage, degradation."""

from __future__ import annotations

import pytest

from agentslurm.llm.advisor import LLMAdvisor, extract_json
from agentslurm.llm.provider import get_provider
from agentslurm.llm.providers.fake import FakeLLMProvider
from agentslurm.llm.schemas import LLMFinding, LLMFindingsResponse
from agentslurm.models.finding import Severity, UserProfile
from agentslurm.parsing.parser import ScriptParser
from agentslurm.pipeline.pipeline import build_default_pipeline, run_analysis

PARSER = ScriptParser()

_GOOD = (
    '{"findings":[{"rule_id":"LLM-MEM","severity":"warning","title":"No memory requested",'
    '"message":"Consider --mem.","category":"RESOURCE","confidence":1.7,"generalizable":true}]}'
)


def test_extract_json_handles_fences_and_chatter() -> None:
    assert extract_json('```json\n{"findings": []}\n```') == '{"findings": []}'
    assert extract_json('Sure!\n```\n{"findings": []}\n```\nDone') == '{"findings": []}'
    assert extract_json('here: {"findings": []} ok') == '{"findings": []}'


def test_llm_finding_coercion_and_clamp() -> None:
    lf = LLMFindingsResponse.model_validate_json(_GOOD).findings[0]
    assert lf.severity is Severity.WARNING  # 'warning' coerced
    assert lf.confidence == 1.0  # 1.7 clamped
    assert lf.generalizable is True
    f = lf.to_finding()
    assert f.source == "llm" and f.rule_id == "LLM-MEM"


def test_invalid_severity_defaults_to_info() -> None:
    lf = LLMFinding.model_validate({"severity": "BOGUS", "title": "t", "message": "m"})
    assert lf.severity is Severity.INFO


def test_advisor_returns_findings() -> None:
    advisor = LLMAdvisor(FakeLLMProvider(responses=[_GOOD]))
    findings = advisor.analyze(PARSER.parse("#!/bin/bash\nbwa mem r.fa\n"), UserProfile.MEDIUM)
    assert [f.rule_id for f in findings] == ["LLM-MEM"]


def test_pipeline_with_llm_merges_findings() -> None:
    provider = FakeLLMProvider(responses=[_GOOD])
    ctx = run_analysis(
        "#!/bin/bash\n#SBATCH --time=1:00:00\nset -e\nbwa mem ref.fa r.fq > /scratch/out/o.sam\n"
        "lfs setstripe -c 4 /scratch/out\n",
        profile=UserProfile.MEDIUM,
        pipeline=build_default_pipeline(provider=provider),
    )
    sources = {f.source for f in ctx.findings}
    assert "llm" in sources
    assert any(f.rule_id == "LLM-MEM" for f in ctx.findings)
    assert len(ctx.llm_candidates) == 1  # rich candidate kept for the learning stage
    assert provider.calls  # the model was actually called


def test_unparseable_llm_response_becomes_single_finding_not_crash() -> None:
    ctx = run_analysis(
        "#!/bin/bash\nls\n",
        profile=UserProfile.MEDIUM,
        pipeline=build_default_pipeline(provider=FakeLLMProvider(responses=["not json at all"])),
    )
    unparsed = [f for f in ctx.findings if f.source == "llm:unparsed"]
    assert len(unparsed) == 1
    assert ctx.report_model is not None  # pipeline still completed


def test_provider_error_degrades_gracefully() -> None:
    class Boom:
        name = "boom"
        model = "boom"

        def complete(self, prompt: str, **kwargs: object) -> str:
            raise RuntimeError("connection refused")

    ctx = run_analysis(
        "#!/bin/bash\nls\n",
        profile=UserProfile.MEDIUM,
        pipeline=build_default_pipeline(provider=Boom()),
    )
    assert any("llm_advisor" in note for note in ctx.degraded_notes)
    assert ctx.report_model is not None  # deterministic results still produced


def test_get_provider_factory() -> None:
    assert isinstance(get_provider("fake", model="x"), FakeLLMProvider)
    with pytest.raises(ValueError, match="Unknown LLM provider"):
        get_provider("nope", model="x")
