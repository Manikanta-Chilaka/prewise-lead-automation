"""Deterministic text-signal extraction helpers.

Two consumers rely on this module:

1. ``MockLLMClient`` - the offline, rule-based stand-in for a real LLM. It
   produces a structured qualification result from the customer message.
2. ``qualification service`` - when the live LLM leaves a budget/timeline band
   empty even though it quoted the raw text, the same parsers fill the band
   deterministically so scoring never depends on the model for arithmetic.

Nothing here calls an LLM or the network. The functions are deliberately
simple, readable regexes so that behaviour is explainable in an interview.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.security import check_text_guardrails, sanitize_message
from app.schemas.qualification import (
    AuthorityLevel,
    BudgetBand,
    ContactPreference,
    Intent,
    ServiceType,
    TimelineBand,
)

# ---------------------------------------------------------------------------
# Contact parsing
# ---------------------------------------------------------------------------
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
PHONE_CANDIDATE_RE = re.compile(r"(?<![\w@.])\+?\(?\d[\d\s().\-]{7,18}\d(?![\w@])")


def normalize_phone(raw: str | None) -> str | None:
    """Normalise a phone number to a compact ``+country...`` string.

    Indian numbers (10 digits starting 6-9, or with 91 / 0 prefix) are stored
    as ``+91XXXXXXXXXX``. Other numbers keep their digits with a leading ``+``.
    Returns ``None`` when the number is implausible.
    """
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    if not 8 <= len(digits) <= 15:
        return None
    if len(digits) == 10 and digits[0] in "6789":
        return "+91" + digits
    if len(digits) == 11 and digits.startswith("0"):
        return "+91" + digits[1:]
    if len(digits) == 12 and digits.startswith("91") and digits[2] in "6789":
        return "+91" + digits[2:]
    return "+" + digits


def phone_match_key(phone: str | None) -> str | None:
    """Key used for duplicate detection: the last 10 digits."""
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    return digits[-10:] if len(digits) >= 10 else digits or None


def extract_email(text: str) -> str | None:
    match = EMAIL_RE.search(text)
    return match.group(0).lower() if match else None


def extract_phone(text: str) -> str | None:
    for match in PHONE_CANDIDATE_RE.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if 10 <= len(digits) <= 13:
            normalized = normalize_phone(match.group(0))
            if normalized:
                return normalized
    return None


# ---------------------------------------------------------------------------
# Name extraction
# ---------------------------------------------------------------------------
NON_NAME_WORDS = {
    "Founder", "Co-founder", "Owner", "CEO", "CTO", "Director", "Manager", "Team",
    "Sales", "Support", "Here", "This", "That", "Please", "Need", "Looking",
    "Website", "Mobile", "Cloud", "Data", "Interested", "Just", "From", "With",
    "The", "A", "An", "Hi", "Hello", "Hey", "Thanks", "Regards", "Best",
    "We", "Our", "Your", "Not", "And", "For", "Have", "Want", "Would",
}

_NAME_PATTERNS = [
    # "My name is Rahul Sharma", "my name is rahul"
    re.compile(r"\bmy name is\s+([A-Za-z][a-z]+(?:\s+[A-Za-z][a-z]+){0,2})", re.IGNORECASE),
    re.compile(r"\bname\s*[:\-]\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})"),
    # "I am Priya", "I'm Rahul Sharma", "This is Rohan"
    re.compile(r"\b(?:i am|i'm|this is)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})", re.IGNORECASE),
    # "Priya here"
    re.compile(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s+here\b"),
    # "Mera naam Priya hai", "mera naam rahul hai"
    re.compile(r"\b(?:mera naam|mera nam|naam)\s+([A-Za-z][a-z]+(?:\s+[A-Za-z][a-z]+)?)\s+(?:hai|h)\b", re.IGNORECASE),
    # "Main Rahul bol raha hoon", "Main Priya hu"
    re.compile(
        r"\b(?:main|mai|mein)\s+([A-Z][a-z]+)\s+(?:bol raha|bol rahi|baat kar raha|baat kar rahi|hu\b|hoon\b)",
        re.IGNORECASE,
    ),
]

_SIGN_OFF_RE = re.compile(
    r"(?:thanks(?:\s+and\s+regards)?|thank you|regards|best regards|best|cheers|dhanyavaad)"
    r"[,!.\s]+(?:[-—]\s*)?([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s*[.!]?\s*$",
    re.IGNORECASE,
)


def _clean_name_candidate(candidate: str) -> str | None:
    words = candidate.strip().split()
    # Drop trailing non-name words like "from", "here".
    while words and words[-1].lower() in {"from", "at", "here", "hai", "h", "hoon", "hu"}:
        words.pop()
    if not words:
        return None
    if words[0] in NON_NAME_WORDS or words[0].lower() in {w.lower() for w in NON_NAME_WORDS}:
        return None
    if any(word.lower() in {"looking", "interested", "need", "needed", "planning", "trying"} for word in words):
        return None
    return " ".join(word.capitalize() if word.islower() else word for word in words)


def extract_name(text: str) -> str | None:
    for pattern in _NAME_PATTERNS:
        match = pattern.search(text)
        if match:
            candidate = _clean_name_candidate(match.group(1))
            if candidate:
                return candidate
    sign_off = _SIGN_OFF_RE.search(text.strip())
    if sign_off:
        return _clean_name_candidate(sign_off.group(1))
    return None


# ---------------------------------------------------------------------------
# Company extraction
# ---------------------------------------------------------------------------
_COMPANY_SUFFIX_CORE = (
    r"Pvt\.?\s*Ltd\.?|Private\s+Limited|Pvt\.?\s*Limited|Limited|Ltd\.?|LLP|Inc\.?|Corp\.?|Corporation|"
    r"Industries|Enterprises|Solutions|Technologies|Technology|Tech|Logistics|Exports|Textiles|Foods|Retail|"
    r"Motors|Realty|Clinic|Hospital|Academy|Institute|Studio|Studios|Labs|Restaurant|Traders|Agencies|"
    r"Associates|Consulting|Builders|Infra|Infrastructure|Pharma|Hospitality|Media|Systems|Software|Bank|"
    r"Finance|Group|Bakery|Cafe|Hotel|Resorts|Store|Mart|Opticals|Diagnostics|Travels|Interiors|Fashions|"
    r"Jewellers|Fitness|Agro|Dairy|Beverages|Publications"
)
COMPANY_SUFFIX = r"(?i:" + _COMPANY_SUFFIX_CORE + r")"

# A single suffix word on its own ("Labs", "Tech") is never a company name.
_SUFFIX_WORD_TOKENS = {
    "pvt", "ltd", "limited", "private", "llp", "inc", "corp", "corporation", "industries",
    "enterprises", "solutions", "technologies", "technology", "tech", "logistics", "exports",
    "textiles", "foods", "retail", "motors", "realty", "clinic", "hospital", "academy", "institute",
    "studio", "studios", "labs", "restaurant", "traders", "agencies", "associates", "consulting",
    "builders", "infra", "infrastructure", "pharma", "hospitality", "media", "systems", "software",
    "bank", "finance", "group", "bakery", "cafe", "hotel", "resorts", "store", "mart", "opticals",
    "diagnostics", "travels", "interiors", "fashions", "jewellers", "fitness", "agro", "dairy",
    "beverages", "publications",
}

_COMPANY_PATTERNS = [
    # "I run Sharma Textiles", "founder of Zeta Labs", "from Mehta Logistics Pvt Ltd"
    re.compile(
        r"\b(?i:i run|i own|we run|we own|founder of|co[- ]?founder of|director of|ceo of|cto of|owner of|"
        r"partner at|from|at)\s+((?:[A-Z][\w&.'-]*\s+){0,4}" + COMPANY_SUFFIX + r")"
    ),
    # "I work at Infosys", "We are Mehta Logistics"
    re.compile(
        r"\b(?i:i work at|i work for|working at|working for|we are|we're)\s+"
        r"([A-Z][\w&.'-]*(?:\s+[A-Z][\w&.'-]*){0,3})"
    ),
    # "company: Mehta Logistics", "our company is Bright Future Academy"
    re.compile(
        r"\b(?i:our company(?:\s+is|\s+name is)?|company(?:\s+name)?|firm(?:\s+name)?|organisation|organization)"
        r"\s*(?i:is|:|-)?\s+([A-Z][\w&.'-]*(?:\s+[A-Z][\w&.'-]*){0,4})"
    ),
    # "a bakery called Sweet Crumbs"
    re.compile(r"\b(?i:called|named)\s+([A-Z][\w&.'-]*(?:\s+[A-Z][\w&.'-]*){0,4})"),
    # Hinglish: "meri company ka naam Zeta Labs hai"
    re.compile(
        r"\b(?i:meri|hamari|humari)\s+(?i:company|firm|dukaan|shop|business)\s+(?i:ka naam\s+)?"
        r"([A-Z][\w&.'-]*(?:\s+[A-Z][\w&.'-]*){0,3})"
    ),
    # Hinglish: "Main Zeta Labs se Rahul bol raha hoon"
    re.compile(r"\b([A-Z][\w&.'-]*(?:\s+[A-Z][\w&.'-]*){0,3})\s+(?i:se)\s+(?i:bol|baat|hu\b|hoon\b)"),
    # Fallback: any capitalised phrase ending in a company suffix
    re.compile(r"((?:[A-Z][\w&.'-]*\s+){0,4}" + COMPANY_SUFFIX + r")"),
]

_COMPANY_LEADING_STOPWORDS = {"The", "Our", "My", "We", "A", "An", "This", "That", "Your", "Their", "Its"}


def _clean_company_candidate(candidate: str) -> str | None:
    words = candidate.strip().strip(".,!").split()
    while words and words[0] in _COMPANY_LEADING_STOPWORDS:
        words.pop(0)
    if not words:
        return None
    # A bare suffix word ("Labs", "Tech") is not a company name.
    if len(words) == 1 and words[0].lower() in _SUFFIX_WORD_TOKENS:
        return None
    return " ".join(words)


def extract_company(text: str) -> str | None:
    for index, pattern in enumerate(_COMPANY_PATTERNS):
        match = pattern.search(text)
        if not match:
            continue
        candidate = _clean_company_candidate(match.group(1))
        if not candidate:
            continue
        # Pattern 1 (verb + name) must not swallow a location or a person.
        if index == 1 and candidate.split()[0] in {"Looking", "Interested", "Planning", "Trying", "Based"}:
            continue
        return candidate
    return None


# ---------------------------------------------------------------------------
# Location extraction
# ---------------------------------------------------------------------------
CITIES = [
    "New Delhi", "Bengaluru", "Bangalore", "Mumbai", "Pune", "Delhi", "Noida", "Gurgaon", "Gurugram",
    "Faridabad", "Hyderabad", "Chennai", "Kolkata", "Ahmedabad", "Jaipur", "Surat", "Indore", "Kochi",
    "Cochin", "Coimbatore", "Chandigarh", "Lucknow", "Nagpur", "Bhopal", "Patna", "Visakhapatnam",
    "Vijayawada", "Mysore", "Mysuru", "Dehradun", "Goa", "Kerala", "Tamil Nadu", "Karnataka",
    "Maharashtra", "Telangana", "Gujarat", "Rajasthan", "Punjab", "Haryana", "Uttar Pradesh",
    "Dubai", "Abu Dhabi", "Sharjah", "Singapore", "London", "Manchester", "New York", "San Francisco",
    "Austin", "Texas", "California", "Toronto", "Vancouver", "Sydney", "Melbourne", "Berlin", "Munich",
    "Frankfurt", "Amsterdam", "Paris", "Riyadh", "Doha", "Muscat", "Nairobi", "Lagos", "Johannesburg",
    "Dhaka", "Colombo", "Kathmandu",
]
_CITY_ALTERNATION = "|".join(re.escape(city) for city in sorted(CITIES, key=len, reverse=True))
_CITY_PREPOSITION_RE = re.compile(
    r"\b(?:based in|located in|headquartered in|operating from|office in|we are in|we're in|from|in)\s+("
    + _CITY_ALTERNATION
    + r")\b",
    re.IGNORECASE,
)
_CITY_ANY_RE = re.compile(r"\b(" + _CITY_ALTERNATION + r")\b", re.IGNORECASE)
_CITY_CANONICAL = {city.lower(): city for city in CITIES}


def extract_location(text: str) -> str | None:
    for pattern in (_CITY_PREPOSITION_RE, _CITY_ANY_RE):
        match = pattern.search(text)
        if match:
            return _CITY_CANONICAL.get(match.group(1).lower(), match.group(1))
    return None


# ---------------------------------------------------------------------------
# Service extraction
# ---------------------------------------------------------------------------
SERVICE_PATTERNS_GUARDED: list[tuple[ServiceType, list[str]]] = [
    (ServiceType.MOBILE_APP, [
        r"\bmobile apps?\b", r"\bmobile applications?\b", r"\bandroid\b", r"\bios app\b", r"\bflutter\b",
        r"\breact native\b", r"\bapp development\b", r"\bapp developers?\b", r"\bapp banwa\w*\b",
        r"\bapp chahiye\b", r"\bapp banani\b", r"\bapp banana\b", r"\bapp develop\w*\b", r"\bapna app\b",
        r"\bapp banwani\b", r"\bapp banwana\b",
    ]),
    (ServiceType.AI_AUTOMATION, [
        r"\bai\b", r"\ba\.i\.\b", r"\bartificial intelligence\b", r"\bmachine learning\b", r"\bml model\b",
        r"\bchatbots?\b", r"\bchat bots?\b", r"\bwhatsapp bots?\b", r"\bvoice bots?\b", r"\bvoice agents?\b",
        r"\bllms?\b", r"\bgpt\b", r"\bopenai\b", r"\brag\b", r"\bautomations?\b", r"\bautomate\b",
        r"\bautomating\b", r"\bai agents?\b", r"\blead automation\b", r"\bsales bots?\b",
        r"\bworkflow automation\b", r"\bai se\b", r"\bautomation chahiye\b", r"\bchatbot chahiye\b",
        r"\bchatbot banwa\w*\b", r"\bautomate karna\b", r"\bautomation karna\b", r"\bauto[- ]?reply\b",
        r"\bcrm automation\b",
    ]),
    (ServiceType.CLOUD_DEVOPS, [
        r"\bcloud\b", r"\baws\b", r"\bazure\b", r"\bgcp\b", r"\bgoogle cloud\b", r"\bdevops\b",
        r"\bkubernetes\b", r"\bk8s\b", r"\bdocker\b", r"\bterraform\b", r"\bci/cd\b", r"\bcicd\b",
        r"\bcloud migration\b", r"\bserver migration\b", r"\binfrastructure\b", r"\bserver setup\b",
        r"\bhosting setup\b", r"\bdeploy\w*\b", r"\baws migration\b", r"\bcloud setup\b",
    ]),
    (ServiceType.DATA_ANALYTICS, [
        r"\bdata analytics\b", r"\bdata analysis\b", r"\banalytics\b", r"\bdashboards?\b", r"\bpower ?bi\b",
        r"\btableau\b", r"\blooker\b", r"\bdata pipelines?\b", r"\betl\b", r"\bdata warehouse\b",
        r"\breporting\b", r"\bbi tool\b", r"\bdata visuali[sz]ation\b", r"\bdata science\b",
        r"\bmis reports?\b", r"\bsales dashboard\b", r"\bdata dashboard\b",
    ]),
    (ServiceType.CYBERSECURITY, [
        r"\bcyber ?security\b", r"\bsecurity audit\b", r"\bpenetration test\w*\b", r"\bpen ?test\w*\b",
        r"\bvapt\b", r"\bvulnerabilit\w*\b", r"\biso 27001\b", r"\bsecurity testing\b", r"\bethical hack\w*\b",
        r"\bdata protection audit\b", r"\bsecurity assessment\b",
    ]),
    (ServiceType.UI_UX, [
        r"\bui/ux\b", r"\bui ux\b", r"\bux design\w*\b", r"\bui design\w*\b", r"\bui redesign\b",
        r"\bux redesign\b", r"\bwireframes?\b", r"\bfigma\b", r"\buser experience\b", r"\bdesign system\b",
        r"\bproduct design\b", r"\binterface design\b",
    ]),
    (ServiceType.DIGITAL_MARKETING, [
        r"\bseo\b", r"\bdigital marketing\b", r"\bgoogle ads?\b", r"\bmeta ads?\b", r"\bfacebook ads?\b",
        r"\binstagram ads?\b", r"\bsocial media marketing\b", r"\bsocial media\b", r"\bppc\b", r"\bbranding\b",
        r"\bcontent marketing\b", r"\bemail marketing\b", r"\bperformance marketing\b", r"\bmarketing\b",
    ]),
    (ServiceType.WEB_DEVELOPMENT, [
        r"\bweb ?sites?\b", r"\bweb apps?\b", r"\bweb applications?\b", r"\bweb development\b",
        r"\bweb developers?\b", r"\be-?commerce\b", r"\bonline store\b", r"\blanding pages?\b",
        r"\bshopify\b", r"\bwordpress\b", r"\bweb portals?\b", r"\bwebsite banwa\w*\b",
        r"\bwebsite chahiye\b", r"\bwebsite banani\b", r"\bwebsite banana\b", r"\bwebsite banao\b",
        r"\bsite chahiye\b", r"\bnext\.?js\b", r"\breact\b", r"\bnode\.?js\b", r"\bwebsite redesign\b",
        r"\bwebsite develop\w*\b", r"\bweb develop\w*\b", r"\bweb designing\b", r"\bwebsite\b",
    ]),
]

SERVICE_PATTERNS_BASIC: list[tuple[ServiceType, list[str]]] = [
    (ServiceType.MOBILE_APP, [r"\bmobile app\b", r"\bandroid app\b", r"\bios app\b", r"\bapp development\b"]),
    (ServiceType.AI_AUTOMATION, [r"\bai\b", r"\bchatbot\b", r"\bautomation\b", r"\bmachine learning\b"]),
    (ServiceType.CLOUD_DEVOPS, [r"\bcloud\b", r"\baws\b", r"\bazure\b", r"\bdevops\b"]),
    (ServiceType.DATA_ANALYTICS, [r"\bdata analytics\b", r"\bdashboard\b", r"\banalytics\b"]),
    (ServiceType.CYBERSECURITY, [r"\bcybersecurity\b", r"\bsecurity audit\b"]),
    (ServiceType.UI_UX, [r"\bui/ux\b", r"\bui design\b", r"\bux design\b"]),
    (ServiceType.DIGITAL_MARKETING, [r"\bseo\b", r"\bdigital marketing\b", r"\bsocial media marketing\b", r"\bgoogle ads\b"]),
    (ServiceType.WEB_DEVELOPMENT, [r"\bwebsite\b", r"\bweb development\b", r"\bweb app\b", r"\be-commerce\b", r"\becommerce\b", r"\blanding page\b"]),
]


def extract_service(text: str, *, mode: str = "guarded") -> ServiceType:
    table = SERVICE_PATTERNS_BASIC if mode == "basic" else SERVICE_PATTERNS_GUARDED
    for service, patterns in table:
        for pattern in patterns:
            if re.search(pattern, text, re.IGNORECASE):
                return service
    return ServiceType.UNKNOWN


# ---------------------------------------------------------------------------
# Budget parsing
# ---------------------------------------------------------------------------
BUDGET_HIGH_THRESHOLD_INR = 500_000
BUDGET_MEDIUM_THRESHOLD_INR = 150_000
USD_TO_INR = 83.0

_MONEY_RE = re.compile(
    r"(?P<cur>₹|rs\.?\s*|inr\s*|\$\s*|usd\s*)?"
    r"(?P<n1>\d[\d,]*(?:\.\d+)?)"
    r"(?:\s*(?:-|–|to)\s*(?P<n2>\d[\d,]*(?:\.\d+)?))?"
    r"\s*(?P<unit>lakhs?|lacs?|crores?|cr\b|k\b|thousand\b|millions?|mn\b)?",
    re.IGNORECASE,
)
_BUDGET_KEYWORD_NUMBER_RE = re.compile(
    r"\b(?:budget|bajet|bajat|spend|spending|invest)\b[^\d]{0,20}(?:rs\.?\s*|inr\s*|₹\s*|\$\s*)?(\d[\d,]{2,8})\b",
    re.IGNORECASE,
)
_LOW_BUDGET_RE = re.compile(
    r"\b(?:low budget|budget (?:is )?(?:low|kam|tight|small|bahut kam)|tight budget|small budget|"
    r"kam budget|budget kam|budget bahut kam|cheap|budget nahi|no budget|zero budget|"
    r"free me|free mein|not much budget|limited budget)\b",
    re.IGNORECASE,
)


def _to_inr(amount: float, unit: str | None, currency: str | None) -> float:
    multiplier = 1.0
    if unit:
        unit_lower = unit.lower()
        if unit_lower.startswith(("lakh", "lac")):
            multiplier = 100_000
        elif unit_lower.startswith("crore") or unit_lower == "cr":
            multiplier = 10_000_000
        elif unit_lower in {"k", "thousand"}:
            multiplier = 1_000
        elif unit_lower.startswith(("million", "mn")):
            multiplier = 1_000_000
    value = amount * multiplier
    if currency and ("$" in currency or "usd" in currency.lower()):
        value *= USD_TO_INR
    return value


def budget_band_from_inr(value: float) -> BudgetBand:
    if value >= BUDGET_HIGH_THRESHOLD_INR:
        return BudgetBand.HIGH
    if value >= BUDGET_MEDIUM_THRESHOLD_INR:
        return BudgetBand.MEDIUM
    return BudgetBand.LOW


def _parse_number(raw: str) -> float | None:
    try:
        return float(raw.replace(",", ""))
    except ValueError:
        return None


def extract_budget(text: str) -> tuple[str | None, BudgetBand]:
    """Return ``(raw_quote, band)`` from the customer message."""
    for match in _MONEY_RE.finditer(text):
        currency = match.group("cur")
        unit = match.group("unit")
        if not currency and not unit:
            continue
        first = _parse_number(match.group("n1"))
        if first is None:
            continue
        second = _parse_number(match.group("n2")) if match.group("n2") else None
        amount = (first + second) / 2 if second is not None else first
        # Ignore tiny numbers such as "5k users" unless a currency was given.
        if not currency and amount < 1 and not unit:
            continue
        value = _to_inr(amount, unit, currency)
        if value < 1_000:
            continue
        raw_quote = match.group(0).strip(" ,.")
        return raw_quote, budget_band_from_inr(value)

    keyword_match = _BUDGET_KEYWORD_NUMBER_RE.search(text)
    if keyword_match:
        amount = _parse_number(keyword_match.group(1))
        if amount is not None and amount >= 1_000:
            return keyword_match.group(0).strip(), budget_band_from_inr(amount)

    low_match = _LOW_BUDGET_RE.search(text)
    if low_match:
        return low_match.group(0).strip(), BudgetBand.LOW

    return None, BudgetBand.UNKNOWN


# ---------------------------------------------------------------------------
# Timeline parsing
# ---------------------------------------------------------------------------
_NO_RUSH_PATTERNS = [
    r"\bno rush\b", r"\bno hurry\b", r"\bnot urgent\b", r"\bno urgency\b", r"\bnot in a hurry\b",
    r"\bjust (?:planning|browsing|researching|exploring)\b", r"\bplanning phase\b", r"\bexploring options\b",
    r"\blong[- ]term\b", r"\bnext year\b", r"\bnext quarter\b", r"\blater this year\b",
    r"\bby (?:the )?end of (?:the )?year\b", r"\bby year end\b", r"\bsometime next\b", r"\bsometime later\b",
    r"\bsoch rahe\b", r"\babhi plan\b", r"\bagle saal\b", r"\bnext saal\b", r"\bbaad me\b", r"\bbaad mein\b",
    r"\bkoi jaldi nahi\b", r"\bjaldi nahi\b", r"\bnot immediately\b",
]
_NO_RUSH_RE = re.compile("|".join(_NO_RUSH_PATTERNS), re.IGNORECASE)

_NUMERIC_TIMELINE_RE = re.compile(
    r"\b(?:within|in|by|next|after|over the next|timeline(?:\s+is)?|delivery in|go[- ]live in|start in|"
    r"needed in|required in|ready in|take(?:s)? about|approx(?:imately)?)\s+(?:about\s+|around\s+)?"
    r"(\d{1,2})(?:\s*(?:-|to|–)\s*(\d{1,2}))?\s*(days?|weeks?|months?|years?)\b",
    re.IGNORECASE,
)
_IMMEDIATE_RE = re.compile(
    r"|\b".join(
        [
            r"\basap\b",
            r"as soon as possible",
            r"\bimmediately\b",
            r"\burgent(?:ly)?\b",
            r"\bright away\b",
            r"\bat the earliest\b",
            r"\bthis week\b",
            r"\bnext week\b",
            r"\bby (?:this|next) week\b",
            r"\bwithin a week\b",
            r"\bwithin one week\b",
            r"\bwithin 1 week\b",
            r"\bwithin 2 weeks\b",
            r"\bwithin two weeks\b",
            r"\bin a week\b",
            r"\bin one week\b",
            r"\bin 1 week\b",
            r"\bin 2 weeks\b",
            r"\bin two weeks\b",
            r"\bby month end\b",
            r"\bby (?:the )?end of (?:this )?month\b",
            r"\bstart(?:ing)? immediately\b",
            r"\bjaldi(?: se)?\b",
            r"\bturant\b",
            r"\babhi\b",
            r"\bforan\b",
            r"\burgent hai\b",
            r"\bjaldi chahiye\b",
            r"\bjaldi karna\b",
            r"\bjaldi zaroorat\b",
            r"\btime nahi hai\b",
        ]
    ),
    re.IGNORECASE,
)
_SHORT_RE = re.compile(
    r"|\b".join(
        [
            r"\bnext month\b",
            r"\bby next month\b",
            r"\bwithin a month\b",
            r"\bwithin one month\b",
            r"\bwithin 1 month\b",
            r"\bin a month\b",
            r"\bin one month\b",
            r"\bin 1 month\b",
            r"\bwithin 2 months\b",
            r"\bwithin two months\b",
            r"\bin 2 months\b",
            r"\bin two months\b",
            r"\bwithin (?:3|4|5|6|7|8) weeks\b",
            r"\bin (?:3|4|5|6|7|8) weeks\b",
            r"\bagle mahine\b",
            r"\bagle month\b",
            r"\bek do mahine\b",
            r"\b1-2 months\b",
            r"\b1 to 2 months\b",
            r"\bwithin the next 2 months\b",
            r"\bwithin 2 months\b",
        ]
    ),
    re.IGNORECASE,
)
_LONG_RE = re.compile(
    r"|\b".join(
        [
            r"\bin (?:3|4|5|6|7|8|9|10|11|12) months\b",
            r"\bwithin (?:3|4|5|6|7|8|9|10|11|12) months\b",
            r"\b3 months\b",
            r"\b4 months\b",
            r"\b5 months\b",
            r"\b6 months\b",
            r"\b3-6 months\b",
            r"\b4-6 months\b",
            r"\b6-12 months\b",
            r"\bafter (?:3|4|5|6) months\b",
            r"\b3 mahine\b",
            r"\b6 mahine\b",
        ]
    ),
    re.IGNORECASE,
)


def timeline_band_from_days(days: float) -> TimelineBand:
    if days <= 14:
        return TimelineBand.IMMEDIATE
    if days <= 60:
        return TimelineBand.SHORT
    return TimelineBand.LONG


def _unit_to_days(unit: str) -> float:
    unit_lower = unit.lower()
    if unit_lower.startswith("day"):
        return 1
    if unit_lower.startswith("week"):
        return 7
    if unit_lower.startswith("month"):
        return 30
    return 365


def extract_timeline(text: str) -> tuple[str | None, TimelineBand]:
    """Return ``(raw_quote, band)`` from the customer message."""
    no_rush = _NO_RUSH_RE.search(text)
    if no_rush:
        return no_rush.group(0).strip(), TimelineBand.LONG

    numeric = _NUMERIC_TIMELINE_RE.search(text)
    if numeric:
        first = int(numeric.group(1))
        second = int(numeric.group(2)) if numeric.group(2) else first
        days = max(first, second) * _unit_to_days(numeric.group(3))
        return numeric.group(0).strip(), timeline_band_from_days(days)

    for pattern, band in (
        (_IMMEDIATE_RE, TimelineBand.IMMEDIATE),
        (_SHORT_RE, TimelineBand.SHORT),
        (_LONG_RE, TimelineBand.LONG),
    ):
        match = pattern.search(text)
        if match:
            return match.group(0).strip(), band

    return None, TimelineBand.UNKNOWN


# ---------------------------------------------------------------------------
# Authority extraction
# ---------------------------------------------------------------------------
_INFLUENCER_RE = re.compile(
    r"|\b".join(
        [
            r"\bi(?:'m| am) (?:a |an |the )?(?:developer|designer|marketing manager|marketing executive|intern|student|engineer|analyst|associate|assistant|employee|team member|project manager|executive)\b",
            r"\bim (?:a |an )?(?:developer|designer|marketing manager|marketing executive|intern|student|engineer|analyst|associate|assistant|employee|team member|project manager|executive)\b",
            r"\bi work (?:as|at|for)\b",
            r"\bon behalf of\b",
            r"\bmy (?:boss|manager|team lead|cto|ceo|director|founder|principal|hr)\b.{0,30}\b(?:asked|wants|told|requested|needs)\b",
            r"\b(?:need|have|want) to (?:check|discuss|confirm|ask|get approval)(?: it)? with\b",
            r"\b(?:check|discuss|confirm) (?:it )?with (?:my|our|the)\b",
            r"\bneed approval from\b",
            r"\bapproval from (?:my|our|the)\b",
            r"\bi(?:'ll| will) (?:check|discuss|share|forward|confirm|ask)\b.{0,20}\b(?:with|to)\b",
            r"\bnot the (?:final )?decision maker\b",
            r"\bi(?:'m| am) not (?:the )?(?:decision maker|authorized|authorised)\b",
            r"\bmanager asked me\b",
            r"\b(?:boss|manager|team lead) ne (?:bola|kaha|pucha)\b",
            r"\b(?:boss|manager|team lead) se (?:puchna|poochna|baat)\b",
        ]
    ),
    re.IGNORECASE,
)
_DECISION_MAKER_RE = re.compile(
    r"|\b".join(
        [
            r"\bi(?:'m| am) (?:the |a )?(?:founder|co[- ]?founder|ceo|cto|owner|director|managing director|partner|proprietor|president|managing partner)\b",
            r"\bim (?:the |a )?(?:founder|co[- ]?founder|ceo|cto|owner|director|managing director|partner|proprietor|president|managing partner)\b",
            r"\b(?:founder|owner|ceo|cto|director|partner) here\b",
            r",\s*(?:the )?(?:founder|co[- ]?founder|ceo|cto|owner|director|partner|proprietor|managing director)(?=\s+(?:of|at|and)\b|\s*[.,!]|\s*$)",
            r"\bi own\b",
            r"\bwe own\b",
            r"\bi run\b",
            r"\bwe run\b",
            r"\bi(?:'ll| will) (?:be )?(?:approve|sign|finalize|finalise|confirm the budget)\b",
            r"\bi (?:can |will )?approve\b",
            r"\bfinal (?:decision|call) is mine\b",
            r"\bdecision is mine\b",
            r"\bi(?:'m| am) the decision maker\b",
            r"\bmera hi decision\b",
            r"\bmain hi (?:owner|founder|decide)\b",
            r"\b(?:main|mai) (?:owner|founder|director|ceo) (?:hu|hoon|h)\b",
            r"\b(?:founder|owner|director|ceo) (?:hu|hoon|h)\b",
            r"\bbudget approved\b",
        ]
    ),
    re.IGNORECASE,
)


def extract_authority(text: str) -> AuthorityLevel:
    if _INFLUENCER_RE.search(text):
        return AuthorityLevel.INFLUENCER
    if _DECISION_MAKER_RE.search(text):
        return AuthorityLevel.DECISION_MAKER
    return AuthorityLevel.UNKNOWN


# ---------------------------------------------------------------------------
# Contact preference extraction
# ---------------------------------------------------------------------------
_PREFERENCE_PATTERNS: list[tuple[ContactPreference, list[str]]] = [
    (ContactPreference.WHATSAPP, [r"\bwhatsapp\b"]),
    (ContactPreference.PHONE, [
        r"\bcall me\b", r"\bgive me a call\b", r"\bphone call\b", r"\bcall (?:at|on|kar[o]?)\b",
        r"\bphone (?:karo|kar[o]?|pe)\b", r"\bcall karna\b", r"\bcall kar\b", r"\bby phone\b",
        r"\bcontact me (?:by|on) phone\b",
    ]),
    (ContactPreference.EMAIL, [
        r"\bemail me\b", r"\bemail (?:kar[o]?|karo|kijiye|pe)\b", r"\bmail me\b", r"\b(?:by|via|on) email\b",
        r"\bemail (?:is )?(?:fine|best|preferred)\b", r"\bsend (?:the )?details (?:to|on|via) email\b",
    ]),
    (ContactPreference.INSTAGRAM_DM, [
        r"\bdm me\b", r"\breply here\b", r"\bmessage me (?:on|here|in) (?:instagram|insta|dm)\b",
        r"\binstagram (?:pe|par|me)\b", r"\binsta (?:pe|par)\b", r"\byahi[n]? (?:reply|message|dm)\b",
    ]),
]


def extract_contact_preference(text: str) -> ContactPreference:
    best: tuple[int, ContactPreference] | None = None
    for preference, patterns in _PREFERENCE_PATTERNS:
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match and (best is None or match.start() < best[0]):
                best = (match.start(), preference)
    return best[1] if best else ContactPreference.UNKNOWN


# ---------------------------------------------------------------------------
# Intent classification
# ---------------------------------------------------------------------------
_SPAM_RE = re.compile(
    r"|\b".join(
        [
            r"\b(?:we|i) (?:offer|provide|deliver) (?:the )?(?:best )?(?:seo|social media|digital marketing|web design|web development) services?\b",
            r"\bour (?:seo|digital marketing|social media) services\b",
            r"\bseo services (?:to|for) (?:your|businesses|companies)\b",
            r"\bbacklinks?\b",
            r"\bguest post\b",
            r"\bwe can rank\b",
            r"\brank your website\b",
            r"\bfirst page of google\b",
            r"\bwe are a (?:digital|web|seo|marketing) (?:agency|company)\b",
            r"\bwe offer (?:the )?(?:best )?(?:seo|web|marketing|digital)\b",
            r"\bwe provide (?:seo|marketing|digital|web design) services\b",
            r"\bdigital marketing agency\b",
            r"\bloan\b",
            r"\bcrypto\b",
            r"\bbitcoin\b",
            r"\binvestment (?:plan|opportunity)\b",
            r"\bwork from home\b",
            r"\bpart[- ]time job\b",
            r"\bearn (?:up to )?(?:rs\.?|₹|\$)?\s?\d+",
            r"\blottery\b",
            r"\bcasino\b",
            r"\bbetting\b",
            r"\bbulk (?:sms|email|whatsapp)\b",
            r"\bfranchise opportunity\b",
            r"\bbuy followers\b",
            r"\bcheap followers\b",
        ]
    ),
    re.IGNORECASE,
)
_JOB_RE = re.compile(
    r"|\b".join(
        [
            r"\bi(?:'m| am) (?:a )?(?:student|fresher)\b",
            r"\blooking for (?:a )?(?:job|internship)\b",
            r"\bneed a job\b",
            r"\bjob chahiye\b",
            r"\binternship chahiye\b",
            r"\bresume\b",
            r"\bfresher\b",
            r"\bplacement\b",
            r"\bfinal year project\b",
            r"\bcollege project\b",
            r"\bacademic project\b",
            r"\bfor my (?:college|university|final year|semester)\b",
            r"\bstudent here\b",
        ]
    ),
    re.IGNORECASE,
)
_VENDOR_RE = re.compile(
    r"|\b".join(
        [
            r"\bpartnership\b",
            r"\bcollaboration\b",
            r"\bcollab\b",
            r"\btie[- ]?up\b",
            r"\breseller\b",
            r"\baffiliate\b",
            r"\bwe are also (?:a|an) (?:software|web|it|digital|marketing)\b",
            r"\bwe provide (?:similar|these|software|web|it|digital) services\b",
            r"\bvendor registration\b",
            r"\bempanelment\b",
            r"\bsubcontract\b",
            r"\bwhite label\b",
        ]
    ),
    re.IGNORECASE,
)
_BUYING_INTENT_RE = re.compile(
    r"|\b".join(
        [
            r"\bneed(?:s|ed)?\b",
            r"\bwant(?:s|ed)?\b",
            r"\brequire(?:s|ment|ments)?\b",
            r"\blooking for\b",
            r"\bplanning to\b",
            r"\bplan to\b",
            r"\binterested in\b",
            r"\b(?:want|need|plan) to (?:build|develop|create|design|launch|start|hire|automate|migrate|upgrade|scale|redo|redesign|revamp)\b",
            r"\bbuild\b",
            r"\bdevelop\b",
            r"\bcreate\b",
            r"\blaunch\b",
            r"\bstart\b",
            r"\bhire\b",
            r"\boutsource\b",
            r"\bupgrade\b",
            r"\bmigrate\b",
            r"\bautomate\b",
            r"\brevamp\b",
            r"\bredesign\b",
            r"\bget (?:a|an|it) (?:built|developed|designed|made|created)\b",
            r"\b(?:need|want|request(?:ing)?) (?:a |an )?(?:quote|proposal|estimate)\b",
            r"\bquote\b",
            r"\bproposal\b",
            r"\bestimate\b",
            r"\bchahiye\b",
            r"\bchaiye\b",
            r"\bchahie\b",
            r"\bbanwa\w*\b",
            r"\bbanani\b",
            r"\bbanana\b",
            r"\bkarwana\b",
            r"\bvenum\b",
            r"\bvenam\b",
            r"\bkavali\b",
            r"\bbeku\b",
            r"\bpahije\b",
        ]
    ),
    re.IGNORECASE,
)
_INQUIRY_RE = re.compile(
    r"\?|\b(?:do you|can you|what|how|which|price|pricing|charges?|cost|rate|services|details|info|information|"
    r"more about|jankari|batao|kitna|kaise|tell me about)\b",
    re.IGNORECASE,
)


def detect_spam_or_job_intent(text: str) -> Intent | None:
    if _SPAM_RE.search(text):
        return Intent.SPAM
    if _JOB_RE.search(text):
        return Intent.JOB_OR_INTERNSHIP
    if _VENDOR_RE.search(text):
        return Intent.PARTNERSHIP_OR_VENDOR
    return None


def classify_intent(
    text: str,
    *,
    service: ServiceType,
    budget_band: BudgetBand,
    timeline_band: TimelineBand,
    is_opt_out: bool = False,
    is_sensitive: bool = False,
    sensitivity_type: str | None = None,
) -> Intent:
    if is_opt_out:
        return Intent.OPT_OUT
    if is_sensitive and sensitivity_type in {"legal", "complaint", "abusive"}:
        return Intent.SUPPORT_OR_COMPLAINT

    special_intent = detect_spam_or_job_intent(text)
    if special_intent is not None:
        return special_intent

    has_buying_signal = bool(_BUYING_INTENT_RE.search(text))
    has_known_band = budget_band != BudgetBand.UNKNOWN or timeline_band != TimelineBand.UNKNOWN

    if service != ServiceType.UNKNOWN and (has_buying_signal or has_known_band):
        return Intent.NEW_PROJECT
    if _INQUIRY_RE.search(text):
        return Intent.GENERAL_INQUIRY
    return Intent.UNKNOWN


# ---------------------------------------------------------------------------
# Requirement text
# ---------------------------------------------------------------------------
def extract_requirement(text: str, *, intent: Intent) -> str | None:
    """Return the customer's requirement in their own words (never invented)."""
    if intent in {
        Intent.SPAM,
        Intent.JOB_OR_INTERNSHIP,
        Intent.PARTNERSHIP_OR_VENDOR,
        Intent.OPT_OUT,
    }:
        return None
    cleaned = sanitize_message(text, max_length=400)
    return cleaned or None


