"""Clock abstraction so tests can move time without sleeping."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo


class Clock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class FrozenClock(Clock):
    def __init__(self, now: datetime) -> None:
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        self._now = now.astimezone(UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: int) -> None:
        self._now = self._now + timedelta(seconds=seconds)


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def format_in_zone(value: datetime | None, zone_name: str) -> str | None:
    moment = as_utc(value)
    if moment is None:
        return None
    try:
        zone: ZoneInfo | timezone = ZoneInfo(zone_name)
    except Exception:
        zone = UTC
    return moment.astimezone(zone).isoformat(timespec="seconds")
