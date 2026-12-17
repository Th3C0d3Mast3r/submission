"""Field-level cleaning. Every parser takes the raw text and either returns a clean value or
raises InvalidValue with a message a human can act on. No parser guesses silently.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation


class InvalidValue(ValueError):
    """A raw value that cannot be turned into a trustworthy clean value."""


def blank(raw: str | None) -> bool:
    return raw is None or raw.strip() == ""


# --------------------------------------------------------------------------- dates
# The extracts mix three formats. Slash dates are DD/MM/YYYY per the data dictionary, and the
# data confirms it: read that way, every order's contract is exactly 365 days.
# Month names are matched by hand, not with strptime("%b"), which depends on the OS locale.

_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}
_ISO = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_DMY = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_DMON = re.compile(r"^(\d{1,2})-([A-Za-z]{3})-(\d{4})$")


def parse_date(raw: str | None) -> date:
    if blank(raw):
        raise InvalidValue("missing date")
    text = raw.strip()
    try:
        if m := _ISO.match(text):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := _DMY.match(text):
            return date(int(m[3]), int(m[2]), int(m[1]))
        if m := _DMON.match(text):
            month = _MONTHS.get(m[2].lower())
            if month is None:
                raise InvalidValue(f"unknown month in {text!r}")
            return date(int(m[3]), month, int(m[1]))
    except ValueError as exc:  # e.g. 31/02/2026
        raise InvalidValue(f"impossible date {text!r} ({exc})") from None
    raise InvalidValue(f"unrecognised date format {text!r} (expected YYYY-MM-DD, DD/MM/YYYY or DD-Mon-YYYY)")


# --------------------------------------------------------------------------- contact details

_EMAIL = re.compile(r"^[a-z0-9._%+'-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$")


def parse_email(raw: str | None) -> str:
    """Trim and lower-case, then validate. Rejects double @, missing @, no TLD, spaces."""
    if blank(raw):
        raise InvalidValue("missing email")
    email = raw.strip().lower()
    if not _EMAIL.match(email) or ".." in email:
        raise InvalidValue(f"invalid email {raw.strip()!r}")
    return email


# Country calling codes we expect in this CRM, and how long the national number is.
_NATIONAL_DIGITS = {"1": 10, "91": 10, "44": 10, "49": (10, 11), "971": 9}


def parse_phone(raw: str | None) -> str:
    """Normalise to E.164 (+<country><number>).

    Accepts '+91 98765 43210' and US style '(885) 555-6147' (no prefix = +1).
    Rejects placeholders such as '12345' and anything with the wrong number of digits.
    """
    if blank(raw):
        raise InvalidValue("missing phone")
    text = raw.strip()
    if re.search(r"[^\d+()\-.\s]", text):
        raise InvalidValue(f"phone has unexpected characters {text!r}")
    digits = re.sub(r"\D", "", text)
    if text.startswith("+"):
        for code, length in sorted(_NATIONAL_DIGITS.items(), key=lambda kv: -len(kv[0])):
            lengths = length if isinstance(length, tuple) else (length,)
            if digits.startswith(code) and len(digits) - len(code) in lengths:
                return f"+{digits}"
        raise InvalidValue(f"unrecognised international number {text!r}")
    if len(digits) == 10:
        return f"+1{digits}"
    raise InvalidValue(f"not a real phone number {text!r}")


# --------------------------------------------------------------------------- categories

_COUNTRIES = {
    "india": "IN", "in": "IN", "ind": "IN",
    "usa": "US", "us": "US", "united states": "US", "united states of america": "US", "u.s.": "US",
    "uk": "GB", "united kingdom": "GB", "gb": "GB", "great britain": "GB", "england": "GB",
    "germany": "DE", "de": "DE", "deutschland": "DE",
    "uae": "AE", "united arab emirates": "AE", "ae": "AE",
}


def parse_country(raw: str | None) -> str:
    """Map the many spellings to ISO 3166-1 alpha-2."""
    if blank(raw):
        raise InvalidValue("missing country")
    code = _COUNTRIES.get(raw.strip().lower())
    if code is None:
        raise InvalidValue(f"unknown country {raw.strip()!r}")
    return code


def parse_choice(raw: str | None, choices: dict[str, str], label: str) -> str:
    """Case- and space-insensitive match against a fixed vocabulary; returns the canonical form."""
    if blank(raw):
        raise InvalidValue(f"missing {label}")
    key = " ".join(raw.split()).lower()
    if key not in choices:
        raise InvalidValue(f"unknown {label} {raw.strip()!r} (allowed: {', '.join(sorted(set(choices.values())))})")
    return choices[key]


def vocabulary(*canonical: str) -> dict[str, str]:
    return {c.lower(): c for c in canonical}


LEAD_STATUSES = vocabulary("New", "Working", "Qualified", "Converted", "Lost", "Disqualified")
ACTIVITY_TYPES = vocabulary("web_visit", "email_open", "form_submit", "call", "meeting", "demo_request")
OPP_STAGES = vocabulary("Qualification", "Proposal", "Negotiation", "Closed Won", "Closed Lost")
OPEN_OPP_STAGES = frozenset({"Qualification", "Proposal", "Negotiation"})
TICKET_STATUSES = vocabulary("Open", "Pending", "Escalated", "Closed")
OPEN_TICKET_STATUSES = frozenset({"Open", "Pending", "Escalated"})
SEVERITIES = vocabulary("Low", "Medium", "High")


# --------------------------------------------------------------------------- numbers & names

def parse_amount(raw: str | None) -> Decimal:
    """'$24,000' / '24000' / '24,000.50' -> Decimal. Must be positive."""
    if blank(raw):
        raise InvalidValue("missing amount")
    text = raw.strip().replace("$", "").replace(",", "").replace(" ", "")
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise InvalidValue(f"amount is not a number {raw.strip()!r}") from None
    if not value.is_finite() or value <= 0:
        raise InvalidValue(f"amount must be positive, got {raw.strip()!r}")
    return value


def parse_company_size(raw: str | None) -> int:
    if blank(raw):
        raise InvalidValue("missing company_size")
    text = raw.strip().replace(",", "")
    if not text.isdigit() or int(text) <= 0:
        raise InvalidValue(f"company_size must be a positive whole number, got {raw.strip()!r}")
    return int(text)


def clean_name(raw: str | None) -> str:
    """Fix all-upper / all-lower names; leave deliberate mixed case (McDonald, DeSouza) alone."""
    if blank(raw):
        return ""
    name = " ".join(raw.split())
    if name.isupper() or name.islower():
        name = name.title()
    return name


def clean_text(raw: str | None) -> str | None:
    return None if blank(raw) else " ".join(raw.split())
