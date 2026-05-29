"""Anthropic provider. SDK imported lazily."""

from __future__ import annotations

from typing import Any


class AnthropicProvider:
    name = "anthropic"

    def __init__(
        self, model: str, api_key: str | None = None, base_url: str | None = None
    ) -> None:
        self.model = model
        self._api_key = api_key
        self._base_url = base_url
        self._client: Any | None = None

    def _client_lazy(self) -> Any:
        if self._client is None:
            from anthropic import Anthropic

            kwargs: dict[str, Any] = {"api_key": self._api_key}
            if self._base_url:
                kwargs["base_url"] = self._base_url
            self._client = Anthropic(**kwargs)
        return self._client

    def complete(
        self,
        prompt: str,
        *,
        response_schema: dict[str, object] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> str:
        client = self._client_lazy()
        response = client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            temperature=temperature,
            messages=[{"role": "user", "content": prompt}],
        )
        block = response.content[0]
        return block.text if hasattr(block, "text") else str(block)
