"""Structured extraction: call the LLM client, validate JSON with Pydantic,
retry transient failures, attempt one repair, and fall back safely.

The extractor never raises for model/network problems. It always returns an
``ExtractionOutcome``; when extraction fails the result is an empty
``QualificationResult`` with very low confidence, which the router sends to
human review.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import ValidationError

from app.ai.client import LLMClient, LLMResponse, LLMUsage
from app.ai.prompts import PromptTemplate, QualificationRequest
from app.core.exceptions import LLMError, LLMOutputError, LLMTransientError
from app.schemas.qualification import QualificationResult, empty_qualification_result

FALLBACK_CONFIDENCE = 0.15

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


@dataclass
class ExtractionOutcome:
    """Result of the AI qualification step plus provenance for logs/evaluation."""

    result: QualificationResult
    prompt_version: str
    model: str
    used_fallback: bool = False
    repair_attempted: bool = False
    attempts: int = 0
    usage: LLMUsage = field(default_factory=LLMUsage)
    latency_ms: float = 0.0
    error: str | None = None
    raw_output: str | None = None


def parse_json_object(text: str) -> dict:
    """Parse a JSON object from model text, tolerating markdown fences/prose."""
    if not text or not text.strip():
        raise LLMOutputError("Empty response.")
    cleaned = _CODE_FENCE_RE.sub("", text.strip()).strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        # Some models wrap JSON in explanation text; try the outermost braces.
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            raise LLMOutputError("Response did not contain a JSON object.")
        try:
            data = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise LLMOutputError(f"Invalid JSON: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise LLMOutputError("JSON root must be an object.")
    return data


def validate_qualification_output(text: str) -> QualificationResult:
    """Parse and validate raw model text into a QualificationResult."""
    data = parse_json_object(text)
    try:
        return QualificationResult.model_validate(data)
    except ValidationError as exc:
        first_error = exc.errors()[0]
        location = ".".join(str(part) for part in first_error["loc"]) or "(root)"
        raise LLMOutputError(
            f"Schema validation failed at '{location}': {first_error['msg']}"
        ) from exc


def _call_with_retry(
    call: Callable[[], LLMResponse],
    *,
    max_retries: int,
    backoff_seconds: float,
    sleep: Callable[[float], None],
) -> tuple[LLMResponse, int]:
    """Call ``call`` retrying transient errors with exponential backoff.

    Returns the response and the number of attempts used. Permanent errors and
    exhausted retries raise an ``LLMError`` subclass.
    """
    attempts = 0
    last_error: Exception | None = None
    for attempt in range(max_retries + 1):
        attempts += 1
        try:
            return call(), attempts
        except LLMTransientError as exc:
            last_error = exc
            if attempt < max_retries and backoff_seconds > 0:
                sleep(backoff_seconds * (2 ** attempt))
    error = LLMTransientError(str(last_error) if last_error else "LLM call failed")
    error.attempts = attempts  # type: ignore[attr-defined]
    raise error


def extract_qualification(
    request: QualificationRequest,
    client: LLMClient,
    prompt: PromptTemplate,
    *,
    max_retries: int = 2,
    backoff_seconds: float = 0.5,
    sleep: Callable[[float], None] = time.sleep,
) -> ExtractionOutcome:
    """Run the full extraction pipeline for one lead.

    Steps:
    1. Call the LLM (transient failures are retried with backoff).
    2. Parse + validate the JSON with Pydantic.
    3. On invalid output, make ONE repair attempt.
    4. If anything still fails, return the safe fallback (low confidence).
    """
    started = time.perf_counter()
    total_usage = LLMUsage()
    attempts_used = 0
    model_name = client.model_name
    raw_output: str | None = None

    def fallback(error: str) -> ExtractionOutcome:
        return ExtractionOutcome(
            result=empty_qualification_result(confidence=FALLBACK_CONFIDENCE),
            prompt_version=prompt.version,
            model=model_name,
            used_fallback=True,
            repair_attempted=repair_attempted,
            attempts=attempts_used,
            usage=total_usage,
            latency_ms=(time.perf_counter() - started) * 1000,
            error=error,
            raw_output=raw_output,
        )

    repair_attempted = False

    # Step 1: initial generation (with retries on transient errors)
    try:
        response, used = _call_with_retry(
            lambda: client.generate(request, prompt),
            max_retries=max_retries,
            backoff_seconds=backoff_seconds,
            sleep=sleep,
        )
        attempts_used += used
        total_usage = total_usage + response.usage
        model_name = response.model or model_name
        raw_output = response.text
    except LLMError as exc:
        attempts_used += getattr(exc, "attempts", 1)
        return fallback(f"LLM generation failed: {exc}")

    # Step 2: validate structured output
    try:
        result = validate_qualification_output(raw_output)
        return ExtractionOutcome(
            result=result,
            prompt_version=prompt.version,
            model=model_name,
            used_fallback=False,
            repair_attempted=False,
            attempts=attempts_used,
            usage=total_usage,
            latency_ms=(time.perf_counter() - started) * 1000,
            raw_output=raw_output,
        )
    except LLMOutputError as first_error:
        validation_error = str(first_error)

    # Step 3: one repair attempt
    repair_attempted = True
    try:
        repair_response, used = _call_with_retry(
            lambda: client.repair(request, prompt, raw_output or "", validation_error),
            max_retries=max_retries,
            backoff_seconds=backoff_seconds,
            sleep=sleep,
        )
        attempts_used += used
        total_usage = total_usage + repair_response.usage
        model_name = repair_response.model or model_name
        raw_output = repair_response.text
    except LLMError as exc:
        attempts_used += getattr(exc, "attempts", 1)
        return fallback(f"LLM repair failed after output error '{validation_error}': {exc}")

    try:
        result = validate_qualification_output(raw_output)
        return ExtractionOutcome(
            result=result,
            prompt_version=prompt.version,
            model=model_name,
            used_fallback=False,
            repair_attempted=True,
            attempts=attempts_used,
            usage=total_usage,
            latency_ms=(time.perf_counter() - started) * 1000,
            raw_output=raw_output,
        )
    except LLMOutputError as second_error:
        return fallback(f"LLM output invalid after repair: {second_error}")
