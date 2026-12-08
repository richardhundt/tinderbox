"""Pure-Python 5-field cron expression parser and tickless next-fire calculator.

Supports standard 5-field crontab syntax (``minute hour dom month dow``) with
``*``, ``*/step``, ``a-b``, ``a-b/step``, comma lists, and common aliases
(``@hourly``, ``@daily``, ``@midnight``, ``@weekly``, ``@monthly``, ``@yearly``,
``@annually``). Zero external dependencies.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import datetime, timedelta

ALIASES: dict[str, str] = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}


class InvalidCronError(ValueError):
    """Raised when a cron expression cannot be parsed."""


def _parse_field(raw: str, low: int, high: int, *, allow_seven_as_zero: bool = False) -> tuple[frozenset[int], bool]:
    """Parse one cron field into ``(allowed_values, is_wildcard)``."""
    token = raw.strip()
    if not token:
        raise InvalidCronError("empty cron field")
    is_wild = token == "*"
    values: set[int] = set()
    for part in token.split(","):
        part = part.strip()
        if not part:
            raise InvalidCronError(f"empty list item in cron field {raw!r}")
        if "/" in part:
            pieces = part.split("/")
            if len(pieces) != 2 or not pieces[1].isdigit():
                raise InvalidCronError(f"invalid step in cron field {raw!r}")
            step = int(pieces[1])
            if step <= 0:
                raise InvalidCronError(f"cron step must be >= 1 in {raw!r}")
            base = pieces[0]
        else:
            step = 1
            base = part

        if base == "*":
            start, stop = low, high
        elif "-" in base:
            bounds = base.split("-")
            if len(bounds) != 2 or not bounds[0].isdigit() or not bounds[1].isdigit():
                raise InvalidCronError(f"invalid range in cron field {raw!r}")
            start, stop = int(bounds[0]), int(bounds[1])
        else:
            if not base.isdigit():
                raise InvalidCronError(f"invalid value {base!r} in cron field {raw!r}")
            start = int(base)
            stop = high if "/" in part else start

        max_allowed = 7 if allow_seven_as_zero else high
        if start < low or stop > max_allowed or start > stop:
            raise InvalidCronError(f"value out of bounds [{low}, {max_allowed}] in cron field {raw!r}")

        for val in range(start, stop + 1, step):
            values.add(0 if (allow_seven_as_zero and val == 7) else val)

    if not values:
        raise InvalidCronError(f"cron field {raw!r} matched no values")
    return frozenset(values), is_wild


def _cron_dow(dt: datetime) -> int:
    """Convert Python weekday (Mon=0..Sun=6) to standard cron weekday (Sun=0..Sat=6)."""
    return (dt.weekday() + 1) % 7


@dataclass(frozen=True)
class CronExpression:
    """Parsed 5-field cron schedule with fast jump-ahead ``next_after``."""

    expression: str
    minutes: frozenset[int]
    hours: frozenset[int]
    days_of_month: frozenset[int]
    months: frozenset[int]
    days_of_week: frozenset[int]
    dom_wildcard: bool
    dow_wildcard: bool

    @classmethod
    def parse(cls, expression: str) -> CronExpression:
        cleaned = expression.strip()
        expanded = ALIASES.get(cleaned.lower(), cleaned)
        fields = expanded.split()
        if len(fields) != 5:
            raise InvalidCronError(f"expected 5 cron fields (min hour dom month dow), got {len(fields)} in {expression!r}")
        minutes, _ = _parse_field(fields[0], 0, 59)
        hours, _ = _parse_field(fields[1], 0, 23)
        dom, dom_wild = _parse_field(fields[2], 1, 31)
        months, _ = _parse_field(fields[3], 1, 12)
        dow, dow_wild = _parse_field(fields[4], 0, 6, allow_seven_as_zero=True)
        return cls(
            expression=cleaned,
            minutes=minutes,
            hours=hours,
            days_of_month=dom,
            months=months,
            days_of_week=dow,
            dom_wildcard=dom_wild,
            dow_wildcard=dow_wild,
        )

    def _day_matches(self, dt: datetime) -> bool:
        dom_ok = dt.day in self.days_of_month
        dow_ok = _cron_dow(dt) in self.days_of_week
        if not self.dom_wildcard and not self.dow_wildcard:
            # Standard Vixie cron semantics: union when both DOM and DOW are restricted.
            return dom_ok or dow_ok
        return dom_ok and dow_ok

    def matches(self, dt: datetime) -> bool:
        """Return whether ``dt`` (at minute granularity) matches this schedule."""
        return dt.month in self.months and self._day_matches(dt) and dt.hour in self.hours and dt.minute in self.minutes

    def next_after(self, after: datetime) -> datetime:
        """Return the earliest ``datetime`` strictly after ``after`` matching this schedule.

        Preserves ``after.tzinfo``. Jumps directly across non-matching months,
        days, and hours without polling second-by-second.
        """
        # Start on the next whole minute strictly after `after`.
        candidate = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit_year = candidate.year + 8

        while candidate.year <= limit_year:
            if candidate.month not in self.months:
                next_months = [m for m in self.months if m > candidate.month]
                if next_months:
                    candidate = candidate.replace(month=min(next_months), day=1, hour=0, minute=0)
                else:
                    candidate = candidate.replace(year=candidate.year + 1, month=min(self.months), day=1, hour=0, minute=0)
                continue

            if not self._day_matches(candidate):
                days_in_month = calendar.monthrange(candidate.year, candidate.month)[1]
                if candidate.day < days_in_month:
                    candidate = candidate.replace(day=candidate.day + 1, hour=0, minute=0)
                elif candidate.month < 12:
                    candidate = candidate.replace(month=candidate.month + 1, day=1, hour=0, minute=0)
                else:
                    candidate = candidate.replace(year=candidate.year + 1, month=1, day=1, hour=0, minute=0)
                continue

            if candidate.hour not in self.hours:
                next_hours = [h for h in self.hours if h > candidate.hour]
                if next_hours:
                    candidate = candidate.replace(hour=min(next_hours), minute=0)
                else:
                    candidate = (candidate + timedelta(days=1)).replace(hour=0, minute=0)
                continue

            if candidate.minute not in self.minutes:
                next_minutes = [m for m in self.minutes if m > candidate.minute]
                if next_minutes:
                    candidate = candidate.replace(minute=min(next_minutes))
                else:
                    candidate = (candidate + timedelta(hours=1)).replace(minute=0)
                continue

            return candidate

        raise InvalidCronError(f"no matching date found within 8 years for cron {self.expression!r}")
