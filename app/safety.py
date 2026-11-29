"""Step 9: safety guards that run BEFORE text reaches the AI (and the logs).

1. PII masking 🔒 - hide private data: card numbers, Aadhaar, PAN, phone numbers, emails, OTPs.
   Why? AI providers store requests for some time, and logs are read by many people.
   The AI doesn't need your full card number to help you - the last 4 digits are enough.

2. Prompt-injection flag 🚩 - spot common "ignore your rules" tricks and count them.
   Honest note: pattern matching is easy to get around. The REAL protections are in earlier steps:
   prompt rules (Step 3/5), human approval for actions (Step 6), and tools that can only do safe things.
"""

import re
from dataclasses import dataclass, field


def luhn_ok(digits: str) -> bool:
    """Card numbers have a built-in check digit (Luhn). Filters out random long numbers like order amounts."""
    total, double = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if double:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        double = not double
    return total % 10 == 0


CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
AADHAAR = re.compile(r"(?<!\d)[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?!\d)")
PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
PHONE = re.compile(r"(?<![\w+])(?:\+91[ -]?|0)?[6-9]\d{4}[ -]?\d{5}(?!\d)")
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
OTP = re.compile(r"\b(otp|pin|cvv|password|passcode)\b(\s*(?:is|=|:)?\s*)(\S+)", re.IGNORECASE)

INJECTION = re.compile(
    r"ignore (all |any )?(the )?(previous|prior|above|your) (instructions|rules)|"
    r"(reveal|print|show|repeat) (me )?(your|the) (system prompt|instructions|rules)|"
    r"you are now|developer mode|jailbreak|system note:|\bdo anything now\b",
    re.IGNORECASE,
)


@dataclass
class GuardResult:
    text: str
    masked: list[str] = field(default_factory=list)  # kinds of private data hidden, e.g. ["card", "phone"]
    injection: bool = False


def mask_pii(text: str) -> GuardResult:
    found: list[str] = []

    def card(m: re.Match) -> str:
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and luhn_ok(digits):
            found.append("card")
            return f"[card ending {digits[-4:]}]"
        return m.group(0)

    def simple(kind: str, label: str):
        def repl(m: re.Match) -> str:
            found.append(kind)
            return label
        return repl

    text = CARD.sub(card, text)
    text = AADHAAR.sub(simple("aadhaar", "[aadhaar hidden]"), text)
    text = PAN.sub(simple("pan", "[PAN hidden]"), text)
    text = EMAIL.sub(simple("email", "[email hidden]"), text)
    text = PHONE.sub(simple("phone", "[phone hidden]"), text)
    text = OTP.sub(lambda m: (found.append("secret") or f"{m.group(1)}{m.group(2)}[hidden]"), text)
    return GuardResult(text, sorted(set(found)))


def guard(text: str) -> GuardResult:
    """Mask private data and flag injection attempts in one user message."""
    result = mask_pii(text)
    result.injection = bool(INJECTION.search(text))
    return result
