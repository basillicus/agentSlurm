"""Hugging Face Inference provider. SDK imported lazily."""

from __future__ import annotations

from typing import Any


class HuggingFaceProvider:
    name = "huggingface"

    def __init__(
        self, model: str, api_key: str | None = None, base_url: str | None = None
    ) -> None:
        self.model = model
        self._api_key = api_key
        self._base_url = base_url
        self._client: Any | None = None

    def _client_lazy(self) -> Any:
        if self._client is None:
            from huggingface_hub import InferenceClient

            target = self._base_url or self.model
            kwargs: dict[str, Any] = {"token": self._api_key} if self._api_key else {}
            self._client = InferenceClient(model=target, **kwargs)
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
        response = client.chat_completion(
            messages=[{"role": "user", "content": prompt}],
            max_tokens=max_tokens,
            temperature=temperature,
        )
        return response.choices[0].message.content or ""
