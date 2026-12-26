"""Today's date in India. Servers usually run on UTC, where the date changes at 5:30 a.m. Indian time."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")  # India has no daylight saving time


def today() -> date:
    return datetime.now(IST).date()
