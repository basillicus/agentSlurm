"""Prompt templates and JSON response schemas for the LLM layer."""

from __future__ import annotations

from agentslurm.models.finding import UserProfile

_PROFILE_DESC = {
    UserProfile.BASIC: "a beginner HPC user",
    UserProfile.MEDIUM: "an intermediate HPC user",
    UserProfile.ADVANCED: "an advanced HPC user",
}

# JSON schema hint passed to providers that support structured output.
ADVISOR_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "rule_id": {"type": "string"},
                    "severity": {"type": "string", "enum": ["INFO", "WARNING", "ERROR"]},
                    "title": {"type": "string"},
                    "message": {"type": "string"},
                    "line": {"type": ["integer", "null"]},
                    "category": {"type": "string"},
                    "confidence": {"type": "number"},
                    "generalizable": {"type": "boolean"},
                },
                "required": ["severity", "title", "message"],
            },
        }
    },
    "required": ["findings"],
}


_CORRECTION_INSTRUCTIONS = {
    UserProfile.BASIC: (
        "Fix only what's needed for correctness and clarity. Keep the script simple."
    ),
    UserProfile.MEDIUM: "Fix all listed issues and apply common optimizations; keep it readable.",
    UserProfile.ADVANCED: "Apply all best practices and advanced optimizations.",
}


def build_correction_prompt(script: str, findings_summary: str, profile: UserProfile) -> str:
    return f"""You are an expert HPC/SLURM engineer. Produce a corrected version of this SLURM
script that resolves the findings below. {_CORRECTION_INSTRUCTIONS[profile]}

Add brief comments referencing the finding (e.g. "# Fix LUSTRE-001: ..."). Return ONLY the
corrected script in a single ```bash code block.

Findings:
{findings_summary}

Original script:
```bash
{script}
```
"""


def build_directive_prompt(question: str, script: str) -> str:
    return f"""You are an HPC/SLURM expert helping with a specific job script. Answer the user's
question concisely and practically.

Question: {question}

Script:
```bash
{script}
```
"""


def build_advisor_prompt(script: str, profile: UserProfile) -> str:
    return f"""You are an expert HPC and SLURM script analyzer. Analyze the script for issues,
optimizations, and best practices not already obvious from simple rules. The user is
{_PROFILE_DESC[profile]}.

Consider: resource allocation (memory/CPU/time/nodes), Lustre filesystem optimization, shell
robustness, performance bottlenecks, and security.

Mark a finding "generalizable": true only if it represents a reusable pattern that could be
encoded as a deterministic rule for any script (not specific to this script's literal paths).

Respond with ONLY a JSON object of this shape:
{{
  "findings": [
    {{
      "rule_id": "LLM-XXXX",
      "severity": "INFO|WARNING|ERROR",
      "title": "short title",
      "message": "explanation appropriate for the user level",
      "line": null,
      "category": "RESOURCE|LUSTRE|SHELL|PERFORMANCE|SECURITY|OTHER",
      "confidence": 0.0,
      "generalizable": false
    }}
  ]
}}

SLURM script:
{script}
"""
