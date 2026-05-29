"""LLMAdvisor: one bounded, structured call producing validated findings.

JSON is extracted (tolerating ``` fences) and validated into `LLMFindingsResponse`. Parse and
validation errors raise — the calling stage decides how to surface them (a single unparsed
finding); provider/network errors propagate to the pipeline, which degrades gracefully.
"""

from __future__ import annotations

import json

from agentslurm.llm.prompts import ADVISOR_SCHEMA, build_advisor_prompt
from agentslurm.llm.provider import LLMProvider
from agentslurm.llm.schemas import LLMFinding, LLMFindingsResponse
from agentslurm.models.finding import UserProfile
from agentslurm.models.script import ScriptModel


def extract_json(raw: str) -> str:
    """Pull the JSON object out of a response that may be fenced or chatty."""
    text = raw.strip()
    if "```" in text:
        start = text.find("```")
        fence_end = text.find("\n", start)
        body_start = fence_end + 1 if fence_end != -1 else start + 3
        end = text.find("```", body_start)
        text = text[body_start : end if end != -1 else len(text)].strip()
    if not text.startswith("{"):
        first, last = text.find("{"), text.rfind("}")
        if first != -1 and last > first:
            text = text[first : last + 1]
    return text


class LLMAdvisor:
    def __init__(self, provider: LLMProvider) -> None:
        self.provider = provider

    def analyze(self, model: ScriptModel, profile: UserProfile) -> list[LLMFinding]:
        prompt = build_advisor_prompt(model.raw, profile)
        raw = self.provider.complete(prompt, response_schema=ADVISOR_SCHEMA)
        data = json.loads(extract_json(raw))  # raises json.JSONDecodeError on bad JSON
        return LLMFindingsResponse.model_validate(data).findings  # raises ValidationError
