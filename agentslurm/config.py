"""Run configuration and the small parsers that turn CLI strings into typed values."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from agentslurm.models.finding import UserProfile

_PROFILE_ALIASES = {
    "basic": UserProfile.BASIC,
    "medium": UserProfile.MEDIUM,
    "advanced": UserProfile.ADVANCED,
}


def parse_profile(value: str) -> UserProfile:
    try:
        return _PROFILE_ALIASES[value.strip().lower()]
    except KeyError:
        raise ValueError(
            f"Invalid profile '{value}'. Choose from: Basic, Medium, Advanced."
        ) from None


def parse_focus(value: str | None) -> list[str]:
    if not value:
        return []
    return [c.strip().upper() for c in value.split(",") if c.strip()]


@dataclass
class RunConfig:
    profile: UserProfile = UserProfile.MEDIUM
    focus: list[str] = field(default_factory=list)
    output_format: str = "md"
    output_file: Path | None = None
    use_llm: bool = False
