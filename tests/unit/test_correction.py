"""Phase 7: corrected-script verification loop and in-script agent directives."""

from __future__ import annotations

from agentslurm.llm.correction import extract_code_block
from agentslurm.llm.providers.fake import FakeLLMProvider
from agentslurm.models.finding import UserProfile
from agentslurm.pipeline.pipeline import build_default_pipeline, run_analysis

# A bad script: large-file tool, no setstripe, no --time, no set -e.
BAD = "#!/bin/bash\nbwa mem ref.fa r.fq > /scratch/out/o.sam\n"

# A corrected script that resolves all of LUSTRE-001/RESOURCE-001/SHELL-001.
FIXED_RESPONSE = """```bash
#!/bin/bash
#SBATCH --time=02:00:00
set -euo pipefail
lfs setstripe -c 4 -S 16M /scratch/out
bwa mem ref.fa r.fq > /scratch/out/o.sam
```"""


def test_extract_code_block() -> None:
    assert extract_code_block("```bash\necho hi\n```") == "echo hi"
    assert extract_code_block("no fences here") == "no fences here"


def test_correction_verifies_cleared_findings() -> None:
    ctx = run_analysis(
        BAD,
        profile=UserProfile.MEDIUM,
        pipeline=build_default_pipeline(
            provider=FakeLLMProvider(responses=["{\"findings\": []}", FIXED_RESPONSE]),
            correct=True,
        ),
    )
    assert ctx.corrected is not None
    # The fix really clears the deterministic findings (verified by re-analysis).
    assert set(ctx.corrected.cleared) >= {"LUSTRE-001", "RESOURCE-001", "SHELL-001"}
    assert ctx.corrected.residual == []
    assert "lfs setstripe" in ctx.corrected.corrected_script


def test_correction_reports_residual_when_fix_incomplete() -> None:
    # The "fix" changes nothing, so all findings remain -> reported as residual, not cleared.
    noop = "```bash\n" + BAD + "```"
    ctx = run_analysis(
        BAD,
        profile=UserProfile.MEDIUM,
        pipeline=build_default_pipeline(
            provider=FakeLLMProvider(responses=["{\"findings\": []}", noop]),
            correct=True,
        ),
    )
    assert ctx.corrected is not None
    assert "LUSTRE-001" in ctx.corrected.residual
    assert ctx.corrected.cleared == []


def test_agent_directive_answered() -> None:
    script = "#!/bin/bash\n# agent: why is my job slow?\n#SBATCH --time=1:00:00\nset -e\nls\n"
    ctx = run_analysis(
        script,
        profile=UserProfile.MEDIUM,
        pipeline=build_default_pipeline(
            provider=FakeLLMProvider(responses=["{\"findings\": []}", "Because of X."]),
            answer_directives=True,
        ),
    )
    assert ctx.agent_answers == [("why is my job slow?", "Because of X.")]
    assert ctx.report_model is not None
    assert ctx.report_model.agent_answers == [("why is my job slow?", "Because of X.")]
