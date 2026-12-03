from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from math import exp, sqrt
from random import Random
from typing import Literal

from pridelogix.domain import ceil_slot


MYT = "Asia/Kuala_Lumpur"
OPEN = 480
BUFFER = 30
YARD_CAPACITY = 4
LIMITS = {"container": 3, "lorry": 5}
DOCKS = {"mixed": ("container", "lorry"), "lorry": ("lorry",)}
TEAM_LIMITS = {"container": (3, 6), "lorry": (2, 4)}


def stamp(day: date, minute: int) -> int:
    return day.toordinal() * 1440 + minute


def calendar_day(at: int) -> date:
    return date.fromordinal(at // 1440)


def week(day: date) -> date:
    return day - timedelta(days=day.weekday())


def shift(day: date) -> tuple[int, int] | None:
    weekday = day.weekday()
    if weekday < 5:
        return OPEN, 1080
    if weekday == 5:
        return OPEN, 960
    return None


def next_day(day: date, steps: int = 1) -> date:
    for _ in range(steps):
        day += timedelta(days=1)
        if day.weekday() == 6:
            day += timedelta(days=1)
    return day


@dataclass(frozen=True, slots=True)
class Config:
    years: int = 3
    waves: tuple[int, ...] = (480, 585, 720, 840)
    rates: tuple[float, ...] = (2.4, 1.5, 1.2, 0.9)
    annual_growth: float = 0.12
    seasonal_multiplier: float = 1.25
    peak_start: float = 0.06
    peak_persistence: float = 0.65
    peak_multiplier: float = 2.4
    urgent_rate: float = 0.09
    peak_urgent_rate: float = 0.22
    shortage_rate: float = 0.06
    eta_delay_rate: float = 0.30
    review_probabilities: tuple[float, ...] = (0.70, 0.20, 0.10)
    start: date = date(2026, 1, 1)

    def __post_init__(self):
        if not 1 <= self.years <= 20:
            raise ValueError("Simulation horizon must be 1–20 years")
        if len(self.review_probabilities) != 3 or min(self.review_probabilities) < 0 or abs(sum(self.review_probabilities) - 1) > 0.000001:
            raise ValueError("Approval, decline, and timeout probabilities must total 1")

    @property
    def end(self) -> date:
        return date(self.start.year + self.years, self.start.month, self.start.day)


@dataclass(frozen=True, slots=True)
class Request:
    id: str
    released: int
    day: date
    eta: int
    vehicle: Literal["container", "lorry"]
    size: str | None
    cargo: Literal["palletised", "loose"] | None
    urgent: bool = False
    preference: Literal["morning", "afternoon"] | None = None
    mixed: bool = False
    skus: int = 1
    special: bool = False
    load_seed: int = 0


@dataclass(frozen=True, slots=True)
class Day:
    date: date
    workers: int
    peak: bool
    shortage: bool
    requests: tuple[Request, ...]


def poisson(rng: Random, rate: float) -> int:
    product = rng.random()
    count = 0
    threshold = exp(-rate)
    while product > threshold and count < 14:
        count += 1
        product *= rng.random()
    return count


def requested_day(rng: Random, day: date, urgent: bool) -> date:
    if urgent:
        return day
    value = rng.random()
    if value < 0.85:
        return next_day(day, 0 if value < 0.20 else 1 if value < 0.70 else 2)
    days = [day + timedelta(days=offset) for offset in range(7, 22)]
    return rng.choice([candidate for candidate in days if shift(candidate)])


def day_stream(seed: int, config: Config):
    rng = Random(seed)
    current = config.start
    peak = False
    while current < config.end:
        hours = shift(current)
        if hours:
            peak = rng.random() < (config.peak_persistence if peak else config.peak_start)
            workers = rng.randint(6, 10)
            shortage = rng.random() < config.shortage_rate
            growth = (1 + config.annual_growth) ** ((current - config.start).days / 365.25)
            season = config.seasonal_multiplier if current.month >= 11 else 1
            multiplier = growth * season * (config.peak_multiplier if peak else 1)
            jobs = []
            for index, (wave, rate) in enumerate(zip(config.waves, config.rates, strict=True)):
                following = (*config.waves[1:], hours[1])[index]
                for number in range(poisson(rng, rate * multiplier)):
                    urgent = rng.random() < (config.peak_urgent_rate if peak else config.urgent_rate)
                    target = requested_day(rng, current, urgent)
                    if target >= config.end:
                        continue
                    vehicle = "container" if rng.random() < 0.35 else "lorry"
                    sizes = ("20", "40", "high-cube") if vehicle == "container" else ("small", "medium", "large")
                    release = rng.randrange(wave, following, 15) if urgent else wave
                    start, end = shift(target)
                    earliest = min(end - 15, release + 15) if target == current else start + 15
                    eta = rng.randrange(earliest, end, 15)
                    jobs.append(Request(
                        f"IN-{current:%Y%m%d}-{index}-{number}", stamp(current, release), target, eta,
                        vehicle, rng.choice(sizes), rng.choice(("palletised", "loose")), urgent,
                        "morning" if eta < 720 else "afternoon", rng.random() < 0.25,
                        rng.randint(1, 15), rng.random() < 0.10, rng.getrandbits(64),
                    ))
            yield Day(current, workers, peak, shortage, tuple(sorted(jobs, key=lambda job: (job.released, job.id))))
        current += timedelta(days=1)


@dataclass(frozen=True, slots=True)
class Occupancy:
    p10: int
    p50: int
    p90: int


def reference_workers(job: Request) -> int:
    return 4 if job.vehicle == "container" else 3


def occupancy_at(job: Request, workers: int, quantile: float) -> int:
    lower, upper = TEAM_LIMITS[job.vehicle]
    if not lower <= workers <= upper:
        raise ValueError(f"{job.vehicle} requires {lower}–{upper} workers")
    if job.vehicle == "container":
        low, mode, high, overhead = 180, 210, 240, 30
        sizes = {"20": 0.85, "40": 1.0, "high-cube": 1.10}
    else:
        low, mode, high, overhead = 45, 60, 90, 20
        sizes = {"small": 0.80, "medium": 1.0, "large": 1.20}
    split = (mode - low) / (high - low)
    minutes = low + sqrt(quantile * (high - low) * (mode - low)) if quantile < split else (
        high - sqrt((1 - quantile) * (high - low) * (high - mode))
    )
    minutes *= sizes.get(job.size, max(sizes.values()))
    minutes *= 1 if job.cargo == "palletised" else 1.25
    minutes *= 1.1 if job.mixed or job.skus >= 10 else 1
    minutes *= 1.15 if job.special else 1
    minutes *= (reference_workers(job) / workers) ** 0.65
    return ceil_slot(int(minutes + overhead + 0.999999))


def duration(job: Request, workers: int) -> Occupancy:
    return Occupancy(*(occupancy_at(job, workers, quantile) for quantile in (0.10, 0.50, 0.90)))


@dataclass(frozen=True, slots=True)
class Priority:
    urgency: int
    waiting: int
    start_risk: int
    carry: int

    @property
    def total(self) -> int:
        return self.urgency + self.waiting + self.start_risk + self.carry


def priority(job: Request, at: int, arrived: int | None = None, carry: int = 0, *, day: date | None = None,
             reference_p90: int | None = None) -> Priority:
    target = day or job.day
    _, close = shift(target)
    preferred_end = min(close, 720) if job.preference == "morning" else close
    occupancy = reference_p90 if reference_p90 is not None else occupancy_at(job, reference_workers(job), 0.90)
    slack = stamp(target, preferred_end - occupancy - BUFFER) - at
    wait = 0 if arrived is None else max(0, at - arrived)
    return Priority(40 if job.urgent else 0, min(30, wait // 5),
                    20 if slack <= 0 else 10 if slack <= 60 else 0, min(10, max(0, carry) * 5))


@dataclass(frozen=True, slots=True)
class Revision:
    at: int
    day: date
    reason: str
    target: Literal["draft", "published"]
    revision: int
    booking_id: str | None
    workers: int
    score: Priority | None = None


class CalendarLedger:
    def __init__(self, keep_log: bool = True):
        self.keep_log = keep_log
        self.drafts: dict[date, set[str]] = defaultdict(set)
        self.published: dict[date, set[str]] = defaultdict(set)
        self.rosters: dict[date, int] = {}
        self.booking_days: dict[str, date] = {}
        self.log: list[Revision] = []
        self.revision = 0

    def workers(self, day: date) -> tuple[int, bool]:
        return self.rosters.get(day, 6), day in self.rosters

    def apply(self, at: int, bookings=(), *, workers: int | None = None, closing: bool = False, revalidated=None):
        today = calendar_day(at)
        this_week = week(today)
        updates = defaultdict(list)
        if workers is not None:
            if type(workers) is not int or not 6 <= workers <= 10 or shift(today) is None or at % 1440 != OPEN:
                raise ValueError("Opening requires an operating day and an integer roster of 6–10")
            self.rosters[today] = workers
            updates[today].append(("opening", None))
            if today.weekday() == 0:
                for target in sorted(self.drafts):
                    if week(target) == this_week:
                        self.published[target].update(self.drafts[target])
                        updates[target].append(("week_opening", None))
                for target in [target for target in self.drafts if week(target) == this_week]:
                    del self.drafts[target]
        if closing:
            hours = shift(today)
            if hours is None or hours[1] != at % 1440:
                raise ValueError("Closing must match operating hours")
            remaining = [target for target in self.published
                         if today < target and week(target) == this_week]
            for target in [today, *remaining]:
                updates[target].append(("closing", None))
        for job in bookings:
            previous = self.booking_days.get(job.id)
            if previous == job.day:
                continue
            if job.day < today or shift(job.day) is None:
                raise ValueError("Bookings must target an eligible operating date")
            if previous:
                self.published[previous].discard(job.id)
                self.drafts[previous].discard(job.id)
                updates[previous].append(("approved_change", None))
            self.booking_days[job.id] = job.day
            target = self.drafts if week(job.day) > this_week else self.published
            target[job.day].add(job.id)
            updates[job.day].append(("urgent_booking" if job.urgent else "booking", job))
        for target, feasible in (revalidated or {}).items():
            updates[target].append(("revalidated" if feasible else "revalidation_at_risk", None))
        recorded = []
        for target, entries in sorted(updates.items()):
            self.revision += 1
            if not self.keep_log:
                continue
            scope = "draft" if week(target) > this_week else "published"
            for reason, job in entries:
                reference = at if target == today else stamp(target, OPEN)
                score = priority(job, reference) if job is not None else None
                recorded.append(Revision(at, target, reason, scope, self.revision,
                                         job.id if job else None, self.workers(target)[0], score))
        self.log.extend(recorded)
        return recorded
