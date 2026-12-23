"""Strict date parsing and date-derived metrics.

``datetime.strptime`` is too lenient for file validation (``%m`` happily accepts
one digit, so ``2010112`` parses). Each supported layout is matched with an
explicit regular expression first, then turned into a real calendar date, so
values such as ``2021-13-13`` or ``20210230`` are rejected.
"""

from __future__ import annotations

import re
from datetime import date

from . import config


class DateParseError(ValueError):
    """Raised when a value does not match its declared date layout."""


_LAYOUTS: dict[str, tuple[re.Pattern[str], tuple[str, str, str]]] = {
    "YYYYMMDD": (re.compile(r"^([0-9]{4})([0-9]{2})([0-9]{2})$"), ("y", "m", "d")),
    "MMDDYYYY": (re.compile(r"^([0-9]{2})([0-9]{2})([0-9]{4})$"), ("m", "d", "y")),
    "M/D/YYYY": (re.compile(r"^([0-9]{1,2})/([0-9]{1,2})/([0-9]{4})$"), ("m", "d", "y")),
    "YYYY-MM-DD": (re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})$"), ("y", "m", "d")),
}

_SEVEN_DIGITS = re.compile(r"^[0-9]{7}$")

SUPPORTED_LAYOUTS = tuple(_LAYOUTS)


def parse_date(value: str | None, layout: str) -> date | None:
    """Parse ``value`` using ``layout``; ``None`` stays ``None``.

    For ``MMDDYYYY`` a 7-digit value is left-padded with one zero. A 7-digit
    value can only come from a month below 10 whose leading zero was dropped by
    numeric storage (``3051985`` -> ``03051985``); October-December always
    have 8 digits, so the padding is unambiguous.
    """
    if value is None:
        return None
    if layout not in _LAYOUTS:
        raise ValueError(f"Unsupported date layout: {layout}")

    text = value.strip()
    if layout == "MMDDYYYY" and _SEVEN_DIGITS.match(text):
        text = text.zfill(8)

    pattern, order = _LAYOUTS[layout]
    match = pattern.match(text)
    if not match:
        raise DateParseError(f"'{value}' does not match layout {layout}")

    parts = dict(zip(order, (int(g) for g in match.groups())))
    try:
        return date(parts["y"], parts["m"], parts["d"])
    except ValueError as exc:
        raise DateParseError(f"'{value}' is not a valid calendar date ({exc})") from exc


def compute_age(dob: date | None, as_of: date) -> int | None:
    """Age in completed years on ``as_of`` (birthday not yet reached -> minus one)."""
    if dob is None:
        return None
    before_birthday = (as_of.month, as_of.day) < (dob.month, dob.day)
    return as_of.year - dob.year - int(before_birthday)


def days_since(day: date | None, as_of: date) -> int | None:
    if day is None:
        return None
    return (as_of - day).days


def is_stale(last_flight_date: date | None, as_of: date) -> bool:
    """Stale when more than ``STALE_AFTER_DAYS`` days have passed since the last flight.

    A member with no flight on record has not flown in the last 90 days either,
    so they are stale as well.
    """
    elapsed = days_since(last_flight_date, as_of)
    return elapsed is None or elapsed > config.STALE_AFTER_DAYS
