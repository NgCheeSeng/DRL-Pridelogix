"""Contract versions and immutable MYT calendar. Integer clock values are local ordinal minutes."""
import hashlib
import json
import tomllib
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pridelogix.inbound import DURATIONS

ROOT = Path(__file__).resolve().parents[2]
MYT = ZoneInfo("Asia/Kuala_Lumpur")
VERSION = "inbound-staffing-v4"
CONTRACT = "v4.two-phase.1"
DATA = "v4.exogenous.2"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(path, data):
    Path(path).write_text(canonical(data) + "\n", encoding="utf-8")


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Warehouse(Settings):
    alpha: float = Field(gt=0)
    yard: int = Field(gt=0)
    max_headcount: int = Field(gt=0)
    closures: tuple[date, ...]
    lorry_bonus: int
    risk_bonus: int
    overdue_bonus: int
    risk_minutes: int
    deadline: int = Field(gt=0)
    grid: int = Field(gt=0)
    weekday_close: int
    saturday_close: int
    open_minute: int
    pickup: tuple[int, int]
    loose: tuple[tuple[int,int,int], ...]
    palletised: tuple[int,int,int]
    lorry: tuple[tuple[int,int,int], ...]

    @model_validator(mode="after")
    def confirm(self):
        if (self.loose != tuple(DURATIONS[k, "loose"] for k in ("20ft","40ft","40ft_high_cube"))
                or self.palletised != DURATIONS["20ft", "palletised"]
                or self.lorry != tuple(DURATIONS["truck_lorry", k] for k in ("palletised","loose"))):
            raise ValueError("Duration contract differs from shared manager estimates")
        if not self.open_minute < self.saturday_close <= self.weekday_close < 1440 or 60 % self.grid:
            raise ValueError("Invalid operating calendar")
        return self


class Synthetic(Settings):
    customers: int = Field(ge=1)
    entrants: int = Field(ge=0)
    rates: list[float] = Field(min_length=4,max_length=4)
    season: list[float] = Field(min_length=12,max_length=12)
    reserve: list[float] = Field(min_length=5,max_length=5)
    disruption: float = Field(ge=0, le=1)
    customs: float = Field(ge=0, le=1)
    cancel: float = Field(ge=0, le=1)
    overload: float = Field(gt=1)
    seeds: dict[str,list[int]]

    @model_validator(mode="after")
    def validate_inputs(self):
        seeds = sum(self.seeds.values(), [])
        if len(set(seeds)) != len(seeds) or abs(sum(self.reserve)-1)>1e-9 or min(self.reserve)<0:
            raise ValueError("Overlapping seeds or invalid reserve distribution")
        return self


class Forecast(Settings):
    targets: tuple[str,str]
    iterations: int = Field(gt=0)
    depth: int = Field(gt=0)
    quantiles: tuple[float,float,float]
    min_history: int = Field(gt=0)
    seed: int


class Training(Settings):
    seeds: tuple[int, ...]
    full_steps: int = Field(gt=0)
    quick_steps: int = Field(gt=0)
    week_seed: int
    week: date
    cost: int = Field(gt=0)
    reserve_weight: float = Field(ge=1)
    stress_closures: tuple[date, ...]


def config(name, cls):
    return cls.model_validate(tomllib.loads((ROOT/"config"/(name+".toml")).read_text(encoding="utf-8")))


W = config("warehouse", Warehouse)
T = config("training", Training)
F = config("forecasting", Forecast)


def minute(day, m=0):
    return day.toordinal()*1440 + m


def day_at(t):
    return date.fromordinal(int(t//1440))


def stamp(t, zone=timezone.utc):
    dt = datetime.combine(day_at(t), datetime.min.time(), MYT) + timedelta(minutes=t%1440)
    return dt.astimezone(zone).isoformat()


def instant(s):
    dt = datetime.fromisoformat(s).astimezone(MYT)
    return minute(dt.date(), dt.hour*60+dt.minute)


def month(i):
    return date(2025+i//12, i%12+1, 1)


def index(d):
    return 12*(d.year-2025)+d.month-1


def days(a, b):
    for n in range(a.toordinal(), b.toordinal()):
        yield date.fromordinal(n)


@lru_cache(None)
def hours(d, cfg=W):
    if d.weekday()==6 or d in cfg.closures:
        return None
    return minute(d,cfg.open_minute),minute(d,cfg.saturday_close if d.weekday()==5 else cfg.weekday_close)


def neighbor(d, delta=1, cfg=W):
    while True:
        d += timedelta(days=delta)
        if hours(d,cfg):
            return d


def issue_at(i, cfg=W):
    return hours(neighbor(month(i), -1, cfg),cfg)[1]
