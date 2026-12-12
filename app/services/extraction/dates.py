"""Date and time-window normalization.

Spoken dates are interpreted in the operator's timezone. A date that is
already in the past is returned with ``in_past`` set so the caller can refuse
to confirm it.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

MONTHS = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}

WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}

NAMED_WINDOWS = {
    "morning": "08:00-12:00",
    "afternoon": "12:00-17:00",
    "evening": "17:00-20:00",
}

_ISO_DATE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
_MONTH_DAY = re.compile(
    r"\b(" + "|".join(MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b",
    re.IGNORECASE,
)
_DAY_ONLY = re.compile(r"\b(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)\b", re.IGNORECASE)
_WEEKDAY = re.compile(r"\b(" + "|".join(WEEKDAYS) + r")\b", re.IGNORECASE)
_RANGE = re.compile(
    r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*(?:to|-)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b",
    re.IGNORECASE,
)
_AFTER = re.compile(r"\bafter\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", re.IGNORECASE)


def local_today(now: datetime, zone_name: str) -> date:
    zone = ZoneInfo(zone_name)
    moment = now if now.tzinfo else now.replace(tzinfo=ZoneInfo("UTC"))
    return moment.astimezone(zone).date()


def next_weekday(today: date, weekday: int) -> date:
    delta = (weekday - today.weekday()) % 7
    return today + timedelta(days=delta)


def parse_spoken_date(
    text: str,
    *,
    today: date,
    proposed: date | None,
) -> tuple[date | None, bool]:
    """Return ``(date, in_past)``. ``in_past`` is true when a date was spoken but elapsed."""
    lowered = text.lower()
    if re.search(r"\btomorrow\b", lowered):
        return today + timedelta(days=1), False
    if re.search(r"\btoday\b", lowered):
        return today, False

    iso = _ISO_DATE.search(text)
    if iso:
        found = date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        return found, found < today

    month = _MONTH_DAY.search(lowered)
    if month:
        month_num = MONTHS[month.group(1).lower()]
        day = int(month.group(2))
        try:
            found = date(today.year, month_num, day)
        except ValueError:
            return None, False
        if found < today:
            try:
                found = date(today.year + 1, month_num, day)
            except ValueError:
                return None, False
        return found, False

    weekday = _WEEKDAY.search(lowered)
    if weekday:
        found = next_weekday(today, WEEKDAYS[weekday.group(1).lower()])
        return found, False

    day_only = _DAY_ONLY.search(lowered)
    if day_only:
        day = int(day_only.group(1))
        month_num = proposed.month if proposed else today.month
        year = proposed.year if proposed else today.year
        try:
            found = date(year, month_num, day)
        except ValueError:
            return None, False
        if found < today:
            month_num = month_num + 1
            year = year + (1 if month_num == 13 else 0)
            month_num = 1 if month_num == 13 else month_num
            try:
                found = date(year, month_num, day)
            except ValueError:
                return None, False
        return found, False
    return None, False


def _hour(value: int, meridiem: str | None, *, assume_pm: bool) -> int | None:
    if value > 23:
        return None
    if meridiem:
        flag = meridiem.lower()
        if value > 12:
            return None
        if flag == "pm" and value < 12:
            return value + 12
        if flag == "am" and value == 12:
            return 0
        return value
    if value <= 7 and assume_pm:
        return value + 12
    return value


def _fmt(hour: int, minute: int) -> str | None:
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def parse_time_window(text: str) -> str | None:
    lowered = text.lower()
    for name, window in NAMED_WINDOWS.items():
        if re.search(rf"\b{name}\b", lowered):
            return window
    match = _RANGE.search(lowered)
    if match:
        start_hour = _hour(int(match.group(1)), match.group(3) or match.group(6), assume_pm=True)
        end_hour = _hour(int(match.group(4)), match.group(6) or match.group(3), assume_pm=True)
        if start_hour is None or end_hour is None:
            return None
        start = _fmt(start_hour, int(match.group(2) or 0))
        end = _fmt(end_hour, int(match.group(5) or 0))
        if start and end and start < end:
            return f"{start}-{end}"
        return None
    after = _AFTER.search(lowered)
    if after:
        hour = _hour(int(after.group(1)), after.group(3), assume_pm=True)
        if hour is None:
            return None
        start = _fmt(hour, int(after.group(2) or 0))
        if start and start < "17:00":
            return f"{start}-17:00"
        if start and start < "20:00":
            return f"{start}-20:00"
    return None


def normalize_window(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip().lower()
    if not text:
        return None
    if text in NAMED_WINDOWS:
        return NAMED_WINDOWS[text]
    if re.fullmatch(r"\d{2}:\d{2}-\d{2}:\d{2}", text):
        start, end = text.split("-")
        if start < end:
            return text
    parsed = parse_time_window(text)
    return parsed


def callback_moment(day: date, window: str | None, zone_name: str) -> datetime:
    zone = ZoneInfo(zone_name)
    start = "09:00"
    if window and re.fullmatch(r"\d{2}:\d{2}-\d{2}:\d{2}", window):
        start = window.split("-")[0]
    hour, minute = (int(part) for part in start.split(":"))
    local = datetime.combine(day, time(hour, minute), tzinfo=zone)
    return local.astimezone(ZoneInfo("UTC"))
