"""Operating calendar for the pilot rules and offline staffing outlook."""
from datetime import date, timedelta

from pydantic import Field

from pridelogix.domain import Clock, Input, LIMITS


DEFAULT_CLOSURES = {date(2026, 12, 11), date(2026, 12, 25)}


class SimulationRules(Input):
    container_cap: int = Field(default=LIMITS["container"], ge=1, le=32)
    closed_weekdays: set[int] = Field(default_factory=lambda: {6})
    closed_dates: set[date] = Field(default_factory=lambda: set(DEFAULT_CLOSURES))
    afternoon_from: Clock = "12:00"

    def is_open(self, day):
        return day.weekday() not in self.closed_weekdays and day not in self.closed_dates

    def next_working_day(self, today):
        target = today + timedelta(days=1)
        for _ in range(366):
            if self.is_open(target):
                return target.isoformat()
            target += timedelta(days=1)
        return None
