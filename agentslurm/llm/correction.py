"""Corrected-script generation with a verification loop.

The model proposes a fix; we re-parse it and re-run the engine to *verify* which targeted
findings the fix actually clears, rather than trusting the LLM's claim. Residual findings are
reported honestly.
"""

from __future__ import annotations

from pydantic import BaseModel

from agentslurm.engine.engine import RuleEngine
from agentslurm.llm.prompts import build_correction_prompt
from agentslurm.llm.provider import LLMProvider
from agentslurm.models.finding import Finding, UserProfile
from agentslurm.models.script import ScriptModel
from agentslurm.parsing.parser import ScriptParser


class CorrectionResult(BaseModel):
    corrected_script: str
    targeted: list[str]
    cleared: list[str]
    residual: list[str]


def extract_code_block(raw: str) -> str:
    text = raw.strip()
    if "```" not in text:
        return text
    start = text.find("```")
    newline = text.find("\n", start)
    body_start = newline + 1 if newline != -1 else start + 3
    end = text.find("```", body_start)
    return text[body_start : end if end != -1 else len(text)].strip()


class CorrectedScriptGenerator:
    def __init__(
        self, provider: LLMProvider, engine: RuleEngine, parser: ScriptParser
    ) -> None:
        self.provider = provider
        self.engine = engine
        self.parser = parser

    def generate(
        self, model: ScriptModel, findings: list[Finding], profile: UserProfile
    ) -> CorrectionResult | None:
        if not findings:
            return None
        summary = "\n".join(
            f"- {f.rule_id} ({f.severity.value}): {f.title}" for f in findings
        )
        raw = self.provider.complete(build_correction_prompt(model.raw, summary, profile))
        corrected = extract_code_block(raw)

        # Verify by re-analyzing the corrected script deterministically.
        new_model = self.parser.parse(corrected)
        new_ids = {f.rule_id for f in self.engine.evaluate(new_model, profile)}
        targeted = [f.rule_id for f in findings]
        return CorrectionResult(
            corrected_script=corrected,
            targeted=targeted,
            cleared=[rid for rid in targeted if rid not in new_ids],
            residual=[rid for rid in targeted if rid in new_ids],
        )
