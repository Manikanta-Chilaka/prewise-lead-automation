"""Application-level exceptions.

Each exception carries an HTTP status code and a stable machine-readable
error code so that API routes can translate failures into consistent JSON
responses without scattering status-code logic across the codebase.
"""


class AppError(Exception):
    """Base class for expected, handled application errors."""

    status_code: int = 500
    error_code: str = "internal_error"

    def __init__(self, message: str, *, error_code: str | None = None, status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        if error_code is not None:
            self.error_code = error_code
        if status_code is not None:
            self.status_code = status_code


class LeadNotFoundError(AppError):
    status_code = 404
    error_code = "lead_not_found"


class InvalidTransitionError(AppError):
    """Raised when code (or an API caller) attempts an illegal status change."""

    status_code = 409
    error_code = "invalid_status_transition"


class OptOutViolationError(AppError):
    """Raised when an automated message is attempted for an opted-out lead."""

    status_code = 409
    error_code = "lead_opted_out"


class AutomationBlockedError(AppError):
    """Raised when automation is not allowed for the lead's current state."""

    status_code = 409
    error_code = "automation_blocked"


class MessageLimitError(AppError):
    """Raised when the configured per-lead message limit has been reached."""

    status_code = 409
    error_code = "message_limit_reached"


class NormalizationError(AppError):
    """Raised when an incoming payload cannot be normalised into a lead."""

    status_code = 422
    error_code = "normalization_failed"


class AIConfigurationError(AppError):
    status_code = 500
    error_code = "ai_configuration_error"


class DatabaseUnavailableError(AppError):
    status_code = 503
    error_code = "database_unavailable"


# ---------------------------------------------------------------------------
# LLM-layer exceptions (plain exceptions; handled by the extractor)
# ---------------------------------------------------------------------------
class LLMError(Exception):
    """Base class for LLM client failures."""


class LLMTransientError(LLMError):
    """Temporary failure (timeout, rate limit, 5xx). Safe to retry."""


class LLMPermanentError(LLMError):
    """Non-retryable failure (bad request, authentication, invalid model)."""


class LLMOutputError(LLMError):
    """The model responded, but the response was not valid structured output."""
