"""UK working-day helpers for payment value dates.

England and Wales bank holidays from December 2025 to January 2027, the
period the example data covers. A production system would load the full
calendar from the payment scheme or a market data provider.
"""
from datetime import date, timedelta

UK_BANK_HOLIDAYS = {
    date(2025, 12, 25), date(2025, 12, 26),
    date(2026, 1, 1),
    date(2026, 4, 3),    # Good Friday
    date(2026, 4, 6),    # Easter Monday
    date(2026, 5, 4), date(2026, 5, 25), date(2026, 8, 31),
    date(2026, 12, 25),  # Christmas Day
    date(2026, 12, 28),  # Boxing Day (substitute day, 26 Dec is a Saturday)
    date(2027, 1, 1),    # New Year's Day
}


def is_working_day(d: date) -> bool:
    return d.weekday() < 5 and d not in UK_BANK_HOLIDAYS


def add_working_days(d: date, n: int) -> date:
    """Move n working days forward (n > 0) or backward (n < 0)."""
    step = 1 if n >= 0 else -1
    remaining = abs(n)
    current = d
    while remaining:
        current += timedelta(days=step)
        if is_working_day(current):
            remaining -= 1
    return current


def working_days_between(start: date, end: date) -> int:
    """Number of working days after start up to and including end."""
    if end <= start:
        return 0
    count, current = 0, start
    while current < end:
        current += timedelta(days=1)
        if is_working_day(current):
            count += 1
    return count
