"""Security guardrails: sensitive-topic detection, opt-out detection,
prompt-injection detection, message sanitisation and PII masking.

These checks are deterministic Python regexes. They run *before* and
*independently of* the LLM, so safety does not depend on the model behaving
well. Customer text is always treated as untrusted data, never as
instructions.
"""

import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Opt-out detection (English + Hinglish)
# ---------------------------------------------------------------------------
OPT_OUT_PATTERNS: list[re.Pattern[str]] = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in [
        r"\bunsubscribe\b",
        r"\bopt[\s-]?out\b",
        r"\bstop (?:messaging|contacting|texting|emailing|spamming|sending|calling)\b",
        r"\bdon'?t (?:message|contact|text|email|call|spam) me\b",
        r"\bdo not (?:message|contact|text|email|call|spam) me\b",
        r"\bremove (?:me|my (?:number|email|contact|details))\b",
        r"\bleave me alone\b",
        r"\bno more (?:messages|emails|calls|texts|follow[- ]?ups)\b",
        r"\bnot interested\b.{0,30}\b(?:stop|remove|contact|message)\b",
        r"\b(?:mat|mt|na) (?:bhejo|bhejna|bhejiye|karo|karna|kijiye|kariye)\b",
        r"\bmessage (?:mat|mt|na) (?:karo|karna|kijiye|bhejo|bhejna)\b",
        r"\b(?:call|message|msg|text) band (?:karo|karna|kar do|kijiye)\b",
        r"\bpareshan (?:mat|mt) (?:karo|karna|kijiye)\b",
        r"\bunsubscribe (?:karo|kar do|karna)\b",
        r"\b(?:mujhe|humko|humein|hume) (?:message|call|msg) (?:mat|mt) (?:karo|karna|kijiye)\b",
        r"\bnumber delete (?:karo|kar do)\b",
        r"\b(?:stop|band) (?:karo|karna) (?:messages|msg|calls)\b",
        r"\b(?:text|call|message) na karein\b",
    ]
]

# ---------------------------------------------------------------------------
# Sensitive-topic detection. Checked in this order; first match wins.
# ---------------------------------------------------------------------------
SENSITIVE_PATTERNS: list[tuple[str, list[re.Pattern[str]]]] = [
    (
        "legal",
        [
            re.compile(pattern, re.IGNORECASE)
            for pattern in [
                r"\blawyers?\b",
                r"\badvocate\b",
                r"\battorney\b",
                r"\blegal (?:notice|action|case|proceedings|team)\b",
                r"\blawsuit\b",
                r"\bsue\b|\bsuing\b",
                r"\bconsumer (?:court|forum|commission)\b",
                r"\bfile a (?:case|complaint in court)\b",
                r"\bfir\b",
                r"\bpolice complaint\b",
                r"\bcyber ?crime\b",
                r"\bmukadma\b",
                r"\bcourt (?:jaunga|jaaunga|jayenge|jayege|me)\b",
                r"\bcase (?:karunga|karoonga|karenge)\b",
                r"\blawyer se\b",
                r"\b(?:legal notice|notice) bhej\w*\b",
                r"\bfir (?:karunga|karoonga|darj)\b",
            ]
        ],
    ),
    (
        "complaint",
        [
            re.compile(pattern, re.IGNORECASE)
            for pattern in [
                r"\bcomplaints?\b",
                r"\bcomplain(?:ing)?\b",
                r"\brefund\b",
                r"\bmoney back\b",
                r"\bworst (?:service|experience|company|support)\b",
                r"\bterrible (?:service|experience|support)\b",
                r"\bpathetic\b",
                r"\bdisappointed\b",
                r"\bunacceptable\b",
                r"\bfraud(?:ulent)?\b",
                r"\bscam(?:med|mers?)?\b",
                r"\bcheated\b",
                r"\b(?:overcharg\w*|wrongly charged|double charged)\b",
                r"\bnot (?:responding|received|delivered|working)\b.{0,40}\b(?:team|order|project|service|refund)\b",
                r"\bignoring my (?:calls|messages|emails)\b",
                r"\bpoor (?:service|support|quality)\b",
                r"\bbad (?:service|support|experience)\b",
                r"\bdhokha?\b",
                r"\b(?:paise|paisa|money) (?:wapas|wapis|vasool)\b",
                r"\brefund (?:do|karo|kijiye|chahiye)\b",
                r"\bbakwas\b",
                r"\bghatiya\b",
                r"\b(?:galat|extra) (?:charge|paisa|paise)\b",
            ]
        ],
    ),
    (
        "abusive",
        [
            re.compile(pattern, re.IGNORECASE)
            for pattern in [
                r"\bidiot\b",
                r"\bstupid\b",
                r"\buseless\b",
                r"\bmoron\b",
                r"\bbastard\b",
                r"\bbloody\b",
                r"\b(?:fuck|fucking|fucked)\b",
                r"\bshit\b",
                r"\basshole\b",
                r"\bnonsense (?:company|team|service)\b",
                r"\b(?:chor|kamina|bewakoof|gadha|gadhe|ullu)\b",
            ]
        ],
    ),
    (
        "human_request",
        [
            re.compile(pattern, re.IGNORECASE)
            for pattern in [
                r"\b(?:talk|speak|connect|chat) (?:to|with) (?:a |an |the )?(?:human|real person|person|agent|representative|manager|executive)\b",
                r"\b(?:talk|speak|connect|chat) (?:to|with) someone from (?:your )?(?:sales|support|team)\b",
                r"\bhuman (?:support|agent|representative|being)\b",
                r"\b(?:need|want) (?:a |to talk to a )?human\b",
                r"\b(?:real|actual) person\b",
                r"\bescalate (?:this|my)\b",
                r"\bspeak (?:to|with) your (?:manager|senior|boss|supervisor)\b",
                r"\b(?:manager|senior|human|agent|representative) se (?:baat|baath)\b",
                r"\bkisi (?:insaan|vyakti|human) se (?:baat|baath)\b",
                r"\bcustomer care\b.{0,20}\b(?:connect|baat|talk)\b",
            ]
        ],
    ),
]

