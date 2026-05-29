"""Offline provider. Drives tests deterministically and powers `--provider fake` demos."""

from __future__ import annotations


class FakeLLMProvider:
    name = "fake"

    def __init__(self, model: str = "fake", responses: list[str] | None = None) -> None:
        self.model = model
        self._responses = list(responses or [])
        self.calls: list[str] = []

    def complete(
        self,
        prompt: str,
        *,
        response_schema: dict[str, object] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> str:
        self.calls.append(prompt)
        if self._responses:
            return self._responses.pop(0)
        return '{"findings": []}'
