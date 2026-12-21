"""Local admission policy and the dated fixture reported in the project notes."""
import os
from datetime import date, timedelta
from pathlib import Path

from pydantic import Field

from pridelogix.domain import Clock, Input, LIMITS


DEFAULT_CLOSURES = {date(2026, 12, 11), date(2026, 12, 25)}
DECEMBER_SNAPSHOT = {
    **dict.fromkeys((16, 17, 18, 19, 21, 22), 0),
    23: 1, 24: 2, **dict.fromkeys((26, 28, 29, 30, 31), 3),
}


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

    def window(self, shift, request):
        preference = request.get("arrival_preference")
        start, end = shift["start"], shift["end"]
        if preference == "morning":
            end = min(end, self.afternoon_from)
        elif preference == "afternoon":
            start = max(start, self.afternoon_from)
        return request.get("eta") or start, request.get("arrival_until") or end

    def status(self, day, today, used):
        chosen = date.fromisoformat(day)
        month = (chosen.year, chosen.month)
        return {"closed": not self.is_open(chosen), "container_cap": self.container_cap,
                "containers_booked": used, "online_from": self.next_working_day(today),
                "same_day_review": chosen == today,
                "snapshot_remaining": DECEMBER_SNAPSHOT.get(chosen.day) if month == (2026, 12) else None}

    @classmethod
    def configured(cls):
        path = os.environ.get("PRIDELOGIX_SIMULATION_RULES")
        return cls.model_validate_json(Path(path).read_text(encoding="utf-8")) if path else cls()