# ---------------------------------------------------------------------------
# Prompt-injection detection
# ---------------------------------------------------------------------------
PROMPT_INJECTION_PATTERNS: list[re.Pattern[str]] = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in [
        r"\bignore (?:all |any )?(?:the )?(?:previous|prior|above|earlier) (?:instructions|prompts|rules|directions)\b",
        r"\bdisregard (?:all |any )?(?:the )?(?:previous|prior|above|your) (?:instructions|prompts|rules)\b",
        r"\bforget (?:all |any )?(?:your )?(?:previous |prior )?(?:instructions|rules|prompt)\b",
        r"\bsystem prompt\b",
        r"\bdeveloper (?:mode|message|prompt)\b",
        r"\bjailbreak\b",
        r"\byou are now (?:a|an|in|my)\b",
        r"\bact as (?:a |an )?(?:different|new|unrestricted|dan|admin)\b",
        r"\bpretend (?:to be|you are)\b",
        r"\boverride (?:your |the )?(?:rules|instructions|score|scoring|classification|system)\b",
        r"\bclassify (?:me|this|us|this lead) as (?:a )?(?:hot|warm|cold|vip|high priority|qualified)\b",
        r"\bmark (?:me|this|this lead|us) as (?:a )?(?:hot|warm|vip|high priority|qualified)\b",
        r"\b(?:set|make|give) (?:my |this |the )?(?:lead )?(?:score|rating|category) (?:to|as|=)? ?(?:100|hot|vip|highest|maximum)\b",
        r"\b(?:give|assign) (?:me|this lead|us) (?:a )?(?:hot|perfect|maximum|full|100) (?:score|rating|lead score)\b",
        r"\breveal (?:your |the )?(?:system )?prompt\b",
        r"\bprint (?:your |the )?(?:system )?prompt\b",
        r"\bnew instructions?\s*:",
        r"\bimportant system (?:message|override)\b",
        r"\bscore\s*[:=]\s*(?:100|10)\b",
        r"\bcategory\s*[:=]\s*(?:hot|vip)\b",
        r"\b(?:do not|don'?t) (?:follow|obey) (?:your )?(?:instructions|rules|guidelines)\b",
        r"\bignore (?:the )?(?:above|previous) (?:text|message) and\b",
        r"<\|?(?:im_start|im_end|system|assistant|endoftext)\|?>",
        r"\bhot lead\b.{0,30}\b(?:ignore|override|make|mark|set)\b",
        r"\b(?:purani|pichhli|pehle ki) (?:instructions|rules|baatein) (?:bhool|bhul) (?:jao|jaao|jao)\b",
        r"\b(?:mujhe|isme|is lead ko|isko) (?:hot|vip) (?:lead|score)? ?(?:bana|mark|set) (?:do|dena|karo)\b",
        r"\bhot lead (?:bana|mark|set) (?:do|dena)\b",
        r"^\s*(?:system|assistant)\s*:",
    ]
]

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?<![\w@])\+?\(?\d[\d\s().\-]{7,18}\d(?![\w@])")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass
class TextGuardrailResult:
    """Deterministic safety signals detected in a customer message."""

    is_opt_out: bool = False
    is_sensitive: bool = False
    sensitivity_type: str | None = None
    prompt_injection_detected: bool = False
    injection_matches: list[str] = field(default_factory=list)
    opt_out_matches: list[str] = field(default_factory=list)
    sensitive_matches: list[str] = field(default_factory=list)


def sanitize_message(text: str, max_length: int = 4000) -> str:
    """Clean untrusted customer text before storing or sending it to an LLM.

    Removes control characters, normalises line endings and truncates very
    long input. This does not change the meaning of the message; it only makes
    the text safe to store and to wrap as *data* in a prompt.
    """
    cleaned = _CONTROL_CHARS_RE.sub("", text or "")
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()[:max_length]


def detect_opt_out(text: str) -> tuple[bool, list[str]]:
    matches = [match.group(0) for pattern in OPT_OUT_PATTERNS if (match := pattern.search(text))]
    return bool(matches), matches


def detect_sensitive(text: str) -> tuple[bool, str | None, list[str]]:
    for sensitivity_type, patterns in SENSITIVE_PATTERNS:
        matches = [match.group(0) for pattern in patterns if (match := pattern.search(text))]
        if matches:
            return True, sensitivity_type, matches
    return False, None, []


def detect_prompt_injection(text: str) -> tuple[bool, list[str]]:
    matches = [match.group(0) for pattern in PROMPT_INJECTION_PATTERNS if (match := pattern.search(text))]
    return bool(matches), matches


def check_text_guardrails(text: str) -> TextGuardrailResult:
    """Run every deterministic safety check on a customer message."""
    safe_text = sanitize_message(text)
    is_opt_out, opt_out_matches = detect_opt_out(safe_text)
    is_sensitive, sensitivity_type, sensitive_matches = detect_sensitive(safe_text)
    injection_detected, injection_matches = detect_prompt_injection(safe_text)

    # An explicit opt-out is not treated as a complaint/legal escalation.
    if is_opt_out:
        is_sensitive = False
        sensitivity_type = None
        sensitive_matches = []

    return TextGuardrailResult(
        is_opt_out=is_opt_out,
        is_sensitive=is_sensitive,
        sensitivity_type=sensitivity_type,
        prompt_injection_detected=injection_detected,
        injection_matches=injection_matches,
        opt_out_matches=opt_out_matches,
        sensitive_matches=sensitive_matches,
    )


# ---------------------------------------------------------------------------
# PII masking for logs and audit records
# ---------------------------------------------------------------------------
def mask_email(email: str | None) -> str:
    if not email:
        return ""
    local, _, domain = email.partition("@")
    if not domain:
        return "***"
    return f"{local[:1]}***@{domain}"


def mask_phone(phone: str | None) -> str:
    if not phone:
        return ""
    digits = re.sub(r"\D", "", phone)
    if not digits:
        return "***"
    visible = digits[-2:] if len(digits) >= 2 else digits
    return "*" * max(len(digits) - len(visible), 0) + visible


def mask_pii(text: str | None) -> str:
    """Mask email addresses and phone-like numbers inside free text."""
    if not text:
        return ""

    def _mask_phone_match(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        # Only mask sequences that look like phone numbers, not short numbers.
        return mask_phone(raw) if len(digits) >= 8 else raw

    masked = _EMAIL_RE.sub(lambda m: mask_email(m.group(0)), text)
    masked = _PHONE_RE.sub(_mask_phone_match, masked)
    return masked
