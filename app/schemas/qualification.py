"""Structured qualification schema returned by the AI layer.

The LLM is asked to return JSON that matches :class:`QualificationResult`.
Pydantic validates that JSON: wrong enum values, out-of-range confidence or
over-long text make validation fail, which triggers the extractor's single
repair attempt and, if that also fails, the safe fallback.
"""

import re
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
PHONE_ALLOWED = re.compile(r"^[+()\-\s\d.]+$")


class ServiceType(str, Enum):
    WEB_DEVELOPMENT = "web_development"
    MOBILE_APP = "mobile_app"
    AI_AUTOMATION = "ai_automation"
    CLOUD_DEVOPS = "cloud_devops"
    DATA_ANALYTICS = "data_analytics"
    UI_UX = "ui_ux"
    DIGITAL_MARKETING = "digital_marketing"
    CYBERSECURITY = "cybersecurity"
    OTHER = "other"
    UNKNOWN = "unknown"


class BudgetBand(str, Enum):
    """Normalised budget fit used by the deterministic scoring rubric."""

    HIGH = "high"       # >= INR 5,00,000 (~USD 6,000)
    MEDIUM = "medium"   # INR 1,50,000 - 5,00,000
    LOW = "low"         # < INR 1,50,000 or explicitly "low budget"
    UNKNOWN = "unknown"


class TimelineBand(str, Enum):
    """Normalised urgency used by the deterministic scoring rubric."""

    IMMEDIATE = "immediate"  # <= 2 weeks
    SHORT = "short"          # 2 weeks - 2 months
    LONG = "long"            # > 2 months / no rush
    UNKNOWN = "unknown"


class AuthorityLevel(str, Enum):
    DECISION_MAKER = "decision_maker"
    INFLUENCER = "influencer"
    UNKNOWN = "unknown"


class ContactPreference(str, Enum):
    EMAIL = "email"
    PHONE = "phone"
    WHATSAPP = "whatsapp"
    INSTAGRAM_DM = "instagram_dm"
    UNKNOWN = "unknown"


class Intent(str, Enum):
    NEW_PROJECT = "new_project"
    GENERAL_INQUIRY = "general_inquiry"
    PARTNERSHIP_OR_VENDOR = "partnership_or_vendor"
    JOB_OR_INTERNSHIP = "job_or_internship"
    SUPPORT_OR_COMPLAINT = "support_or_complaint"
    SPAM = "spam"
    OPT_OUT = "opt_out"
    UNKNOWN = "unknown"


SENSITIVITY_TYPES = ("legal", "complaint", "abusive", "human_request", "other")

# Field names that may appear in ``missing_critical_info``.
CRITICAL_INFO_FIELDS = (
    "contact",
    "business_requirement",
    "service_required",
    "budget",
    "timeline",
)

OPTIONAL_TEXT_FIELDS = (
    "customer_name",
    "email",
    "phone",
    "company_name",
    "company_location",
    "business_requirement",
    "budget",
    "timeline",
    "sensitivity_type",
    "notes",
)


class QualificationResult(BaseModel):
    """Validated output of the AI qualification step.

    Every field is optional or has an explicit ``unknown`` value: the model
    must never invent information that the customer did not provide.
    """

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    customer_name: str | None = Field(default=None, max_length=120)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    company_name: str | None = Field(default=None, max_length=200)
    company_location: str | None = Field(default=None, max_length=120)
    business_requirement: str | None = Field(default=None, max_length=1000)
    service_required: ServiceType = ServiceType.UNKNOWN

    # Raw text exactly as stated by the customer + normalised band.
    budget: str | None = Field(default=None, max_length=200)
    budget_band: BudgetBand = BudgetBand.UNKNOWN
    timeline: str | None = Field(default=None, max_length=200)
    timeline_band: TimelineBand = TimelineBand.UNKNOWN

    decision_authority: AuthorityLevel = AuthorityLevel.UNKNOWN
    contact_preference: ContactPreference = ContactPreference.UNKNOWN
    intent: Intent = Intent.UNKNOWN
    missing_critical_info: list[str] = Field(default_factory=list)

    # Safety flags
    is_sensitive: bool = False
    sensitivity_type: str | None = None
    is_opt_out: bool = False
    is_spam: bool = False
    prompt_injection_detected: bool = False

    # 0.0 - 1.0: how confident the extraction is that the fields are correct.
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    notes: str | None = Field(default=None, max_length=500)

    @field_validator(*OPTIONAL_TEXT_FIELDS, mode="before")
    @classmethod
    def blank_strings_become_none(cls, value):
        if isinstance(value, str):
            cleaned = value.strip()
            if not cleaned or cleaned.lower() in {"null", "none", "n/a", "na", "unknown", "-"}:
                return None
            return cleaned
        return value

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        return cleaned if EMAIL_PATTERN.match(cleaned) else None

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not PHONE_ALLOWED.match(cleaned):
            return None
        digits = re.sub(r"\D", "", cleaned)
        return cleaned if 7 <= len(digits) <= 15 else None

    @field_validator("sensitivity_type")
    @classmethod
    def validate_sensitivity_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        return cleaned if cleaned in SENSITIVITY_TYPES else "other"

    @field_validator("missing_critical_info")
    @classmethod
    def clean_missing_info(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            name = str(item).strip().lower()
            if name in CRITICAL_INFO_FIELDS and name not in cleaned:
                cleaned.append(name)
        return cleaned

    @model_validator(mode="after")
    def enforce_consistency(self) -> "QualificationResult":
        # A band must be backed by raw text. If the model produced a band
        # without quoting the customer's budget/timeline, ignore the band.
        if self.budget is None:
            self.budget_band = BudgetBand.UNKNOWN
        if self.timeline is None:
            self.timeline_band = TimelineBand.UNKNOWN

        if self.is_sensitive and not self.sensitivity_type:
            self.sensitivity_type = "other"
        if not self.is_sensitive:
            self.sensitivity_type = None

        # An explicit opt-out always overrides a "sensitive" classification.
        if self.is_opt_out:
            self.intent = Intent.OPT_OUT

        return self


def empty_qualification_result(confidence: float = 0.0) -> QualificationResult:
    """Safe fallback result: nothing extracted, nothing invented."""
    return QualificationResult(
        confidence=confidence,
        missing_critical_info=["contact", "business_requirement", "service_required", "budget", "timeline"],
    )
