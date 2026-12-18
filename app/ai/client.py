"""LLM client abstraction and the OpenAI-compatible implementation.

Only this module (and ``mock_client.py``) knows how to talk to a model
provider. Everything else in the application depends on the small
``LLMClient`` interface, which keeps the LLM integration isolated and makes
it trivial to swap providers or run offline.

NVIDIA NIM exposes an OpenAI-compatible Chat Completions API, so the same
client works for NVIDIA NIM, OpenAI, or any compatible endpoint by changing
``LLM_BASE_URL`` and ``LLM_MODEL``.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.ai.prompts import PromptTemplate, QualificationRequest
from app.config import Settings, get_settings
from app.core.exceptions import (
    AIConfigurationError,
    LLMPermanentError,
    LLMTransientError,
)


@dataclass
class LLMUsage:
    """Token usage reported by the provider (or estimated in mock mode)."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def __add__(self, other: "LLMUsage") -> "LLMUsage":
        return LLMUsage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
        )


@dataclass
class LLMResponse:
    """Raw text response from a model plus provenance for logging/evaluation."""

    text: str
    model: str
    usage: LLMUsage
    latency_ms: float


class LLMClient(ABC):
    """Minimal interface every LLM backend must implement."""

    model_name: str

    @abstractmethod
    def generate(self, request: QualificationRequest, prompt: PromptTemplate) -> LLMResponse:
        """Return the model's raw text answer for the qualification prompt."""

    @abstractmethod
    def repair(
        self,
        request: QualificationRequest,
        prompt: PromptTemplate,
        previous_output: str,
        validation_error: str,
    ) -> LLMResponse:
        """Ask the model to fix a response that failed JSON/schema validation."""


def estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 characters per token) used for mock usage only."""
    return max(1, len(text) // 4)


class OpenAICompatibleClient(LLMClient):
    """Calls an OpenAI-compatible ``/chat/completions`` endpoint."""

    def __init__(
        self,
        *,
        api_key: str | None,
        base_url: str,
        model: str,
        temperature: float = 0.0,
        timeout_seconds: float = 30.0,
        json_mode: bool = True,
    ) -> None:
        if not api_key:
            raise AIConfigurationError(
                "LLM_MODE=live requires LLM_API_KEY to be set in the environment or .env file."
            )
        # Imported lazily so mock mode works even if the openai package changes.
        from openai import OpenAI

        self.model_name = model
        self._temperature = temperature
        self._json_mode = json_mode
        self._client = OpenAI(api_key=api_key, base_url=base_url, timeout=timeout_seconds)

    def _chat_completion(self, messages: list[dict[str, str]]) -> LLMResponse:
        # Imports are local to keep module import cheap and to make the set of
        # handled exceptions explicit.
        from openai import (
            APIConnectionError,
            APIStatusError,
            APITimeoutError,
            AuthenticationError,
            BadRequestError,
            InternalServerError,
            NotFoundError,
            PermissionDeniedError,
            RateLimitError,
            UnprocessableEntityError,
        )

        request_kwargs: dict = {
            "model": self.model_name,
            "messages": messages,
            "temperature": self._temperature,
        }
        if self._json_mode:
            request_kwargs["response_format"] = {"type": "json_object"}

        started = time.perf_counter()
        try:
            try:
                response = self._client.chat.completions.create(**request_kwargs)
            except BadRequestError as exc:
                # Some OpenAI-compatible servers do not support response_format.
                if self._json_mode and "response_format" in str(exc).lower():
                    request_kwargs.pop("response_format", None)
                    response = self._client.chat.completions.create(**request_kwargs)
                else:
                    raise
        except (RateLimitError, APITimeoutError, APIConnectionError, InternalServerError) as exc:
            raise LLMTransientError(f"Transient LLM error: {exc}") from exc
        except (
            AuthenticationError,
            PermissionDeniedError,
            NotFoundError,
            BadRequestError,
            UnprocessableEntityError,
            APIStatusError,
        ) as exc:
            raise LLMPermanentError(f"Permanent LLM error: {exc}") from exc
        except Exception as exc:  # network errors, SDK errors, etc.
            raise LLMPermanentError(f"Unexpected LLM client error: {exc}") from exc

        latency_ms = (time.perf_counter() - started) * 1000
        choices = getattr(response, "choices", None) or []
        content = choices[0].message.content if choices else None
        if not content or not content.strip():
            raise LLMTransientError("LLM returned an empty response.")

        raw_usage = getattr(response, "usage", None)
        usage = LLMUsage(
            prompt_tokens=int(getattr(raw_usage, "prompt_tokens", 0) or 0),
            completion_tokens=int(getattr(raw_usage, "completion_tokens", 0) or 0),
            total_tokens=int(getattr(raw_usage, "total_tokens", 0) or 0),
        )
        model_used = getattr(response, "model", None) or self.model_name
        return LLMResponse(text=content, model=model_used, usage=usage, latency_ms=latency_ms)

    def generate(self, request: QualificationRequest, prompt: PromptTemplate) -> LLMResponse:
        return self._chat_completion(prompt.build_messages(request))

    def repair(
        self,
        request: QualificationRequest,
        prompt: PromptTemplate,
        previous_output: str,
        validation_error: str,
    ) -> LLMResponse:
        messages = prompt.build_repair_messages(request, previous_output, validation_error)
        return self._chat_completion(messages)


def build_ai_client(settings: Settings | None = None) -> LLMClient:
    """Create the configured LLM client (live provider or deterministic mock)."""
    settings = settings or get_settings()
    if settings.llm_mode == "live":
        return OpenAICompatibleClient(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            temperature=settings.llm_temperature,
            timeout_seconds=settings.llm_timeout_seconds,
            json_mode=settings.llm_json_mode,
        )

    from app.ai.mock_client import MockLLMClient

    return MockLLMClient(prompt_version=settings.prompt_version)