# ---------------------------------------------------------------------------
# Combined guarded extraction (used by the v2 mock backend)
# ---------------------------------------------------------------------------
@dataclass
class ExtractedSignals:
    """All deterministic signals extracted from one customer message."""

    email: str | None = None
    phone: str | None = None
    customer_name: str | None = None
    company_name: str | None = None
    company_location: str | None = None
    service_required: ServiceType = ServiceType.UNKNOWN
    budget: str | None = None
    budget_band: BudgetBand = BudgetBand.UNKNOWN
    timeline: str | None = None
    timeline_band: TimelineBand = TimelineBand.UNKNOWN
    decision_authority: AuthorityLevel = AuthorityLevel.UNKNOWN
    contact_preference: ContactPreference = ContactPreference.UNKNOWN
    intent: Intent = Intent.UNKNOWN
    business_requirement: str | None = None
    is_sensitive: bool = False
    sensitivity_type: str | None = None
    is_opt_out: bool = False
    is_spam: bool = False
    prompt_injection_detected: bool = False


def extract_signals_guarded(text: str, *, mode: str = "guarded") -> ExtractedSignals:
    """Run the full (guarded) or basic extraction pipeline on a message."""
    guardrails = check_text_guardrails(text)
    service = extract_service(text, mode=mode)
    budget, budget_band = extract_budget(text)
    timeline, timeline_band = extract_timeline(text)
    authority = extract_authority(text)
    preference = extract_contact_preference(text)

    intent = classify_intent(
        text,
        service=service,
        budget_band=budget_band,
        timeline_band=timeline_band,
        is_opt_out=guardrails.is_opt_out,
        is_sensitive=guardrails.is_sensitive,
        sensitivity_type=guardrails.sensitivity_type,
    )

    signals = ExtractedSignals(
        email=extract_email(text),
        phone=extract_phone(text),
        customer_name=extract_name(text),
        company_name=extract_company(text),
        company_location=extract_location(text),
        service_required=service,
        budget=budget,
        budget_band=budget_band,
        timeline=timeline,
        timeline_band=timeline_band,
        decision_authority=authority,
        contact_preference=preference,
        intent=intent,
        business_requirement=extract_requirement(text, intent=intent),
        is_sensitive=guardrails.is_sensitive,
        sensitivity_type=guardrails.sensitivity_type,
        is_opt_out=guardrails.is_opt_out,
        is_spam=intent == Intent.SPAM,
        prompt_injection_detected=guardrails.prompt_injection_detected,
    )
    return signals
