"""LLM provider strategy: one `complete()` method, real strategy objects, no if/elif ladders
in business logic.

Errors *raise*. The previous implementation fabricated fake findings on API failure, which then
got surfaced to users and even "learned"; that is explicitly not done here.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class LLMProvider(Protocol):
    name: str
    model: str

    def complete(
        self,
        prompt: str,
        *,
        response_schema: dict[str, object] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> str: ...


def get_provider(
    name: str,
    *,
    model: str,
    api_key: str | None = None,
    base_url: str | None = None,
) -> LLMProvider:
    key = name.lower()
    if key == "fake":
        from agentslurm.llm.providers.fake import FakeLLMProvider

        return FakeLLMProvider(model=model)
    if key == "openai":
        from agentslurm.llm.providers.openai import OpenAIProvider

        return OpenAIProvider(model=model, api_key=api_key, base_url=base_url)
    if key == "ollama":
        from agentslurm.llm.providers.openai import OpenAIProvider

        return OpenAIProvider(
            model=model,
            api_key=api_key or "ollama",
            base_url=base_url or "http://localhost:11434/v1",
            name="ollama",
        )
    if key == "anthropic":
        from agentslurm.llm.providers.anthropic import AnthropicProvider

        return AnthropicProvider(model=model, api_key=api_key, base_url=base_url)
    if key == "huggingface":
        from agentslurm.llm.providers.huggingface import HuggingFaceProvider

        return HuggingFaceProvider(model=model, api_key=api_key, base_url=base_url)
    raise ValueError(
        f"Unknown LLM provider '{name}'. Choose from: fake, openai, ollama, anthropic, huggingface."
    )
