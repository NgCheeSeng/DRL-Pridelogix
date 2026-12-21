"""Shared V4.1 pilot rules. The archived V4 experiment keeps its original scoring."""
from datetime import date, datetime, timedelta


MINIMUM = 2


def monday(day):
    return day - timedelta(days=day.weekday())


def closing(day, tz):
    return datetime(day.year, day.month, day.day, 16 if day.weekday() == 5 else 18, tzinfo=tz)


def due_at(gate, vehicle, rules):
    """Use the local physical arrival as day zero. Preserve the time zone."""
    day = gate.date()
    if vehicle == "container":
        for _ in range(2):
            following = rules.next_working_day(day)
            if not following:
                raise ValueError("The operating calendar has no next open day")
            day = date.fromisoformat(following)
    return closing(day, gate.tzinfo)


def lorry_outcome(gate, unloaded, now):
    """For scoring only. A simulated close never creates a physical yard event."""
    end = max(gate, closing(gate.date(), gate.tzinfo))
    actual = unloaded if unloaded and unloaded <= now else None
    finish = min(actual, end) if actual else end if now >= end else None
    charged = max(0, ((finish or now) - gate).total_seconds() / 60)
    return dict(scored_at=finish.isoformat() if finish else None,
                assumed=bool(finish and (actual is None or actual > end)), driver_minutes=charged)


def reserve_rate(called):
    return 2.0 if called >= 3 else 1.25


def weighted_hours(hours, regular, called):
    return hours * (regular + reserve_rate(called) * called)


def staffing_range(cap, attending=None, offered=0, pool=0):
    """A shortage can only be accepted with an explicit manager reason."""
    available = 0 if attending is None else attending
    high = cap if attending is None else max(0, min(offered, pool, cap - available))
    low = max(0, MINIMUM - available)
    return min(low, high), high, high < low
