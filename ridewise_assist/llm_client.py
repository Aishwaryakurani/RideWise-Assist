"""Resilient OpenAI-compatible LLM client for NeoStats-hosted models."""

from __future__ import annotations

import random
import time
from typing import Any

from openai import APIConnectionError, APIError, APITimeoutError, AuthenticationError, OpenAI, RateLimitError

from ridewise_assist.config import Settings, get_settings


class LLMUnavailableError(RuntimeError):
    """Raised when the configured LLM endpoint is missing credentials, rate-limited, or unreachable."""

    def __init__(self, user_message: str, technical_detail: str = "") -> None:
        super().__init__(user_message)
        self.user_message = user_message
        self.technical_detail = technical_detail


class ResilientLLMClient:
    """Thin wrapper around the NeoStats OpenAI-compatible Chat Completions API."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._client: OpenAI | None = None

    def _get_client(self) -> OpenAI:
        current = get_settings()
        if not current.openai_api_key or current.openai_api_key == "your-neostats-api-key-here":
            raise LLMUnavailableError(
                "LLM API key is not configured. Copy `.env.example` to `.env` and set `OPENAI_API_KEY`.",
                "Missing OPENAI_API_KEY",
            )
        if self._client is None or current != self.settings:
            self.settings = current
            kwargs: dict[str, Any] = {
                "api_key": current.openai_api_key,
                "base_url": current.openai_base_url or "https://api.openai.com/v1",
                "timeout": current.llm_timeout_seconds,
                "max_retries": 0,  # Managed explicitly below for predictable backoff
            }
            self._client = OpenAI(**kwargs)
        return self._client

    def chat_completion(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.1,
    ) -> Any:
        """Call chat completions with bounded retries and clean error translation."""
        client = self._get_client()
        max_attempts = max(1, self.settings.llm_max_retries + 1)
        last_error: Exception | None = None

        include_reasoning_none = bool(tools)
        for attempt in range(max_attempts):
            try:
                kwargs: dict[str, Any] = {
                    "model": self.settings.openai_model,
                    "messages": messages,
                    "temperature": temperature,
                }
                if tools:
                    kwargs["tools"] = tools
                    kwargs["tool_choice"] = "auto"
                    if include_reasoning_none:
                        kwargs["reasoning_effort"] = "none"
                return client.chat.completions.create(**kwargs)
            except AuthenticationError as exc:
                raise LLMUnavailableError(
                    "LLM authentication failed. Verify the NeoStats `OPENAI_API_KEY` in `.env`.",
                    str(exc),
                ) from exc
            except (RateLimitError, APITimeoutError, APIConnectionError, APIError) as exc:
                last_error = exc
                status_code = getattr(exc, "status_code", None)
                # If a different model rejects reasoning_effort, retry once without it
                if (
                    include_reasoning_none
                    and status_code == 400
                    and "reasoning_effort" in str(exc)
                ):
                    include_reasoning_none = False
                    continue
                # Do not retry non-transient 4xx errors other than 429
                if isinstance(exc, APIError) and status_code is not None and 400 <= status_code < 500 and status_code != 429:
                    raise LLMUnavailableError(
                        f"LLM request rejected (HTTP {status_code}). Check `OPENAI_MODEL` and `OPENAI_BASE_URL`.",
                        str(exc),
                    ) from exc

                if attempt + 1 < max_attempts:
                    delay = min(6.0, (1.5 ** attempt) + random.uniform(0.1, 0.5))
                    time.sleep(delay)

        raise LLMUnavailableError(
            "The NeoStats LLM service is currently rate-limited or temporarily unreachable. "
            "Please wait a few seconds and try your question again.",
            str(last_error) if last_error else "Unknown LLM error",
        )
