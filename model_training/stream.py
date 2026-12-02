from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

from pridelogix.domain import Block, Booking, minute


@dataclass(frozen=True)
class DemandConfig:
    start: date = date(2026, 1, 1)
    years: int = 3
    waves: tuple[int, ...] = (465, 585, 720, 840)
    requests_per_wave: tuple[float, ...] = (2.4, 1.5, 1.2, 0.9)
    annual_growth: float = 0.12
    seasonal_multiplier: float = 1.25
    peak_start: float = 0.06
    peak_persistence: float = 0.65
    peak_multiplier: float = 2.4
    urgent_rate: float = 0.09
    peak_urgent_rate: float = 0.22
    eta_update_rate: float = 0.30
    crew_outage_rate: float = 0.06
    max_carry_days: int = 2

    def __post_init__(self):
        if not 1 <= self.years <= 20:
            raise ValueError("Simulation horizon must be between 1 and 20 years")


@dataclass(frozen=True)
class Wave:
    clock: int
    jobs: tuple[Booking, ...]
    eta_updates: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class OperatingDay:
    date: date
    peak: bool
    unavailable: tuple[Block, ...]
    waves: tuple[Wave, ...]


def clock(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def days(seed: int, config: DemandConfig):
    rng = np.random.default_rng(seed)
    current = config.start
    end = current.replace(year=current.year + config.years, day=min(current.day, 28)) if (
        current.month == 2 and current.day == 29) else current.replace(year=current.year + config.years)
    peak = False
    while current < end:
        if current.weekday() < 5:
            peak = rng.random() < (config.peak_persistence if peak else config.peak_start)
            growth = (1 + config.annual_growth) ** ((current - config.start).days / 365.25)
            season = config.seasonal_multiplier if current.month >= 11 else 1
            multiplier = growth * season * (config.peak_multiplier if peak else 1)
            shortage = rng.random() < config.crew_outage_rate
            unavailable = (Block(resource_type="crew", resource_id="C2", start="10:00", end="14:00"),) if shortage else ()
            announced = []
            amended = set()
            waves = []
            for index, (reveal, rate) in enumerate(zip(config.waves, config.requests_per_wave, strict=True)):
                updates = []
                possible = [job for job in announced if job.id not in amended and minute(job.eta) >= reveal]
                if possible and rng.random() < config.eta_update_rate:
                    selected = possible[int(rng.integers(len(possible)))]
                    amended.add(selected.id)
                    eta = min(1050, minute(selected.eta) + int(rng.choice([15, 30, 60, 90])))
                    updates.append((selected.id, clock(eta)))
                jobs = []
                for number in range(min(14, int(rng.poisson(rate * multiplier)))):
                    urgent = rng.random() < (config.peak_urgent_rate if peak else config.urgent_rate)
                    outbound = rng.random() < 0.52
                    container = rng.random() < 0.35
                    lead = rng.choice([15, 30, 45] if urgent else [45, 60, 90, 120, 150, 180])
                    eta = min(975, max(480, reveal + int(lead)))
                    window = int(rng.choice([15, 30] if urgent else [45, 60, 90]))
                    service = int(rng.choice([75, 180, 195, 210, 225, 240] if container and not outbound else [45, 60, 75, 90]))
                    jobs.append(Booking(id=f"S{current:%Y%m%d}-{index}-{number}", day=current, urgent=bool(urgent),
                                        direction="outbound" if outbound else "inbound", vehicle="container" if container else "truck",
                                        eta=clock(eta), arrival_until=clock(min(1020, eta + window)), service_minutes=service,
                                        prep_minutes=int(rng.choice([30, 45, 60])) if outbound else None))
                announced.extend(jobs)
                waves.append(Wave(reveal, tuple(jobs), tuple(updates)))
            yield OperatingDay(current, bool(peak), unavailable, tuple(waves))
        current += timedelta(days=1)


def profile(seed: int, config: DemandConfig) -> dict:
    months = {}
    for day in days(seed, config):
        month = day.date.strftime("%Y-%m")
        row = months.setdefault(month, {"month": month, "work_days": 0, "bookings": 0, "urgent": 0,
                                        "peak_days": 0, "eta_updates": 0})
        row["work_days"] += 1
        row["peak_days"] += day.peak
        for wave in day.waves:
            row["bookings"] += len(wave.jobs)
            row["urgent"] += sum(job.urgent for job in wave.jobs)
            row["eta_updates"] += len(wave.eta_updates)
    return {"seed": seed, "years": config.years, "months": list(months.values())}
