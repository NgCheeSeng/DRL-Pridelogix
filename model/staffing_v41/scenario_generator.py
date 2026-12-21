"""Reproducible synthetic scenario bundle generator and verifier for contract `pridelogix.scenarios.1`.

Implements the V4.1 teammate dataset contract specified in `plans/10-v4.1-scenario-dataset.md`:
- Nine SQLite tables + matching canonical CSVs under `<split>/<scenario_id>/csv/`
- Independent keyed NumPy random streams (`np.random.default_rng`)
- Reuses `pridelogix.inbound.distribution_for` and `partition_full_cycle` when available
- Builds closed SQLite snapshots (DELETE journal mode, FK/CHECK enforced, zero sidecars)
- Produces worked handoff fixture (Section 4), generated development world(s), labelled
  challenge fixture (Section 5), separate invalid fixtures, per-world `checks.json`,
  `README.md`, bundled `generator/`, and SHA-256 `manifest.json`.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import heapq
import json
import platform
import shutil
import sqlite3
import tempfile
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from importlib.metadata import PackageNotFoundError, version as pkg_version
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field, model_validator

try:
    from pridelogix.inbound import DURATIONS, distribution_for, partition_full_cycle
except ImportError:  # Standalone fallback when bundle is copied outside the repository.
    DURATIONS = {
        ("20ft", "loose"): (150, 225, 300),
        ("40ft", "loose"): (270, 390, 510),
        ("40ft_high_cube", "loose"): (300, 435, 570),
        ("truck_lorry", "palletised"): (45, 60, 90),
        ("truck_lorry", "loose"): (75, 105, 150),
        **{(size, "palletised"): (60, 105, 150) for size in ("20ft", "40ft", "40ft_high_cube")},
    }

    def distribution_for(size: str, cargo: str) -> tuple[int, int, int]:
        return DURATIONS.get((size, cargo), DURATIONS[("40ft", "loose")])

    def partition_full_cycle(minutes: float, vehicle: str) -> tuple[float, float, float, float]:
        fixed = min(15 if vehicle == "container" else 10, minutes * 0.15)
        work = minutes - fixed
        return fixed, work * 0.72, work * 0.14, work * 0.14


CONTRACT = "pridelogix.scenarios.1"
GENERATOR_VERSION = "1.0.0"
TIME_ZONE_NAME = "Asia/Kuala_Lumpur"
MYT = ZoneInfo(TIME_ZONE_NAME)

STREAMS: dict[str, int] = {
    "customers": 1,
    "preferences": 2,
    "calendar_shocks": 3,
    "bookings": 4,
    "arrival_times": 5,
    "workload": 6,
    "staffing_supply": 7,
    "collection": 8,
}

SEGMENTS: tuple[str, ...] = ("retail", "manufacturing", "wholesale", "occasional")
MONTH_FACTORS: tuple[float, ...] = (
    0.95, 0.76, 0.92, 0.98, 1.00, 0.94, 0.80, 0.95, 1.05, 1.15, 1.30, 1.38
)
FREQUENCY_BANDS: tuple[float, ...] = (0.55, 1.10, 1.40, 2.35)
WEEKDAY_WEIGHTS: tuple[float, ...] = (1.10, 0.95, 0.85, 1.15, 1.20, 0.75)  # Mon..Sat, mean=1.0
RESERVE_PROBS: tuple[float, ...] = (0.20, 0.35, 0.30, 0.10, 0.05)

TABLE_ORDER: tuple[str, ...] = (
    "customers",
    "customer_preferences",
    "calendar_events",
    "requests",
    "request_details",
    "request_events",
    "arrivals",
    "workforce",
    "simulator_truth",
)


# ---------------------------------------------------------------------------
# SQLAlchemy 2.0 Core schema definition (strict contract `pridelogix.scenarios.1`)
# ---------------------------------------------------------------------------

def build_metadata() -> tuple[sa.MetaData, dict[str, sa.Table]]:
    meta = sa.MetaData()
    customers = sa.Table(
        "customers",
        meta,
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("created_at", sa.Text, nullable=False),
        sa.Column(
            "segment",
            sa.Text,
            sa.CheckConstraint("segment IN ('retail','manufacturing','wholesale','occasional')"),
            nullable=False,
        ),
    )
    customer_preferences = sa.Table(
        "customer_preferences",
        meta,
        sa.Column("customer_id", sa.Text, sa.ForeignKey("customers.id"), primary_key=True),
        sa.Column("revision", sa.Integer, sa.CheckConstraint("revision >= 1"), primary_key=True),
        sa.Column("effective_at", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
        sa.Column(
            "preferred_weekday",
            sa.Integer,
            sa.CheckConstraint("preferred_weekday IS NULL OR preferred_weekday BETWEEN 1 AND 6"),
            nullable=True,
        ),
        sa.Column(
            "arrival_preference",
            sa.Text,
            sa.CheckConstraint("arrival_preference IN ('morning','afternoon','not_sure')"),
            nullable=False,
        ),
        sa.Column(
            "typical_vehicle",
            sa.Text,
            sa.CheckConstraint("typical_vehicle IS NULL OR typical_vehicle IN ('container','lorry')"),
            nullable=True,
        ),
        sa.Column(
            "typical_cargo",
            sa.Text,
            sa.CheckConstraint("typical_cargo IS NULL OR typical_cargo IN ('loose','palletised')"),
            nullable=True,
        ),
        sa.Column(
            "lead_days",
            sa.Integer,
            sa.CheckConstraint("lead_days IS NULL OR lead_days >= 0"),
            nullable=True,
        ),
    )
    calendar_events = sa.Table(
        "calendar_events",
        meta,
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("day", sa.Text, nullable=False),
        sa.Column(
            "kind",
            sa.Text,
            sa.CheckConstraint("kind IN ('holiday','promotion','closure','disruption')"),
            nullable=False,
        ),
        sa.Column("label", sa.Text, nullable=False),
        sa.Column(
            "scope",
            sa.Text,
            sa.CheckConstraint("scope IN ('warehouse','customer')"),
            nullable=False,
        ),
        sa.Column("customer_id", sa.Text, sa.ForeignKey("customers.id"), nullable=True),
        sa.Column("demand_factor", sa.Float, sa.CheckConstraint("demand_factor >= 0.0"), nullable=False),
        sa.Column("closed", sa.Integer, sa.CheckConstraint("closed IN (0, 1)"), nullable=False),
        sa.Column("known_at", sa.Text, nullable=False),
        sa.CheckConstraint(
            "(scope = 'warehouse' AND customer_id IS NULL) OR (scope = 'customer' AND customer_id IS NOT NULL)",
            name="ck_calendar_scope_customer",
        ),
        sa.CheckConstraint(
            "NOT (scope = 'customer' AND closed = 1)",
            name="ck_calendar_only_warehouse_closes",
        ),
    )
    requests = sa.Table(
        "requests",
        meta,
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("customer_id", sa.Text, sa.ForeignKey("customers.id"), nullable=True),
        sa.Column("submitted_at", sa.Text, nullable=False),
        sa.Column("requested_day", sa.Text, nullable=False),
        sa.Column("vehicle", sa.Text, nullable=False),
        sa.Column("size", sa.Text, nullable=False),
        sa.Column("cargo", sa.Text, nullable=False),
        sa.Column("quantity", sa.Integer, sa.CheckConstraint("quantity > 0"), nullable=False),
        sa.Column("unit", sa.Text, nullable=False),
        sa.Column("urgent", sa.Integer, sa.CheckConstraint("urgent IN (0, 1)"), nullable=False),
        sa.Column("eta", sa.Integer, sa.CheckConstraint("eta BETWEEN 0 AND 1439"), nullable=False),
        sa.CheckConstraint(
            "(vehicle = 'container' AND size IN ('20ft','40ft','40ft_high_cube')) "
            "OR (vehicle = 'lorry' AND size = 'truck_lorry')",
            name="ck_request_vehicle_size",
        ),
        sa.CheckConstraint(
            "(cargo = 'loose' AND unit = 'cartons') OR (cargo = 'palletised' AND unit = 'pallets')",
            name="ck_request_cargo_unit",
        ),
    )
    request_details = sa.Table(
        "request_details",
        meta,
        sa.Column("request_id", sa.Text, sa.ForeignKey("requests.id"), primary_key=True),
        sa.Column(
            "arrival_preference",
            sa.Text,
            sa.CheckConstraint("arrival_preference IN ('morning','afternoon','not_sure')"),
            nullable=False,
        ),
        sa.Column(
            "sku_count",
            sa.Integer,
            sa.CheckConstraint("sku_count IS NULL OR sku_count > 0"),
            nullable=True,
        ),
        sa.Column(
            "mixed_load",
            sa.Text,
            sa.CheckConstraint("mixed_load IN ('yes','no','unknown')"),
            nullable=False,
        ),
        sa.Column(
            "special_handling",
            sa.Integer,
            sa.CheckConstraint("special_handling IN (0, 1)"),
            nullable=False,
        ),
    )
    request_events = sa.Table(
        "request_events",
        meta,
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("request_id", sa.Text, sa.ForeignKey("requests.id"), nullable=False),
        sa.Column(
            "kind",
            sa.Text,
            sa.CheckConstraint(
                "kind IN ('submitted','confirmed','postponed','waitlisted','rejected','eta','cancelled','no_show')"
            ),
            nullable=False,
        ),
        sa.Column("service_day", sa.Text, nullable=True),
        sa.Column(
            "eta",
            sa.Integer,
            sa.CheckConstraint("eta IS NULL OR eta BETWEEN 0 AND 1439"),
            nullable=True,
        ),
        sa.Column("effective_at", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
        sa.CheckConstraint(
            "kind NOT IN ('submitted','confirmed','postponed','eta') "
            "OR (service_day IS NOT NULL AND eta IS NOT NULL)",
            name="ck_event_service_eta_required",
        ),
    )
    sa.Index("ix_request_events_req_rec", request_events.c.request_id, request_events.c.recorded_at)
    arrivals = sa.Table(
        "arrivals",
        meta,
        sa.Column("request_id", sa.Text, sa.ForeignKey("requests.id"), primary_key=True),
        sa.Column("occurred_at", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
    )
    workforce = sa.Table(
        "workforce",
        meta,
        sa.Column("day", sa.Text, primary_key=True),
        sa.Column("cap", sa.Integer, sa.CheckConstraint("cap BETWEEN 2 AND 10"), nullable=False),
        sa.Column("published_at", sa.Text, nullable=False),
        sa.Column("disrupted", sa.Integer, sa.CheckConstraint("disrupted IN (0, 1)"), nullable=False),
        sa.Column("absences", sa.Integer, sa.CheckConstraint("absences BETWEEN 0 AND 3"), nullable=False),
        sa.Column("offered", sa.Integer, sa.CheckConstraint("offered BETWEEN 0 AND 4"), nullable=False),
        sa.Column("disclosed_at", sa.Text, nullable=False),
    )
    simulator_truth = sa.Table(
        "simulator_truth",
        meta,
        sa.Column("request_id", sa.Text, sa.ForeignKey("requests.id"), primary_key=True),
        sa.Column("setup", sa.Float, sa.CheckConstraint("setup > 0.0"), nullable=False),
        sa.Column("unload", sa.Float, sa.CheckConstraint("unload > 0.0"), nullable=False),
        sa.Column("checking", sa.Float, sa.CheckConstraint("checking > 0.0"), nullable=False),
        sa.Column("putaway", sa.Float, sa.CheckConstraint("putaway > 0.0"), nullable=False),
        sa.Column(
            "lag",
            sa.Integer,
            sa.CheckConstraint("lag = 0 OR lag BETWEEN 60 AND 240"),
            nullable=False,
        ),
    )
    tables = {
        "customers": customers,
        "customer_preferences": customer_preferences,
        "calendar_events": calendar_events,
        "requests": requests,
        "request_details": request_details,
        "request_events": request_events,
        "arrivals": arrivals,
        "workforce": workforce,
        "simulator_truth": simulator_truth,
    }
    return meta, tables


META, TABLES = build_metadata()


# ---------------------------------------------------------------------------
# Typed configuration & canonical hashing utilities
# ---------------------------------------------------------------------------

class ScenarioConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    dataset_id: str = "v41-dev-20261201-20270101"
    start: date = date(2026, 12, 1)
    end: date = date(2027, 1, 1)
    tail_end: date = date(2027, 1, 16)
    seed: int = 40001
    customers: int = Field(default=30, ge=4)
    late_entrants: int = Field(default=6, ge=0)
    anonymous_rate_per_month: float = Field(default=3.0, ge=0.0)
    container_loose_share: float = Field(default=0.83, ge=0.0, le=1.0)
    lorry_palletised_share: float = Field(default=0.91, ge=0.0, le=1.0)
    cancel_rate: float = Field(default=0.055, ge=0.0, le=0.5)
    customs_delay_rate: float = Field(default=0.06, ge=0.0, le=0.5)
    no_show_rate: float = Field(default=0.025, ge=0.0, le=0.5)
    disruption_rate: float = Field(default=0.10, ge=0.0, le=0.5)
    container_cap_per_day: int = Field(default=3, ge=1)
    lorry_cap_per_day: int = Field(default=5, ge=1)
    include_worked_example: bool = True
    include_challenge_fixture: bool = True
    include_invalid_fixtures: bool = True

    @model_validator(mode="after")
    def _validate_dates(self) -> "ScenarioConfig":
        if not (self.start <= self.end <= self.tail_end):
            raise ValueError("Require start <= end <= tail_end")
        return self


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest_obj(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# MYT time & operating-calendar helpers
# ---------------------------------------------------------------------------

def dt_myt(d: date, minutes_after_midnight: int = 0, seconds: int = 0) -> datetime:
    base = datetime.combine(d, time(0, 0), tzinfo=MYT)
    return base + timedelta(minutes=minutes_after_midnight, seconds=seconds)


def fmt_ts(dt: datetime) -> str:
    return dt.astimezone(MYT).isoformat(timespec="seconds")


def parse_ts(text: str) -> datetime:
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        raise ValueError(f"Timestamp missing timezone offset: {text}")
    return dt.astimezone(MYT)


def close_minute(d: date) -> int:
    return 960 if d.weekday() == 5 else 1080


def is_open_day(d: date, closed_dates: set[date]) -> bool:
    return d.weekday() != 6 and d not in closed_dates


def iter_dates(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def step_open_day(d: date, delta: int, closed_dates: set[date]) -> date:
    """Move forward (delta > 0) or backward (delta < 0) by |delta| open operating days."""
    step = 1 if delta >= 0 else -1
    remaining = abs(delta)
    cur = d
    while remaining > 0:
        cur += timedelta(days=step)
        if is_open_day(cur, closed_dates):
            remaining -= 1
    return cur


def next_open_on_or_after(d: date, closed_dates: set[date]) -> date:
    cur = d
    while not is_open_day(cur, closed_dates):
        cur += timedelta(days=1)
    return cur


def container_due_at(gate_dt: datetime, closed_dates: set[date]) -> datetime:
    """Gate day is day 0; skip Sundays & closures; due at closing on second subsequent open day."""
    due_day = step_open_day(gate_dt.astimezone(MYT).date(), 2, closed_dates)
    return dt_myt(due_day, close_minute(due_day))


def make_rng(seed: int, stream: str, *keys: int) -> np.random.Generator:
    return np.random.default_rng([seed, STREAMS[stream], *keys])


def draw_truth_row(seed: int, key: int, request_id: str, vehicle: str, size: str, cargo: str) -> dict[str, Any]:
    low, mode, high = distribution_for(size, cargo)
    duration = float(make_rng(seed, "workload", key).triangular(low, mode, high))
    setup, unload, checking, putaway = partition_full_cycle(duration, vehicle)
    lag = int(make_rng(seed, "collection", key).integers(60, 241)) if vehicle == "container" else 0
    return {
        "request_id": request_id,
        "setup": setup,
        "unload": unload,
        "checking": checking,
        "putaway": putaway,
        "lag": lag,
    }


# ---------------------------------------------------------------------------
# 1. Section 4 exact worked handoff fixture
# ---------------------------------------------------------------------------

def generate_worked_example() -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Exact 18-row validation fixture from Section 4 of `10-v4.1-scenario-dataset.md`."""
    tables: dict[str, list[dict[str, Any]]] = {
        "customers": [
            {"id": "C014", "created_at": "2025-02-01T08:00:00+08:00", "segment": "retail"},
            {"id": "C020", "created_at": "2025-01-01T08:00:00+08:00", "segment": "wholesale"},
        ],
        "customer_preferences": [
            {
                "customer_id": "C014",
                "revision": 1,
                "effective_at": "2025-03-01T08:00:00+08:00",
                "recorded_at": "2025-03-01T08:00:00+08:00",
                "preferred_weekday": 1,
                "arrival_preference": "morning",
                "typical_vehicle": "container",
                "typical_cargo": "loose",
                "lead_days": 5,
            }
        ],
        "calendar_events": [
            {
                "id": "E01",
                "day": "2026-02-02",
                "kind": "promotion",
                "label": "February restock",
                "scope": "customer",
                "customer_id": "C014",
                "demand_factor": 1.2,
                "closed": 0,
                "known_at": "2026-01-15T09:00:00+08:00",
            }
        ],
        "requests": [
            {
                "id": "R01",
                "customer_id": "C014",
                "submitted_at": "2026-01-28T12:00:00+08:00",
                "requested_day": "2026-02-02",
                "vehicle": "container",
                "size": "40ft",
                "cargo": "loose",
                "quantity": 1050,
                "unit": "cartons",
                "urgent": 0,
                "eta": 540,
            },
            {
                "id": "R02",
                "customer_id": "C020",
                "submitted_at": "2026-01-30T10:00:00+08:00",
                "requested_day": "2026-02-02",
                "vehicle": "lorry",
                "size": "truck_lorry",
                "cargo": "palletised",
                "quantity": 8,
                "unit": "pallets",
                "urgent": 1,
                "eta": 600,
            },
        ],
        "request_details": [
            {
                "request_id": "R01",
                "arrival_preference": "morning",
                "sku_count": 12,
                "mixed_load": "yes",
                "special_handling": 0,
            },
            {
                "request_id": "R02",
                "arrival_preference": "not_sure",
                "sku_count": 1,
                "mixed_load": "no",
                "special_handling": 0,
            },
        ],
        "request_events": [
            {
                "id": "E001",
                "request_id": "R01",
                "kind": "submitted",
                "service_day": "2026-02-02",
                "eta": 540,
                "effective_at": "2026-01-28T12:00:00+08:00",
                "recorded_at": "2026-01-28T12:00:00+08:00",
            },
            {
                "id": "E002",
                "request_id": "R01",
                "kind": "confirmed",
                "service_day": "2026-02-02",
                "eta": 540,
                "effective_at": "2026-01-28T12:01:00+08:00",
                "recorded_at": "2026-01-28T12:01:00+08:00",
            },
            {
                "id": "E003",
                "request_id": "R02",
                "kind": "submitted",
                "service_day": "2026-02-02",
                "eta": 600,
                "effective_at": "2026-01-30T10:00:00+08:00",
                "recorded_at": "2026-01-30T10:00:00+08:00",
            },
            {
                "id": "E004",
                "request_id": "R02",
                "kind": "confirmed",
                "service_day": "2026-02-02",
                "eta": 600,
                "effective_at": "2026-01-30T10:01:00+08:00",
                "recorded_at": "2026-01-30T10:01:00+08:00",
            },
            {
                "id": "E005",
                "request_id": "R02",
                "kind": "eta",
                "service_day": "2026-02-02",
                "eta": 620,
                "effective_at": "2026-02-02T09:50:00+08:00",
                "recorded_at": "2026-02-02T09:55:00+08:00",
            },
        ],
        "arrivals": [
            {
                "request_id": "R01",
                "occurred_at": "2026-02-02T09:07:00+08:00",
                "recorded_at": "2026-02-02T09:07:00+08:00",
            },
            {
                "request_id": "R02",
                "occurred_at": "2026-02-02T10:20:00+08:00",
                "recorded_at": "2026-02-02T10:23:00+08:00",
            },
        ],
        "workforce": [
            {
                "day": "2026-02-02",
                "cap": 8,
                "published_at": "2026-01-31T15:59:00+08:00",
                "disrupted": 1,
                "absences": 2,
                "offered": 3,
                "disclosed_at": "2026-02-02T08:00:00+08:00",
            }
        ],
        "simulator_truth": [
            {
                "request_id": "R01",
                "setup": 15.0,
                "unload": 270.0,
                "checking": 52.5,
                "putaway": 52.5,
                "lag": 120,
            },
            {
                "request_id": "R02",
                "setup": 9.0,
                "unload": 36.72,
                "checking": 7.14,
                "putaway": 7.14,
                "lag": 0,
            },
        ],
    }
    meta_info = {
        "split": "worked_example",
        "scenario_id": "handoff_20260202",
        "seed": 40001,
        "start": "2026-02-02",
        "end": "2026-02-02",
        "tail_end": "2026-02-02",
        "is_worked_example": True,
        "parameters": {"fixture": "section_4_exact_18_rows"},
    }
    return tables, meta_info


# ---------------------------------------------------------------------------
# 2. Stochastic world generator (`development/dev_40001`)
# ---------------------------------------------------------------------------

def _pick_eta_for_pref(pref: str, d: date, rng: np.random.Generator) -> int:
    sat = d.weekday() == 5
    if pref == "morning":
        return int(rng.integers(480, 720))
    if pref == "afternoon":
        return int(rng.integers(720, 885 if sat else 990))
    return int(rng.integers(480, 870 if sat else 960))


def _default_calendar_events(cfg: ScenarioConfig) -> list[dict[str, Any]]:
    """Synthetic calendar events inside the Dec 2026 - Jan 2027 range.

    All event names and dates are explicitly synthetic; none are company records.
    """
    candidates = [
        {
            "id": "CE001",
            "day": "2026-12-03",
            "kind": "promotion",
            "label": "Synthetic early-December customer restock",
            "scope": "customer",
            "customer_id": "C004",
            "demand_factor": 1.8,
            "closed": 0,
            "known_at": "2026-11-20T09:00:00+08:00",
        },
        {
            "id": "CE002",
            "day": "2026-12-10",
            "kind": "promotion",
            "label": "Synthetic mid-December peak campaign",
            "scope": "warehouse",
            "customer_id": None,
            "demand_factor": 1.45,
            "closed": 0,
            "known_at": "2026-11-25T10:00:00+08:00",
        },
        {
            "id": "CE003",
            "day": "2026-12-11",
            "kind": "promotion",
            "label": "Synthetic mid-December peak campaign",
            "scope": "warehouse",
            "customer_id": None,
            "demand_factor": 1.45,
            "closed": 0,
            "known_at": "2026-11-25T10:00:00+08:00",
        },
        {
            "id": "CE004",
            "day": "2026-12-15",
            "kind": "disruption",
            "label": "Synthetic port congestion advisory",
            "scope": "warehouse",
            "customer_id": None,
            "demand_factor": 0.85,
            "closed": 0,
            "known_at": "2026-12-14T14:30:00+08:00",
        },
        {
            "id": "CE005",
            "day": "2026-12-18",
            "kind": "promotion",
            "label": "Synthetic late-entrant launch wave",
            "scope": "customer",
            "customer_id": f"C{cfg.customers + min(3, max(1, cfg.late_entrants)):03d}" if cfg.late_entrants > 0 else "C001",
            "demand_factor": 2.4,
            "closed": 0,
            "known_at": "2026-12-12T11:00:00+08:00",
        },
        {
            "id": "CE006",
            "day": "2026-12-19",
            "kind": "promotion",
            "label": "Synthetic late-entrant launch wave",
            "scope": "customer",
            "customer_id": f"C{cfg.customers + min(3, max(1, cfg.late_entrants)):03d}" if cfg.late_entrants > 0 else "C001",
            "demand_factor": 2.1,
            "closed": 0,
            "known_at": "2026-12-12T11:00:00+08:00",
        },
        {
            "id": "CE007",
            "day": "2026-12-25",
            "kind": "holiday",
            "label": "Synthetic year-end public holiday",
            "scope": "warehouse",
            "customer_id": None,
            "demand_factor": 0.0,
            "closed": 1,
            "known_at": "2026-11-01T09:00:00+08:00",
        },
        {
            "id": "CE008",
            "day": "2026-12-28",
            "kind": "closure",
            "label": "Synthetic annual stocktake closure",
            "scope": "warehouse",
            "customer_id": None,
            "demand_factor": 0.0,
            "closed": 1,
            "known_at": "2026-12-18T10:00:00+08:00",
        },
        {
            "id": "CE009",
            "day": "2027-01-01",
            "kind": "holiday",
            "label": "Synthetic new-year reduced holiday shift",
            "scope": "warehouse",
            "customer_id": None,
            "demand_factor": 0.70,
            "closed": 0,
            "known_at": "2026-11-15T09:00:00+08:00",
        },
    ]
    return [
        ev for ev in candidates
        if cfg.start <= date.fromisoformat(ev["day"]) <= cfg.tail_end
    ]


def generate_stochastic_world(
    cfg: ScenarioConfig,
    *,
    split: str = "development",
    scenario_id: str | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    seed = cfg.seed
    scenario_id = scenario_id or f"dev_{seed}"
    total_customers = cfg.customers + cfg.late_entrants

    # 1. Customers & preferences (independent `customers` and `preferences` streams)
    customers: list[dict[str, Any]] = []
    customer_preferences: list[dict[str, Any]] = []
    profiles: dict[str, dict[str, Any]] = {}

    for idx in range(1, total_customers + 1):
        cid = f"C{idx:03d}"
        c_rng = make_rng(seed, "customers", idx)
        p_rng = make_rng(seed, "preferences", idx, 1)
        seg = SEGMENTS[(idx - 1) % len(SEGMENTS)]
        is_late = idx > cfg.customers

        if is_late:
            # Late entrants join between Nov 18 and Dec 14 of the start year/month
            offset_days = int(c_rng.integers(-12, 13))
            created_day = cfg.start + timedelta(days=offset_days)
            created_day = min(created_day, cfg.end - timedelta(days=3))
        else:
            # Established accounts registered 45 to 660 days before horizon start
            created_day = cfg.start - timedelta(days=int(c_rng.integers(45, 660)))

        # Ensure late-entrant campaign customer exists before its campaign announcement
        if idx == cfg.customers + min(3, max(1, cfg.late_entrants)) and cfg.late_entrants > 0:
            created_day = min(created_day, date(2026, 12, 5))

        created_dt = dt_myt(created_day, int(c_rng.integers(480, 960)))
        customers.append(
            {"id": cid, "created_at": fmt_ts(created_dt), "segment": seg}
        )

        # Base monthly frequency band with quiet/returning variation
        band = FREQUENCY_BANDS[(idx - 1) % len(FREQUENCY_BANDS)]
        # Make two accounts naturally quiet/returning
        if idx in (total_customers - cfg.late_entrants - 1, total_customers - cfg.late_entrants):
            rate = band * float(c_rng.uniform(0.15, 0.35))
        else:
            rate = band * float(c_rng.uniform(0.75, 1.35))

        container_prob_by_seg = {
            "retail": 0.68,
            "manufacturing": 0.56,
            "wholesale": 0.44,
            "occasional": 0.34,
        }
        container_prob = float(np.clip(container_prob_by_seg[seg] + c_rng.uniform(-0.12, 0.12), 0.15, 0.85))
        pref_weekday = None if p_rng.random() < 0.15 else int(p_rng.integers(1, 7))
        arr_pref = str(p_rng.choice(["morning", "afternoon", "not_sure"], p=[0.46, 0.36, 0.18]))
        typ_veh = None if p_rng.random() < 0.10 else ("container" if container_prob >= 0.5 else "lorry")
        typ_cargo = None if p_rng.random() < 0.10 else (
            "loose" if (typ_veh == "container" or (typ_veh is None and container_prob >= 0.5)) else "palletised"
        )
        lead_days = None if p_rng.random() < 0.10 else int(p_rng.integers(2, 11))

        # ~92% of accounts record an initial preference revision (leave a couple unset like C020)
        revisions: list[dict[str, Any]] = []
        if idx not in (20, total_customers):
            eff_dt = created_dt + timedelta(hours=int(p_rng.integers(0, 48)))
            rec_dt = eff_dt + timedelta(minutes=int(p_rng.integers(0, 30)))
            rev1 = {
                "customer_id": cid,
                "revision": 1,
                "effective_at": fmt_ts(eff_dt),
                "recorded_at": fmt_ts(rec_dt),
                "preferred_weekday": pref_weekday,
                "arrival_preference": arr_pref,
                "typical_vehicle": typ_veh,
                "typical_cargo": typ_cargo,
                "lead_days": lead_days,
            }
            customer_preferences.append(rev1)
            revisions.append(rev1)

            # ~18% of established accounts change preference early-to-mid horizon (revision 2)
            p2_rng = make_rng(seed, "preferences", idx, 2)
            if not is_late and p2_rng.random() < 0.18:
                span_days = max(6, (cfg.end - cfg.start).days)
                lo_day = min(3, span_days - 2)
                hi_day = min(max(lo_day + 2, span_days // 3 + 3), span_days - 1)
                change_day = cfg.start + timedelta(days=int(p2_rng.integers(lo_day, hi_day)))
                eff2 = dt_myt(change_day, int(p2_rng.integers(540, 960)))
                # Occasionally record preference revision slightly after effective time
                rec_delay = int(p2_rng.integers(15, 180)) if p2_rng.random() < 0.4 else 0
                rec2 = eff2 + timedelta(minutes=rec_delay)
                alt_pref = "afternoon" if arr_pref == "morning" else "morning"
                alt_wd = None if pref_weekday is None else ((pref_weekday % 6) + 1)
                rev2 = {
                    "customer_id": cid,
                    "revision": 2,
                    "effective_at": fmt_ts(eff2),
                    "recorded_at": fmt_ts(rec2),
                    "preferred_weekday": alt_wd,
                    "arrival_preference": alt_pref,
                    "typical_vehicle": typ_veh,
                    "typical_cargo": typ_cargo,
                    "lead_days": max(1, (lead_days or 4) - 1),
                }
                customer_preferences.append(rev2)
                revisions.append(rev2)

        profiles[cid] = {
            "idx": idx,
            "created_dt": created_dt,
            "segment": seg,
            "rate": rate,
            "container_prob": container_prob,
            "revisions": revisions,
            "default_lead": lead_days if lead_days is not None else int(c_rng.integers(2, 9)),
            "default_pref": arr_pref,
            "default_weekday": pref_weekday,
        }

    # 2. Calendar events (explicit synthetic events + shock indexing)
    calendar_events = _default_calendar_events(cfg)
    closed_dates: set[date] = {
        date.fromisoformat(ev["day"])
        for ev in calendar_events
        if ev["scope"] == "warehouse" and ev["closed"] == 1
    }
    closure_known_at: dict[date, datetime] = {
        date.fromisoformat(ev["day"]): parse_ts(ev["known_at"])
        for ev in calendar_events
        if ev["scope"] == "warehouse" and ev["closed"] == 1
    }
    events_by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for ev in calendar_events:
        events_by_day[date.fromisoformat(ev["day"])].append(ev)

    def active_pref_at(cid: str, when: datetime) -> dict[str, Any] | None:
        revs = profiles[cid]["revisions"]
        active = None
        for rev in revs:
            if parse_ts(rev["effective_at"]) <= when:
                active = rev
        return active

    # 3. Generate ALL requests before applying capacity (Section 2.3)
    horizon_days = iter_dates(cfg.start, cfg.end)
    open_days_in_month: Counter[tuple[int, int]] = Counter()
    for d in horizon_days:
        if d.weekday() != 6:  # nominal operating days before closures
            open_days_in_month[(d.year, d.month)] += 1
    # Normalize per full calendar month (approx 26 Mon-Sat days/month)
    NOMINAL_OPEN_PER_MONTH = 26.0

    raw_requests: list[dict[str, Any]] = []
    raw_details: dict[str, dict[str, Any]] = {}
    raw_truth: dict[str, dict[str, Any]] = {}
    req_counter = 0

    def create_request(
        *,
        cid: str | None,
        req_day: date,
        sub_dt: datetime,
        draw_rng: np.random.Generator,
        pref_override: dict[str, Any] | None = None,
    ) -> None:
        nonlocal req_counter
        req_counter += 1
        rid = f"R{req_counter:04d}"

        if cid is not None:
            prof = profiles[cid]
            pref = pref_override or active_pref_at(cid, sub_dt)
            c_prob = prof["container_prob"]
            if pref and pref["typical_vehicle"] and draw_rng.random() < 0.72:
                vehicle = pref["typical_vehicle"]
            else:
                vehicle = "container" if draw_rng.random() < c_prob else "lorry"
            declared_pref = (
                pref["arrival_preference"]
                if (pref and draw_rng.random() < 0.74)
                else str(draw_rng.choice(["morning", "afternoon", "not_sure"], p=[0.42, 0.36, 0.22]))
            )
        else:
            vehicle = "container" if draw_rng.random() < 0.48 else "lorry"
            declared_pref = str(draw_rng.choice(["morning", "afternoon", "not_sure"], p=[0.35, 0.35, 0.30]))

        box = vehicle == "container"
        size = (
            str(draw_rng.choice(["20ft", "40ft", "40ft_high_cube"], p=[0.47, 0.42, 0.11]))
            if box
            else "truck_lorry"
        )
        loose_p = cfg.container_loose_share if box else (1.0 - cfg.lorry_palletised_share)
        cargo = "loose" if draw_rng.random() < loose_p else "palletised"
        qty = int(draw_rng.integers(250, 1501)) if cargo == "loose" else int(draw_rng.integers(3, 27))
        unit = "cartons" if cargo == "loose" else "pallets"
        urgent = int(draw_rng.random() < 0.11)
        eta = _pick_eta_for_pref(declared_pref, req_day, draw_rng)

        # Ensure submission strictly precedes proposed service
        service_dt = dt_myt(req_day, eta)
        if sub_dt >= service_dt:
            sub_dt = service_dt - timedelta(hours=int(draw_rng.integers(3, 18)))
            if cid is not None and sub_dt < profiles[cid]["created_dt"]:
                # Skip impossible submission before customer creation
                req_counter -= 1
                return

        raw_requests.append(
            {
                "id": rid,
                "customer_id": cid,
                "submitted_at": fmt_ts(sub_dt),
                "requested_day": req_day.isoformat(),
                "vehicle": vehicle,
                "size": size,
                "cargo": cargo,
                "quantity": qty,
                "unit": unit,
                "urgent": urgent,
                "eta": eta,
            }
        )
        sku_count = (
            None
            if draw_rng.random() < 0.15
            else int(draw_rng.integers(1, 25) if box else draw_rng.integers(1, 13))
        )
        if sku_count is None:
            mixed = "unknown"
        elif sku_count == 1:
            mixed = "no"
        else:
            mixed = str(draw_rng.choice(["yes", "no", "unknown"], p=[0.74, 0.14, 0.12]))
        raw_details[rid] = {
            "request_id": rid,
            "arrival_preference": declared_pref,
            "sku_count": sku_count,
            "mixed_load": mixed,
            "special_handling": int(draw_rng.random() < 0.12),
        }
        raw_truth[rid] = draw_truth_row(seed, req_counter, rid, vehicle, size, cargo)

    for d in horizon_days:
        if d.weekday() == 6:  # Sunday always closed; no normal demand on Sundays
            continue
        day_ord = d.toordinal()
        month_fac = MONTH_FACTORS[d.month - 1]
        wd_fac = WEEKDAY_WEIGHTS[d.weekday()]
        day_events = events_by_day.get(d, [])

        # Warehouse-wide multiplicative factor (applied once).
        # For late-announced closures (e.g. Dec 28 known Dec 18), allow pre-announcement submissions
        # so the resolver demonstrates postponing a planned closed-day visit while keeping requested_day!
        wh_factor = 1.0
        has_late_closure = False
        for ev in day_events:
            if ev["scope"] == "warehouse":
                if ev["closed"] == 1:
                    known = parse_ts(ev["known_at"])
                    if known.date() > d - timedelta(days=14):
                        has_late_closure = True
                    else:
                        wh_factor *= float(ev["demand_factor"])
                else:
                    wh_factor *= float(ev["demand_factor"])

        # Named customer draws
        for idx in range(1, total_customers + 1):
            cid = f"C{idx:03d}"
            prof = profiles[cid]
            if prof["created_dt"].date() >= d:
                continue

            b_rng = make_rng(seed, "bookings", idx, day_ord)
            cust_factor = 1.0
            for ev in day_events:
                if ev["scope"] == "customer" and ev["customer_id"] == cid:
                    cust_factor *= float(ev["demand_factor"])

            # Soft weekday boost based on preference effective at nominal submission date
            est_sub = dt_myt(d - timedelta(days=prof["default_lead"]), 600)
            est_pref = active_pref_at(cid, est_sub)
            pref_wd = est_pref["preferred_weekday"] if est_pref else prof["default_weekday"]
            wd_pref_boost = 1.45 if (pref_wd is not None and pref_wd == d.isoweekday()) else 0.91

            lam = (prof["rate"] / NOMINAL_OPEN_PER_MONTH) * month_fac * wd_fac * wd_pref_boost * wh_factor * cust_factor
            # Keep closed-day demand very low on pre-known holidays, normal before late-announced closure
            if d in closed_dates and not has_late_closure:
                lam = 0.008  # rare mistaken holiday booking -> postponed to open day
            elif has_late_closure:
                lam *= 0.35

            draws = int(b_rng.poisson(max(0.0, lam)))
            for _ in range(draws):
                base_lead = (est_pref["lead_days"] if (est_pref and est_pref["lead_days"] is not None) else prof["default_lead"])
                lead = max(1, int(base_lead + b_rng.integers(-2, 4)))
                sub_day = d - timedelta(days=lead)
                if sub_day.weekday() == 6:
                    sub_day -= timedelta(days=1)
                sub_dt = dt_myt(sub_day, int(b_rng.integers(480, 1020)), int(b_rng.integers(0, 60)))
                if sub_dt < prof["created_dt"]:
                    sub_dt = prof["created_dt"] + timedelta(minutes=int(b_rng.integers(15, 240)))
                # If targeting a late-announced closure, force submission before closure announcement
                if has_late_closure and sub_dt >= closure_known_at[d]:
                    sub_dt = closure_known_at[d] - timedelta(days=int(b_rng.integers(1, 5)), minutes=int(b_rng.integers(15, 240)))
                    if sub_dt < prof["created_dt"]:
                        continue
                # Multi-vehicle submission (one request per vehicle)
                n_vehicles = 1 + int(b_rng.random() < 0.18)
                for _v in range(n_vehicles):
                    create_request(cid=cid, req_day=d, sub_dt=sub_dt, draw_rng=b_rng)

        # Unidentified / anonymous customer draws
        if d not in closed_dates:
            a_rng = make_rng(seed, "bookings", 9999, day_ord)
            anon_lam = (cfg.anonymous_rate_per_month / NOMINAL_OPEN_PER_MONTH) * month_fac * wd_fac * wh_factor
            for _ in range(int(a_rng.poisson(max(0.0, anon_lam)))):
                lead = int(a_rng.integers(1, 7))
                sub_day = d - timedelta(days=lead)
                if sub_day.weekday() == 6:
                    sub_day -= timedelta(days=1)
                sub_dt = dt_myt(sub_day, int(a_rng.integers(500, 1020)), int(a_rng.integers(0, 60)))
                create_request(cid=None, req_day=d, sub_dt=sub_dt, draw_rng=a_rng)

    # Sort requests by primary key after chronological ordering is determined
    chronological = sorted(raw_requests, key=lambda r: (r["submitted_at"], r["id"]))

    # 4. Capacity resolution, waitlist, postponement, cancellation, no-show & arrivals
    request_events: list[dict[str, Any]] = []
    arrivals: list[dict[str, Any]] = []
    booked: Counter[tuple[date, str]] = Counter()
    released_heap: list[tuple[datetime, tuple[date, str]]] = []
    waitlist_queue: list[tuple[dict[str, Any], datetime]] = []

    def add_event(
        rid: str,
        kind: str,
        eff: datetime,
        rec: datetime,
        service_day: date | None = None,
        eta: int | None = None,
    ) -> None:
        if rec < eff:
            raise AssertionError(f"Impossible event timestamps for {rid}: {eff} > {rec}")
        request_events.append(
            {
                "id": "",  # assigned sequentially after sorting by (request_id, effective_at, order)
                "request_id": rid,
                "kind": kind,
                "service_day": service_day.isoformat() if service_day is not None else None,
                "eta": eta,
                "effective_at": fmt_ts(eff),
                "recorded_at": fmt_ts(rec),
                "_order": len(request_events),
            }
        )

    def drain_cancellations_up_to(when: datetime) -> None:
        while released_heap and released_heap[0][0] <= when:
            _, slot = heapq.heappop(released_heap)
            booked[slot] = max(0, booked[slot] - 1)

    def cap_for(vehicle: str) -> int:
        return cfg.container_cap_per_day if vehicle == "container" else cfg.lorry_cap_per_day

    def schedule_post_confirmation(
        req: dict[str, Any],
        service_day: date,
        confirmed_rec: datetime,
        decision_rng: np.random.Generator,
        gate_rng: np.random.Generator,
    ) -> None:
        rid = req["id"]
        vehicle = req["vehicle"]
        eta_min = req["eta"]
        eta_dt = dt_myt(service_day, eta_min)

        # Cancellation (frees reservation ONLY after recorded_at disclosure!)
        if decision_rng.random() < cfg.cancel_rate and confirmed_rec + timedelta(minutes=30) < eta_dt:
            span_mins = max(10, int((eta_dt - confirmed_rec).total_seconds() // 60) - 15)
            cancel_eff = confirmed_rec + timedelta(minutes=int(decision_rng.integers(10, span_mins + 1)))
            rec_lag = int(decision_rng.integers(0, 16))
            cancel_rec = min(eta_dt - timedelta(minutes=1), cancel_eff + timedelta(minutes=rec_lag))
            if cancel_rec < cancel_eff:
                cancel_eff = cancel_rec
            add_event(rid, "cancelled", cancel_eff, cancel_rec)
            heapq.heappush(released_heap, (cancel_rec, (service_day, vehicle)))
            return

        # No-show (driver never arrives; disclosed after close on service_day)
        if gate_rng.random() < cfg.no_show_rate:
            ns_eff = dt_myt(service_day, close_minute(service_day) + int(gate_rng.integers(5, 35)))
            ns_rec = ns_eff + timedelta(minutes=int(gate_rng.integers(0, 15)))
            add_event(rid, "no_show", ns_eff, ns_rec)
            return

        # Actual arrival generated separately from booking
        offset_min = int(gate_rng.integers(-45, 122))
        extra_sec = int(gate_rng.integers(0, 60)) if gate_rng.random() < 0.35 else 0
        is_customs = gate_rng.random() < (cfg.customs_delay_rate * (1.45 if vehicle == "container" else 0.35))

        actual_day = service_day
        if is_customs:
            delay_days = int(gate_rng.integers(2, 6))
            actual_day = next_open_on_or_after(service_day + timedelta(days=delay_days), closed_dates)
            # Clamp within tail_end - 3 open days so container 2-open-day deadline fits in workforce
            max_gate_day = step_open_day(cfg.tail_end, -2, closed_dates)
            if actual_day > max_gate_day:
                actual_day = max_gate_day
            new_eta_min = int(np.clip(eta_min + int(gate_rng.integers(-30, 91)), 480, close_minute(actual_day) - 30))
            gate_dt = dt_myt(actual_day, new_eta_min + int(gate_rng.integers(-25, 65)), extra_sec)
            # Clamp gate >= opening 08:00 on actual_day
            open_dt = dt_myt(actual_day, 480)
            if gate_dt < open_dt:
                gate_dt = open_dt + timedelta(minutes=int(gate_rng.integers(0, 20)))
            rev_eff = max(
                confirmed_rec + timedelta(minutes=5),
                dt_myt(service_day, max(480, eta_min - int(gate_rng.integers(30, 150)))),
            )
            if rev_eff >= gate_dt:
                rev_eff = gate_dt - timedelta(minutes=30)
            rev_rec = rev_eff + timedelta(minutes=int(gate_rng.integers(5, 25)))
            add_event(rid, "eta", rev_eff, rev_rec, service_day=actual_day, eta=new_eta_min)
        else:
            gate_dt = eta_dt + timedelta(minutes=offset_min, seconds=extra_sec)
            open_dt = dt_myt(service_day, 480)
            if gate_dt < open_dt:
                gate_dt = open_dt + timedelta(minutes=int(gate_rng.integers(0, 15)), seconds=extra_sec)
            # Emit revised ETA when delayed significantly (> 35 min)
            if offset_min > 35 and gate_rng.random() < 0.65:
                rev_eta_min = min(1439, (gate_dt.hour * 60 + gate_dt.minute))
                rev_eff = max(confirmed_rec + timedelta(minutes=2), eta_dt - timedelta(minutes=int(gate_rng.integers(10, 40))))
                rev_eff = max(confirmed_rec + timedelta(minutes=1), min(rev_eff, gate_dt - timedelta(minutes=1)))
                rev_rec = rev_eff + timedelta(minutes=int(gate_rng.integers(3, 15)))
                add_event(rid, "eta", rev_eff, rev_rec, service_day=service_day, eta=rev_eta_min)

        # Late recording of physical gate (~18% of arrivals)
        gate_rec_delay = int(gate_rng.integers(2, 18)) if gate_rng.random() < 0.18 else 0
        gate_rec = gate_dt + timedelta(minutes=gate_rec_delay)
        arrivals.append(
            {
                "request_id": rid,
                "occurred_at": fmt_ts(gate_dt),
                "recorded_at": fmt_ts(gate_rec),
            }
        )

    for req in chronological:
        rid = req["id"]
        req_num = int(rid[1:])
        dec_rng = make_rng(seed, "bookings", 10_000_000 + req_num)
        gate_rng = make_rng(seed, "arrival_times", req_num)
        req_day = date.fromisoformat(req["requested_day"])
        sub_dt = parse_ts(req["submitted_at"])
        vehicle = req["vehicle"]

        add_event(rid, "submitted", sub_dt, sub_dt, service_day=req_day, eta=req["eta"])

        # Leave ~2% of late-horizon requests pending (submitted only, unresolved)
        if req_day >= cfg.end - timedelta(days=2) and dec_rng.random() < 0.12:
            continue

        decision_dt = sub_dt + timedelta(minutes=int(dec_rng.integers(1, 25)))
        drain_cancellations_up_to(decision_dt)

        # If target day is closed, resolve to an open date while keeping requested_day immutable
        if req_day in closed_dates or req_day.weekday() == 6:
            known = closure_known_at.get(req_day)
            if known is not None and decision_dt < known:
                # Waitlist pending site calendar confirmation, then postpone once closure is disclosed
                add_event(rid, "waitlisted", decision_dt, decision_dt)
                postpone_dt = known + timedelta(minutes=int(dec_rng.integers(5, 45)))
                drain_cancellations_up_to(postpone_dt)
                alt = next_open_on_or_after(req_day + timedelta(days=1), closed_dates)
                while booked[(alt, vehicle)] >= cap_for(vehicle):
                    alt = step_open_day(alt, 1, closed_dates)
                booked[(alt, vehicle)] += 1
                add_event(rid, "postponed", postpone_dt, postpone_dt, service_day=alt, eta=req["eta"])
                schedule_post_confirmation(req, alt, postpone_dt, dec_rng, gate_rng)
            else:
                alt = next_open_on_or_after(req_day + timedelta(days=1), closed_dates)
                while booked[(alt, vehicle)] >= cap_for(vehicle):
                    alt = step_open_day(alt, 1, closed_dates)
                booked[(alt, vehicle)] += 1
                add_event(rid, "postponed", decision_dt, decision_dt, service_day=alt, eta=req["eta"])
                schedule_post_confirmation(req, alt, decision_dt, dec_rng, gate_rng)
            continue

        # Normal open day capacity check (3 containers / 5 lorries)
        if booked[(req_day, vehicle)] < cap_for(vehicle):
            booked[(req_day, vehicle)] += 1
            add_event(rid, "confirmed", decision_dt, decision_dt, service_day=req_day, eta=req["eta"])
            schedule_post_confirmation(req, req_day, decision_dt, dec_rng, gate_rng)
        else:
            # Exceeded daily capacity -> postpone (~45%), waitlist (~30%), or reject (~25%)
            roll = dec_rng.random()
            if roll < 0.45:
                alt = step_open_day(req_day, 1, closed_dates)
                if booked[(alt, vehicle)] < cap_for(vehicle):
                    booked[(alt, vehicle)] += 1
                    add_event(rid, "postponed", decision_dt, decision_dt, service_day=alt, eta=req["eta"])
                    schedule_post_confirmation(req, alt, decision_dt, dec_rng, gate_rng)
                else:
                    add_event(rid, "rejected", decision_dt, decision_dt)
            elif roll < 0.75:
                add_event(rid, "waitlisted", decision_dt, decision_dt)
                waitlist_queue.append((req, decision_dt))
            else:
                add_event(rid, "rejected", decision_dt, decision_dt)

    # Resolve some waitlisted requests if cancellations freed capacity (leave others waitlisted!)
    for req, wl_dt in waitlist_queue:
        rid = req["id"]
        req_num = int(rid[1:])
        dec_rng = make_rng(seed, "bookings", 20_000_000 + req_num)
        gate_rng = make_rng(seed, "arrival_times", req_num)
        req_day = date.fromisoformat(req["requested_day"])
        vehicle = req["vehicle"]
        check_dt = min(dt_myt(req_day, 420), wl_dt + timedelta(hours=int(dec_rng.integers(4, 36))))
        if check_dt <= wl_dt:
            continue
        drain_cancellations_up_to(check_dt)
        if booked[(req_day, vehicle)] < cap_for(vehicle) and dec_rng.random() < 0.65:
            booked[(req_day, vehicle)] += 1
            add_event(rid, "confirmed", check_dt, check_dt, service_day=req_day, eta=req["eta"])
            schedule_post_confirmation(req, req_day, check_dt, dec_rng, gate_rng)
        elif dec_rng.random() < 0.35:
            add_event(rid, "rejected", check_dt, check_dt)
        # else: remains unresolved waitlisted!

    # Assign stable increasing event IDs within each request
    request_events.sort(key=lambda e: (e["request_id"], e["effective_at"], e["_order"]))
    for seq, ev in enumerate(request_events, start=1):
        ev["id"] = f"E{seq:05d}"
        ev.pop("_order", None)

    # 5. Workforce supply (independent `staffing_supply` stream, every open shift start..tail_end)
    workforce: list[dict[str, Any]] = []
    open_shift_days = [d for d in iter_dates(cfg.start, cfg.tail_end) if is_open_day(d, closed_dates)]
    # Pick one deterministic open day inside start..end to guarantee at least one 2-person day (Section 3.4)
    in_horizon_open = [d for d in open_shift_days if d <= cfg.end]
    two_person_day = in_horizon_open[int(make_rng(seed, "staffing_supply", 99, 1).integers(0, len(in_horizon_open)))]
    saturdays_in_horizon = [d for d in in_horizon_open if d.weekday() == 5 and d != two_person_day]
    low_sat_day = (
        saturdays_in_horizon[int(make_rng(seed, "staffing_supply", 99, 2).integers(0, len(saturdays_in_horizon)))]
        if saturdays_in_horizon
        else None
    )

    for d in open_shift_days:
        d_ord = d.toordinal()
        cap_rng = make_rng(seed, "staffing_supply", 1, d_ord)
        dis_rng = make_rng(seed, "staffing_supply", 2, d_ord)
        res_rng = make_rng(seed, "staffing_supply", 3, d_ord)

        if d == two_person_day:
            cap = 2
        elif d == low_sat_day:
            cap = int(cap_rng.integers(4, 6))
        elif d.weekday() == 5:
            cap = int(cap_rng.integers(4, 7) if cap_rng.random() < 0.45 else cap_rng.integers(7, 10))
        else:
            cap = int(cap_rng.integers(4, 7) if cap_rng.random() < 0.20 else cap_rng.integers(7, 11))

        disrupted = int(dis_rng.random() < cfg.disruption_rate)
        absences = int(dis_rng.integers(1, 4)) if disrupted else 0
        offered = int(res_rng.choice([0, 1, 2, 3, 4], p=RESERVE_PROBS))

        prev_open = step_open_day(d, -1, closed_dates)
        pub_dt = dt_myt(prev_open, close_minute(prev_open) - 1)
        disc_dt = dt_myt(d, 480)

        workforce.append(
            {
                "day": d.isoformat(),
                "cap": cap,
                "published_at": fmt_ts(pub_dt),
                "disrupted": disrupted,
                "absences": absences,
                "offered": offered,
                "disclosed_at": fmt_ts(disc_dt),
            }
        )

    tables = {
        "customers": sorted(customers, key=lambda r: r["id"]),
        "customer_preferences": sorted(customer_preferences, key=lambda r: (r["customer_id"], r["revision"])),
        "calendar_events": sorted(calendar_events, key=lambda r: r["id"]),
        "requests": sorted(raw_requests, key=lambda r: r["id"]),
        "request_details": sorted(raw_details.values(), key=lambda r: r["request_id"]),
        "request_events": sorted(request_events, key=lambda r: r["id"]),
        "arrivals": sorted(arrivals, key=lambda r: r["request_id"]),
        "workforce": sorted(workforce, key=lambda r: r["day"]),
        "simulator_truth": sorted(raw_truth.values(), key=lambda r: r["request_id"]),
    }
    meta_info = {
        "split": split,
        "scenario_id": scenario_id,
        "seed": seed,
        "start": cfg.start.isoformat(),
        "end": cfg.end.isoformat(),
        "tail_end": cfg.tail_end.isoformat(),
        "is_worked_example": False,
        "parameters": cfg.model_dump(mode="json"),
    }
    return tables, meta_info


# ---------------------------------------------------------------------------
# 3. Labelled Section 5 challenge fixture (`challenge/challenge_202612`)
# ---------------------------------------------------------------------------

def generate_challenge_fixture(cfg: ScenarioConfig) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Deterministic, schema-valid labelled challenge scenario outside main estimates.

    Guarantees explicit coverage of every single Section 5 challenge case within
    2026-12-01..2027-01-01 (+ completion tail through 2027-01-09).
    """
    ch_seed = cfg.seed + 900
    ch_start = date(2026, 12, 1)
    ch_end = date(2027, 1, 1)
    ch_tail = date(2027, 1, 9)

    customers = [
        {"id": "C001", "created_at": "2025-03-01T08:00:00+08:00", "segment": "retail"},
        {"id": "C002", "created_at": "2025-04-10T09:00:00+08:00", "segment": "manufacturing"},
        {"id": "C003", "created_at": "2025-06-15T08:30:00+08:00", "segment": "wholesale"},
        {"id": "C004", "created_at": "2026-12-10T09:00:00+08:00", "segment": "occasional"},  # structural shift new entrant
    ]
    customer_preferences = [
        {
            "customer_id": "C001",
            "revision": 1,
            "effective_at": "2025-03-01T09:00:00+08:00",
            "recorded_at": "2025-03-01T09:00:00+08:00",
            "preferred_weekday": 2,
            "arrival_preference": "morning",
            "typical_vehicle": "container",
            "typical_cargo": "loose",
            "lead_days": 4,
        },
        {
            # Customer preference change midway: morning -> afternoon
            "customer_id": "C001",
            "revision": 2,
            "effective_at": "2026-12-14T09:00:00+08:00",
            "recorded_at": "2026-12-14T10:30:00+08:00",
            "preferred_weekday": 4,
            "arrival_preference": "afternoon",
            "typical_vehicle": "container",
            "typical_cargo": "loose",
            "lead_days": 3,
        },
        {
            "customer_id": "C002",
            "revision": 1,
            "effective_at": "2025-04-10T10:00:00+08:00",
            "recorded_at": "2025-04-10T10:00:00+08:00",
            "preferred_weekday": 6,
            "arrival_preference": "morning",
            "typical_vehicle": "container",
            "typical_cargo": "loose",
            "lead_days": 5,
        },
        {
            "customer_id": "C004",
            "revision": 1,
            "effective_at": "2026-12-10T09:30:00+08:00",
            "recorded_at": "2026-12-10T09:30:00+08:00",
            "preferred_weekday": 5,
            "arrival_preference": "morning",
            "typical_vehicle": "lorry",
            "typical_cargo": "palletised",
            "lead_days": 2,
        },
    ]
    calendar_events = [
        {
            "id": "CH_E01",
            "day": "2026-12-18",
            "kind": "promotion",
            "label": "Synthetic structural-shift launch campaign",
            "scope": "customer",
            "customer_id": "C004",
            "demand_factor": 2.5,
            "closed": 0,
            "known_at": "2026-12-11T10:00:00+08:00",
        },
        {
            "id": "CH_E02",
            "day": "2026-12-25",
            "kind": "holiday",
            "label": "Synthetic year-end public holiday",
            "scope": "warehouse",
            "customer_id": None,
            "demand_factor": 0.0,
            "closed": 1,
            "known_at": "2026-11-01T09:00:00+08:00",
        },
        {
            "id": "CH_E03",
            "day": "2026-12-28",
            "kind": "closure",
            "label": "Synthetic Monday stocktake closure",
            "scope": "warehouse",
            "customer_id": None,
            "demand_factor": 0.0,
            "closed": 1,
            "known_at": "2026-12-18T10:00:00+08:00",
        },
    ]
    closed_dates = {date(2026, 12, 25), date(2026, 12, 28)}

    # Build requests covering all 10 Section 5 challenge cases
    requests: list[dict[str, Any]] = []
    request_details: list[dict[str, Any]] = []
    request_events: list[dict[str, Any]] = []
    arrivals: list[dict[str, Any]] = []
    simulator_truth: list[dict[str, Any]] = []
    ev_seq = 0

    def add_ev(rid: str, kind: str, eff: str, rec: str, sday: str | None = None, eta: int | None = None) -> None:
        nonlocal ev_seq
        ev_seq += 1
        request_events.append(
            {
                "id": f"CEV{ev_seq:04d}",
                "request_id": rid,
                "kind": kind,
                "service_day": sday,
                "eta": eta,
                "effective_at": eff,
                "recorded_at": rec,
            }
        )

    def add_job(
        rid: str,
        key: int,
        cid: str | None,
        sub: str,
        rday: str,
        veh: str,
        size: str,
        cargo: str,
        qty: int,
        urgent: int,
        eta: int,
        arr_pref: str,
        sku: int | None,
        mixed: str,
        spec: int,
    ) -> None:
        requests.append(
            {
                "id": rid,
                "customer_id": cid,
                "submitted_at": sub,
                "requested_day": rday,
                "vehicle": veh,
                "size": size,
                "cargo": cargo,
                "quantity": qty,
                "unit": "cartons" if cargo == "loose" else "pallets",
                "urgent": urgent,
                "eta": eta,
            }
        )
        request_details.append(
            {
                "request_id": rid,
                "arrival_preference": arr_pref,
                "sku_count": sku,
                "mixed_load": mixed,
                "special_handling": spec,
            }
        )
        simulator_truth.append(draw_truth_row(ch_seed, key, rid, veh, size, cargo))
        add_ev(rid, "submitted", sub, sub, rday, eta)

    # Case 1 + 2 (early preference rev 1 = morning, quiet week 1 has Dec 2 zero arrivals):
    # CH001: C001 before preference change (morning), Dec 1 Tue
    add_job("CH001", 1, "C001", "2026-11-26T10:00:00+08:00", "2026-12-01", "container", "40ft", "loose", 980, 0, 540, "morning", 10, "yes", 0)
    add_ev("CH001", "confirmed", "2026-11-26T10:05:00+08:00", "2026-11-26T10:05:00+08:00", "2026-12-01", 540)
    arrivals.append({"request_id": "CH001", "occurred_at": "2026-12-01T09:04:00+08:00", "recorded_at": "2026-12-01T09:04:00+08:00"})

    # Case 6 (Concurrent work pair on Tue 2026-12-08, cap=8):
    # First order finishes unloading early so its checking/putaway overlaps second unload
    add_job("CH002", 2, "C002", "2026-12-02T09:00:00+08:00", "2026-12-08", "container", "20ft", "palletised", 14, 0, 500, "morning", 4, "yes", 0)
    add_ev("CH002", "confirmed", "2026-12-02T09:02:00+08:00", "2026-12-02T09:02:00+08:00", "2026-12-08", 500)
    arrivals.append({"request_id": "CH002", "occurred_at": "2026-12-08T08:15:00+08:00", "recorded_at": "2026-12-08T08:15:00+08:00"})

    add_job("CH003", 3, "C003", "2026-12-03T11:00:00+08:00", "2026-12-08", "container", "40ft", "loose", 1120, 0, 570, "morning", 14, "yes", 1)
    add_ev("CH003", "confirmed", "2026-12-03T11:02:00+08:00", "2026-12-03T11:02:00+08:00", "2026-12-08", 570)
    arrivals.append({"request_id": "CH003", "occurred_at": "2026-12-08T09:28:00+08:00", "recorded_at": "2026-12-08T09:35:00+08:00"})  # late-entered gate

    # Case 5a (Saturday backlog with OPEN Monday: Sat 2026-12-12 -> due Tue 2026-12-15 18:00)
    # + 15:55 Saturday lorry whose unloading cannot fit before 16:00 close!
    add_job("CH004", 4, "C002", "2026-12-07T09:00:00+08:00", "2026-12-12", "container", "40ft_high_cube", "loose", 1420, 0, 780, "afternoon", 18, "yes", 0)
    add_ev("CH004", "confirmed", "2026-12-07T09:03:00+08:00", "2026-12-07T09:03:00+08:00", "2026-12-12", 780)
    arrivals.append({"request_id": "CH004", "occurred_at": "2026-12-12T13:10:00+08:00", "recorded_at": "2026-12-12T13:10:00+08:00"})

    add_job("CH005", 5, "C003", "2026-12-09T14:00:00+08:00", "2026-12-12", "lorry", "truck_lorry", "palletised", 12, 1, 900, "afternoon", 3, "no", 0)
    add_ev("CH005", "confirmed", "2026-12-09T14:02:00+08:00", "2026-12-09T14:02:00+08:00", "2026-12-12", 900)
    add_ev("CH005", "eta", "2026-12-12T14:40:00+08:00", "2026-12-12T14:48:00+08:00", "2026-12-12", 955)
    arrivals.append({"request_id": "CH005", "occurred_at": "2026-12-12T15:55:00+08:00", "recorded_at": "2026-12-12T15:56:00+08:00"})

    # Case 2 (C001 AFTER preference change rev 2 = afternoon), Case 9 (anonymous, repeated customer, same-minute gates),
    # Case 10 (structural shift campaign by C004 on 2026-12-18), Case 1 (peak day = 2026-12-18 with 6 arrivals & capacity refusals),
    # Case 3 (declined/rejected + later cancellation):
    add_job("CH006", 6, "C001", "2026-12-15T09:00:00+08:00", "2026-12-18", "container", "40ft", "loose", 1040, 0, 810, "afternoon", 11, "yes", 0)
    add_ev("CH006", "confirmed", "2026-12-15T09:02:00+08:00", "2026-12-15T09:02:00+08:00", "2026-12-18", 810)
    arrivals.append({"request_id": "CH006", "occurred_at": "2026-12-18T13:30:00+08:00", "recorded_at": "2026-12-18T13:30:00+08:00"})

    # Same-minute gate pair (CH007 anonymous + CH008 C004 both arrive at 2026-12-18T09:15:00+08:00!)
    add_job("CH007", 7, None, "2026-12-15T10:00:00+08:00", "2026-12-18", "container", "20ft", "loose", 620, 0, 555, "morning", None, "unknown", 0)
    add_ev("CH007", "confirmed", "2026-12-15T10:02:00+08:00", "2026-12-15T10:02:00+08:00", "2026-12-18", 555)
    arrivals.append({"request_id": "CH007", "occurred_at": "2026-12-18T09:15:00+08:00", "recorded_at": "2026-12-18T09:15:00+08:00"})

    # Repeated customer C004 (structural shift launch wave: 3 vehicles on 2026-12-18)
    add_job("CH008", 8, "C004", "2026-12-15T11:00:00+08:00", "2026-12-18", "lorry", "truck_lorry", "palletised", 16, 0, 555, "morning", 5, "yes", 0)
    add_ev("CH008", "confirmed", "2026-12-15T11:02:00+08:00", "2026-12-15T11:02:00+08:00", "2026-12-18", 555)
    arrivals.append({"request_id": "CH008", "occurred_at": "2026-12-18T09:15:00+08:00", "recorded_at": "2026-12-18T09:20:00+08:00"})

    add_job("CH009", 9, "C004", "2026-12-15T11:00:00+08:00", "2026-12-18", "lorry", "truck_lorry", "palletised", 18, 0, 660, "morning", 6, "yes", 0)
    add_ev("CH009", "confirmed", "2026-12-15T11:03:00+08:00", "2026-12-15T11:03:00+08:00", "2026-12-18", 660)
    arrivals.append({"request_id": "CH009", "occurred_at": "2026-12-18T11:05:00+08:00", "recorded_at": "2026-12-18T11:05:00+08:00"})

    add_job("CH010", 10, "C004", "2026-12-15T11:05:00+08:00", "2026-12-18", "container", "40ft", "palletised", 22, 1, 720, "afternoon", 8, "yes", 1)
    add_ev("CH010", "confirmed", "2026-12-15T11:07:00+08:00", "2026-12-15T11:07:00+08:00", "2026-12-18", 720)
    arrivals.append({"request_id": "CH010", "occurred_at": "2026-12-18T12:12:00+08:00", "recorded_at": "2026-12-18T12:12:00+08:00"})

    # 4th container requested for 2026-12-18 -> rejected (cap=3 hit by CH006, CH007, CH010)
    add_job("CH011", 11, "C002", "2026-12-15T13:00:00+08:00", "2026-12-18", "container", "20ft", "loose", 750, 0, 600, "morning", 7, "yes", 0)
    add_ev("CH011", "rejected", "2026-12-15T13:05:00+08:00", "2026-12-15T13:05:00+08:00")

    # Later cancellation (confirmed then cancelled -> zero gate!)
    add_job("CH012", 12, "C003", "2026-12-14T15:00:00+08:00", "2026-12-18", "lorry", "truck_lorry", "loose", 420, 0, 840, "afternoon", 4, "no", 0)
    add_ev("CH012", "confirmed", "2026-12-14T15:02:00+08:00", "2026-12-14T15:02:00+08:00", "2026-12-18", 840)
    add_ev("CH012", "cancelled", "2026-12-17T11:20:00+08:00", "2026-12-17T11:30:00+08:00")

    # 4th container arriving on 2026-12-18 via earlier customs delay (requested Dec 15 -> arrived Dec 18!)
    add_job("CH013", 13, "C002", "2026-12-10T09:00:00+08:00", "2026-12-15", "container", "20ft", "loose", 810, 0, 600, "morning", 9, "yes", 0)
    add_ev("CH013", "confirmed", "2026-12-10T09:05:00+08:00", "2026-12-10T09:05:00+08:00", "2026-12-15", 600)
    add_ev("CH013", "eta", "2026-12-15T09:10:00+08:00", "2026-12-15T09:22:00+08:00", "2026-12-18", 870)
    arrivals.append({"request_id": "CH013", "occurred_at": "2026-12-18T14:40:00+08:00", "recorded_at": "2026-12-18T14:40:00+08:00"})

    # Case 5b (Saturday backlog with CLOSED Monday Dec 28: Sat 2026-12-26 -> due Wed 2026-12-30 18:00!)
    add_job("CH014", 14, "C001", "2026-12-21T10:00:00+08:00", "2026-12-26", "container", "40ft", "loose", 1250, 0, 810, "afternoon", 15, "yes", 0)
    add_ev("CH014", "confirmed", "2026-12-21T10:03:00+08:00", "2026-12-21T10:03:00+08:00", "2026-12-26", 810)
    arrivals.append({"request_id": "CH014", "occurred_at": "2026-12-26T13:35:00+08:00", "recorded_at": "2026-12-26T13:35:00+08:00"})

    # Planned closed-day visit resolved to open date (requested closed Mon Dec 28 -> postponed Tue Dec 29)
    add_job("CH015", 15, "C003", "2026-12-16T09:00:00+08:00", "2026-12-28", "lorry", "truck_lorry", "palletised", 10, 0, 600, "morning", 2, "no", 0)
    add_ev("CH015", "waitlisted", "2026-12-16T09:05:00+08:00", "2026-12-16T09:05:00+08:00")
    add_ev("CH015", "postponed", "2026-12-18T10:15:00+08:00", "2026-12-18T10:15:00+08:00", "2026-12-29", 600)
    arrivals.append({"request_id": "CH015", "occurred_at": "2026-12-29T10:08:00+08:00", "recorded_at": "2026-12-29T10:08:00+08:00"})

    # Case 4 (Month & year boundary crossing: requested Dec 30 -> customs delay -> Jan 2 gate!)
    add_job("CH016", 16, "C002", "2026-12-23T11:00:00+08:00", "2026-12-30", "container", "40ft", "loose", 1180, 0, 540, "morning", 13, "yes", 0)
    add_ev("CH016", "confirmed", "2026-12-23T11:04:00+08:00", "2026-12-23T11:04:00+08:00", "2026-12-30", 540)
    add_ev("CH016", "eta", "2026-12-30T08:20:00+08:00", "2026-12-30T08:35:00+08:00", "2027-01-02", 570)
    arrivals.append({"request_id": "CH016", "occurred_at": "2027-01-02T09:33:00+08:00", "recorded_at": "2027-01-02T09:33:00+08:00"})

    # No-show + pending request on 2027-01-01
    add_job("CH017", 17, "C003", "2026-12-26T10:00:00+08:00", "2026-12-31", "lorry", "truck_lorry", "palletised", 9, 0, 660, "morning", 3, "no", 0)
    add_ev("CH017", "confirmed", "2026-12-26T10:04:00+08:00", "2026-12-26T10:04:00+08:00", "2026-12-31", 660)
    add_ev("CH017", "no_show", "2026-12-31T18:15:00+08:00", "2026-12-31T18:20:00+08:00")

    add_job("CH018", 18, "C004", "2026-12-31T16:30:00+08:00", "2027-01-01", "lorry", "truck_lorry", "palletised", 11, 0, 600, "morning", 4, "yes", 0)
    # CH018 remains pending (submitted only)

    # Workforce across all open shifts from 2026-12-01..2027-01-09 with explicit Cases 7 & 8:
    # - Pool & tier days (offers 0, 2, 4)
    # - Workforce disruption with zero reserves (2026-12-09: cap=6, disrupted=1, absences=2, offered=0)
    # - Reserves exceeding remaining capacity (2026-12-10: cap=2, disrupted=0, absences=0, offered=3; also 2026-12-17: cap=4, disrupted=0, absences=0, offered=4)
    # - Low Saturday cap (2026-12-12: cap=4; 2026-12-26: cap=4)
    # - Multi-day closure publication jump (2026-12-29 published 2026-12-26T15:59:00+08:00!)
    special_wf: dict[date, tuple[int, int, int, int]] = {
        date(2026, 12, 8): (8, 0, 0, 2),   # concurrent work day, offered=2 (pool-of-3 -> 2 calls @ 1.25x)
        date(2026, 12, 9): (6, 1, 2, 0),   # disruption + ZERO reserves (pool-of-3 -> 0 calls)
        date(2026, 12, 10): (2, 0, 0, 3),  # two-person day + reserves exceed remaining capacity!
        date(2026, 12, 12): (4, 0, 0, 2),  # low Saturday cap + backlog + 15:55 lorry
        date(2026, 12, 17): (8, 1, 2, 4),  # offered=4 (pool-of-3 -> 3 calls @ 2.0x on all 3!)
        date(2026, 12, 18): (9, 0, 0, 3),  # peak day
        date(2026, 12, 26): (4, 1, 1, 2),  # low Saturday cap before closed Mon Dec 28
    }
    workforce: list[dict[str, Any]] = []
    for d in iter_dates(ch_start, ch_tail):
        if not is_open_day(d, closed_dates):
            continue
        if d in special_wf:
            cap, dis, absn, off = special_wf[d]
        else:
            r = make_rng(ch_seed, "staffing_supply", 1, d.toordinal())
            cap = int(r.integers(5, 9))
            dis = 0
            absn = 0
            off = int(r.choice([0, 1, 2, 3, 4], p=RESERVE_PROBS))
        prev_open = step_open_day(d, -1, closed_dates)
        workforce.append(
            {
                "day": d.isoformat(),
                "cap": cap,
                "published_at": fmt_ts(dt_myt(prev_open, close_minute(prev_open) - 1)),
                "disrupted": dis,
                "absences": absn,
                "offered": off,
                "disclosed_at": fmt_ts(dt_myt(d, 480)),
            }
        )

    tables = {
        "customers": sorted(customers, key=lambda r: r["id"]),
        "customer_preferences": sorted(customer_preferences, key=lambda r: (r["customer_id"], r["revision"])),
        "calendar_events": sorted(calendar_events, key=lambda r: r["id"]),
        "requests": sorted(requests, key=lambda r: r["id"]),
        "request_details": sorted(request_details, key=lambda r: r["request_id"]),
        "request_events": sorted(request_events, key=lambda r: r["id"]),
        "arrivals": sorted(arrivals, key=lambda r: r["request_id"]),
        "workforce": sorted(workforce, key=lambda r: r["day"]),
        "simulator_truth": sorted(simulator_truth, key=lambda r: r["request_id"]),
    }
    meta_info = {
        "split": "challenge",
        "scenario_id": "challenge_202612",
        "seed": ch_seed,
        "start": ch_start.isoformat(),
        "end": ch_end.isoformat(),
        "tail_end": ch_tail.isoformat(),
        "is_worked_example": False,
        "parameters": {"fixture": "section_5_challenge_coverage"},
    }
    return tables, meta_info


# ---------------------------------------------------------------------------
# 4. Persistence, verification & comprehensive checks.json builder
# ---------------------------------------------------------------------------

def write_world_sqlite_and_csv(folder: Path, tables: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """Write authoritative closed SQLite DB (DELETE journal, no sidecars) and matching CSVs."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    if folder.exists():
        raise FileExistsError(f"Refusing to overwrite existing scenario directory: {folder}")

    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        stage = Path(tmp) / "stage"
        csv_dir = stage / "csv"
        csv_dir.mkdir(parents=True)
        db_path = stage / "warehouse.db"

        engine = sa.create_engine(
            sa.URL.create("sqlite", database=str(db_path)),
            poolclass=sa.pool.NullPool,
        )
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql("PRAGMA journal_mode=DELETE")
                conn.exec_driver_sql("PRAGMA foreign_keys=ON")
                META.create_all(conn)
                for name in TABLE_ORDER:
                    rows = tables[name]
                    if rows:
                        conn.execute(TABLES[name].insert(), rows)
            # Reopen cleanly and export sorted CSVs directly from SQLite
            exported: dict[str, list[dict[str, Any]]] = {}
            with engine.connect() as conn:
                if conn.exec_driver_sql("PRAGMA integrity_check").scalar() != "ok":
                    raise ValueError("SQLite integrity_check failed")
                if conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall():
                    raise ValueError("SQLite foreign_key_check failed")
                for name in TABLE_ORDER:
                    table = TABLES[name]
                    fields = list(table.c.keys())
                    rows = [
                        dict(r)
                        for r in conn.execute(
                            sa.select(table).order_by(*table.primary_key.columns)
                        ).mappings()
                    ]
                    exported[name] = rows
                    csv_path = csv_dir / f"{name}.csv"
                    with csv_path.open("x", encoding="utf-8", newline="") as fh:
                        writer = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
                        writer.writeheader()
                        for row in rows:
                            writer.writerow({k: "" if row[k] is None else row[k] for k in fields})
        finally:
            engine.dispose()

        # Verify no WAL/SHM/journal sidecars remain
        sidecars = [p.name for p in stage.iterdir() if p.name.startswith("warehouse.db-")]
        if sidecars:
            raise RuntimeError(f"Unexpected SQLite sidecars left behind: {sidecars}")

        stage.rename(folder)
    return exported


def reconcile_request_states(
    tables: dict[str, list[dict[str, Any]]],
) -> dict[str, dict[str, Any]]:
    """Reconcile every request to one unambiguous current state and validate event order."""
    events_by_req: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ev in tables["request_events"]:
        events_by_req[ev["request_id"]].append(ev)
    arrivals_by_req = {a["request_id"]: a for a in tables["arrivals"]}
    customers_by_id = {c["id"]: c for c in tables["customers"]}

    states: dict[str, dict[str, Any]] = {}
    for req in tables["requests"]:
        rid = req["id"]
        sub_dt = parse_ts(req["submitted_at"])
        req_day = date.fromisoformat(req["requested_day"])
        proposed_dt = dt_myt(req_day, req["eta"])
        if sub_dt >= proposed_dt:
            raise ValueError(f"{rid}: submitted_at {req['submitted_at']} does not precede service {proposed_dt}")
        if req["customer_id"] is not None:
            cust = customers_by_id.get(req["customer_id"])
            if cust is None:
                raise ValueError(f"{rid}: unknown customer_id {req['customer_id']}")
            if parse_ts(cust["created_at"]) > sub_dt:
                raise ValueError(f"{rid}: customer registration {cust['created_at']} after submission {req['submitted_at']}")

        evs = sorted(events_by_req.get(rid, []), key=lambda e: e["id"])
        if not evs or evs[0]["kind"] != "submitted":
            raise ValueError(f"{rid}: request_events must start with submitted")
        if sum(1 for e in evs if e["kind"] == "submitted") != 1:
            raise ValueError(f"{rid}: expected exactly one submitted event")
        if evs[0]["service_day"] != req["requested_day"] or evs[0]["eta"] != req["eta"]:
            raise ValueError(f"{rid}: submitted event disagrees with immutable requests row")

        prev_eff: datetime | None = None
        prev_rec: datetime | None = None
        status = "pending"
        active_day = req["requested_day"]
        active_eta = req["eta"]
        had_postponement = False
        had_eta_revision = False
        had_late_event = False
        terminal = False

        for ev in evs:
            eff = parse_ts(ev["effective_at"])
            rec = parse_ts(ev["recorded_at"])
            if eff > rec:
                raise ValueError(f"{rid}/{ev['id']}: effective_at > recorded_at")
            if rec > eff:
                had_late_event = True
            if prev_eff is not None and (eff < prev_eff or rec < prev_rec):
                raise ValueError(f"{rid}/{ev['id']}: non-monotonic event timestamps")
            prev_eff, prev_rec = eff, rec

            kind = ev["kind"]
            if terminal:
                raise ValueError(f"{rid}/{ev['id']}: event '{kind}' after terminal state '{status}'")
            if kind == "submitted":
                status = "pending"
            elif kind == "confirmed":
                status = "confirmed"
                active_day = ev["service_day"]
                active_eta = ev["eta"]
            elif kind == "postponed":
                status = "postponed"
                had_postponement = True
                active_day = ev["service_day"]
                active_eta = ev["eta"]
            elif kind == "waitlisted":
                status = "waitlisted"
            elif kind == "rejected":
                status = "rejected"
                terminal = True
            elif kind == "eta":
                if status not in ("confirmed", "postponed"):
                    raise ValueError(f"{rid}/{ev['id']}: eta revision in state {status}")
                had_eta_revision = True
                active_day = ev["service_day"]
                active_eta = ev["eta"]
            elif kind == "cancelled":
                status = "cancelled"
                terminal = True
            elif kind == "no_show":
                status = "no_show"
                terminal = True

        arr = arrivals_by_req.get(rid)
        if arr is not None:
            if status not in ("confirmed", "postponed"):
                raise ValueError(f"{rid}: arrival recorded for non-active state '{status}'")
            occ = parse_ts(arr["occurred_at"])
            rec = parse_ts(arr["recorded_at"])
            if occ > rec:
                raise ValueError(f"{rid}: arrival occurred_at > recorded_at")
            if occ < sub_dt:
                raise ValueError(f"{rid}: arrival occurred before submission")
            final_state = "arrived"
        else:
            final_state = status

        states[rid] = {
            "state": final_state,
            "service_day": active_day,
            "eta": active_eta,
            "postponed": had_postponement,
            "eta_revised": had_eta_revision,
            "late_event": had_late_event,
            "arrived": arr is not None,
            "arrival_day": parse_ts(arr["occurred_at"]).date().isoformat() if arr else None,
            "arrival_late_recorded": (parse_ts(arr["recorded_at"]) > parse_ts(arr["occurred_at"])) if arr else False,
        }
    return states


def verify_world(folder: Path, meta_info: dict[str, Any] | None = None) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Verify SQLite integrity, FKs, CSV exact agreement, temporal invariants, and compute checks."""
    db_path = (folder / "warehouse.db").resolve(strict=True)
    sidecars = [p.name for p in folder.iterdir() if p.name.startswith("warehouse.db-")]
    if sidecars:
        raise ValueError(f"SQLite sidecars present: {sidecars}")

    engine = sa.create_engine(
        f"sqlite:///{db_path.as_uri()}?mode=ro&uri=true",
        poolclass=sa.pool.NullPool,
    )
    loaded: dict[str, list[dict[str, Any]]] = {}
    try:
        with engine.connect() as conn:
            integrity = conn.exec_driver_sql("PRAGMA integrity_check").scalar()
            fk_rows = conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
            jmode = conn.exec_driver_sql("PRAGMA journal_mode").scalar()
            if integrity != "ok" or fk_rows:
                raise ValueError(f"SQLite check failed: integrity={integrity}, fk_rows={len(fk_rows)}")
            existing_tables = set(sa.inspect(conn).get_table_names())
            if existing_tables != set(TABLE_ORDER):
                raise ValueError(f"Table set mismatch: {existing_tables} != {set(TABLE_ORDER)}")

            for name in TABLE_ORDER:
                table = TABLES[name]
                fields = list(table.c.keys())
                db_cols = [c["name"] for c in sa.inspect(conn).get_columns(name)]
                if db_cols != fields:
                    raise ValueError(f"{name}: column mismatch {db_cols} != {fields}")
                rows = [
                    dict(r)
                    for r in conn.execute(
                        sa.select(table).order_by(*table.primary_key.columns)
                    ).mappings()
                ]
                loaded[name] = rows

                csv_path = folder / "csv" / f"{name}.csv"
                raw_bytes = csv_path.read_bytes()
                if b"\r\n" in raw_bytes:
                    raise ValueError(f"{csv_path}: CRLF line endings found; contract requires LF")
                with csv_path.open("r", encoding="utf-8", newline="") as fh:
                    reader = csv.reader(fh)
                    header = next(reader)
                    if header != fields:
                        raise ValueError(f"{csv_path}: header mismatch {header} != {fields}")
                    csv_rows = list(reader)
                expected_rows = [["" if row[k] is None else str(row[k]) for k in fields] for row in rows]
                if csv_rows != expected_rows:
                    raise ValueError(f"{csv_path}: CSV rows disagree with SQLite")
                pk_cols = [c.name for c in table.primary_key.columns]
                pk_vals = [tuple(row[k] for k in pk_cols) for row in rows]
                if len(set(pk_vals)) != len(pk_vals):
                    raise ValueError(f"{name}: duplicate primary key detected")
    finally:
        engine.dispose()

    # Cross-table cardinality, FK integrity (independent of SQLite pragma DDL), and semantic invariants
    cust_ids = {c["id"] for c in loaded["customers"]}
    for c in loaded["customers"]:
        if c["segment"] not in SEGMENTS:
            raise ValueError(f"customers {c['id']}: invalid segment {c['segment']}")
    for p in loaded["customer_preferences"]:
        if p["customer_id"] not in cust_ids:
            raise ValueError(f"customer_preferences: orphan customer_id {p['customer_id']}")
    for ev in loaded["calendar_events"]:
        if ev["scope"] == "warehouse" and (ev["customer_id"] is not None):
            raise ValueError(f"calendar_events {ev['id']}: warehouse event must have null customer_id")
        if ev["scope"] == "customer" and (ev["customer_id"] not in cust_ids or ev["closed"] != 0):
            raise ValueError(f"calendar_events {ev['id']}: invalid customer event")
    req_ids = {r["id"] for r in loaded["requests"]}
    for r in loaded["requests"]:
        if r["customer_id"] is not None and r["customer_id"] not in cust_ids:
            raise ValueError(f"requests {r['id']}: orphan customer_id {r['customer_id']}")
        if not (0 <= r["eta"] <= 1439):
            raise ValueError(f"requests {r['id']}: eta out of range 0..1439")
    for ev in loaded["request_events"]:
        if ev["request_id"] not in req_ids:
            raise ValueError(f"request_events {ev['id']}: orphan request_id {ev['request_id']}")
        if ev["eta"] is not None and not (0 <= ev["eta"] <= 1439):
            raise ValueError(f"request_events {ev['id']}: eta out of range 0..1439")
    for arr in loaded["arrivals"]:
        if arr["request_id"] not in req_ids:
            raise ValueError(f"arrivals: orphan request_id {arr['request_id']}")
    det_ids = {r["request_id"] for r in loaded["request_details"]}
    truth_ids = {r["request_id"] for r in loaded["simulator_truth"]}
    if req_ids != det_ids or req_ids != truth_ids:
        raise ValueError("Request, request_details, and simulator_truth ID sets must match 1-to-1")

    req_by_id = {r["id"]: r for r in loaded["requests"]}
    for tr in loaded["simulator_truth"]:
        veh = req_by_id[tr["request_id"]]["vehicle"]
        if veh == "lorry" and tr["lag"] != 0:
            raise ValueError(f"{tr['request_id']}: lorry lag must be 0, got {tr['lag']}")
        if veh == "container" and not (60 <= tr["lag"] <= 240):
            raise ValueError(f"{tr['request_id']}: container lag out of 60..240: {tr['lag']}")

    # Customer preferences consecutive revisions & timestamps
    cust_created = {c["id"]: parse_ts(c["created_at"]) for c in loaded["customers"]}
    prefs_by_cust: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pref in loaded["customer_preferences"]:
        prefs_by_cust[pref["customer_id"]].append(pref)
    for cid, plist in prefs_by_cust.items():
        plist.sort(key=lambda p: p["revision"])
        if [p["revision"] for p in plist] != list(range(1, len(plist) + 1)):
            raise ValueError(f"{cid}: customer_preferences revisions not consecutive from 1")
        prev_eff = None
        for p in plist:
            eff = parse_ts(p["effective_at"])
            rec = parse_ts(p["recorded_at"])
            if eff > rec:
                raise ValueError(f"{cid} rev {p['revision']}: effective_at > recorded_at")
            if eff < cust_created[cid]:
                raise ValueError(f"{cid} rev {p['revision']}: effective_at precedes customer created_at")
            if prev_eff is not None and eff <= prev_eff:
                raise ValueError(f"{cid} rev {p['revision']}: revision effective_at not strictly increasing")
            prev_eff = eff

    # Workforce operating calendar & publication precedence
    closed_dates = {
        date.fromisoformat(ev["day"])
        for ev in loaded["calendar_events"]
        if ev["scope"] == "warehouse" and ev["closed"] == 1
    }
    wf_days = set()
    for wf in loaded["workforce"]:
        d = date.fromisoformat(wf["day"])
        if not is_open_day(d, closed_dates):
            raise ValueError(f"workforce contains closed/Sunday date {wf['day']}")
        wf_days.add(d)
        pub = parse_ts(wf["published_at"])
        disc = parse_ts(wf["disclosed_at"])
        prev_open = step_open_day(d, -1, closed_dates)
        prev_close = dt_myt(prev_open, close_minute(prev_open))
        if not (pub < prev_close and pub < disc):
            raise ValueError(f"workforce {wf['day']}: published_at {pub} must precede prev close {prev_close}")
        if disc != dt_myt(d, 480):
            raise ValueError(f"workforce {wf['day']}: disclosed_at {disc} must be 08:00 MYT")

    for arr in loaded["arrivals"]:
        arr_day = parse_ts(arr["occurred_at"]).date()
        if arr_day not in wf_days:
            raise ValueError(f"arrival {arr['request_id']} on {arr_day} missing from workforce open shifts")

    states = reconcile_request_states(loaded)
    checks = build_checks_report(loaded, states, closed_dates, meta_info or {}, jmode)
    return loaded, checks


def build_checks_report(
    tables: dict[str, list[dict[str, Any]]],
    states: dict[str, dict[str, Any]],
    closed_dates: set[date],
    meta_info: dict[str, Any],
    journal_mode: str,
) -> dict[str, Any]:
    scenario_id = meta_info.get("scenario_id", "unknown")
    total_reqs = len(tables["requests"])
    req_by_id = {r["id"]: r for r in tables["requests"]}
    det_by_id = {d["request_id"]: d for d in tables["request_details"]}
    arr_by_id = {a["request_id"]: a for a in tables["arrivals"]}
    wf_by_day = {w["day"]: w for w in tables["workforce"]}

    # Realised mixes with explicit numerators and denominators
    containers = [r for r in tables["requests"] if r["vehicle"] == "container"]
    lorries = [r for r in tables["requests"] if r["vehicle"] == "lorry"]
    c_loose = sum(1 for r in containers if r["cargo"] == "loose")
    l_pal = sum(1 for r in lorries if r["cargo"] == "palletised")

    state_counts = Counter(s["state"] for s in states.values())
    postponed_n = sum(1 for s in states.values() if s["postponed"])
    eta_rev_n = sum(1 for s in states.values() if s["eta_revised"])
    late_gate_n = sum(1 for s in states.values() if s["arrival_late_recorded"])
    late_event_n = sum(1 for s in states.values() if s["late_event"])
    customs_n = 0
    cross_month_reqs: list[dict[str, str]] = []
    for rid, st in states.items():
        if st["arrived"]:
            rday = date.fromisoformat(req_by_id[rid]["requested_day"])
            aday = date.fromisoformat(st["arrival_day"])
            if (aday - rday).days >= 2 and st["eta_revised"]:
                customs_n += 1
            if (rday.year, rday.month) != (aday.year, aday.month):
                cross_month_reqs.append(
                    {"request_id": rid, "requested_day": rday.isoformat(), "arrival_day": aday.isoformat()}
                )

    # Preference honoured check (declared arrival_preference vs active stated preference at submitted_at)
    prefs_by_cust: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in tables["customer_preferences"]:
        prefs_by_cust[p["customer_id"]].append(p)
    pref_eligible = 0
    pref_honoured = 0
    for r in tables["requests"]:
        cid = r["customer_id"]
        if not cid or cid not in prefs_by_cust:
            continue
        sub = parse_ts(r["submitted_at"])
        active = None
        for p in sorted(prefs_by_cust[cid], key=lambda x: x["revision"]):
            if parse_ts(p["effective_at"]) <= sub:
                active = p
        if active is not None:
            pref_eligible += 1
            if det_by_id[r["id"]]["arrival_preference"] == active["arrival_preference"]:
                pref_honoured += 1

    # Weekday & month totals (separating forecast features / requested_day from final arrival labels!)
    req_by_month = Counter(r["requested_day"][:7] for r in tables["requests"])
    arr_by_month = Counter(st["arrival_day"][:7] for st in states.values() if st["arrived"])
    req_by_weekday = Counter(date.fromisoformat(r["requested_day"]).isoweekday() for r in tables["requests"])
    arr_by_weekday = Counter(date.fromisoformat(st["arrival_day"]).isoweekday() for st in states.values() if st["arrived"])
    arr_by_day = Counter(st["arrival_day"] for st in states.values() if st["arrived"])
    req_by_day = Counter(r["requested_day"] for r in tables["requests"])

    start_s = meta_info.get("start")
    end_s = meta_info.get("end")
    in_horizon_wf = [
        w for w in tables["workforce"]
        if (not start_s or w["day"] >= start_s) and (not end_s or w["day"] <= end_s)
    ]
    zero_arrival_days = [w["day"] for w in in_horizon_wf if arr_by_day[w["day"]] == 0]
    busiest_days = sorted(arr_by_day.items(), key=lambda kv: (-kv[1], kv[0]))[:5]

    # Workforce summaries
    wf_all = tables["workforce"]
    wf_n = len(wf_all)
    disrupted_n = sum(w["disrupted"] for w in wf_all)
    two_person_days = [w["day"] for w in wf_all if w["cap"] == 2]
    low_sat_days = [w["day"] for w in wf_all if date.fromisoformat(w["day"]).weekday() == 5 and w["cap"] <= 6]
    zero_res_disrupt = [w["day"] for w in wf_all if w["disrupted"] == 1 and w["offered"] == 0]
    res_exceed_cap = [
        w["day"] for w in wf_all
        if w["offered"] > max(0, w["cap"] - 2) or (w["disrupted"] == 1 and w["offered"] > w["absences"])
    ]
    offered_dist = Counter(w["offered"] for w in wf_all)
    absences_dist = Counter(w["absences"] for w in wf_all)

    # Detect challenge cases naturally present in this scenario
    pref_changed_custs = [cid for cid, plist in prefs_by_cust.items() if len(plist) >= 2]
    same_min_gates: dict[str, list[str]] = defaultdict(list)
    for a in tables["arrivals"]:
        same_min_gates[a["occurred_at"][:16]].append(a["request_id"])
    same_minute_pairs = {ts: rids for ts, rids in same_min_gates.items() if len(rids) >= 2}

    sat_containers: list[dict[str, Any]] = []
    sat_late_lorries: list[dict[str, Any]] = []
    for rid, a in arr_by_id.items():
        gate_dt = parse_ts(a["occurred_at"])
        if gate_dt.weekday() == 5:
            r = req_by_id[rid]
            if r["vehicle"] == "container":
                due = container_due_at(gate_dt, closed_dates)
                mon_closed = (gate_dt.date() + timedelta(days=2)) in closed_dates
                sat_containers.append(
                    {
                        "request_id": rid,
                        "arrival_day": gate_dt.date().isoformat(),
                        "gate": a["occurred_at"],
                        "monday_closed": mon_closed,
                        "due_at": fmt_ts(due),
                    }
                )
            elif r["vehicle"] == "lorry" and (gate_dt.hour * 60 + gate_dt.minute) >= 945:
                sat_late_lorries.append(
                    {
                        "request_id": rid,
                        "arrival_day": gate_dt.date().isoformat(),
                        "gate": a["occurred_at"],
                        "minutes_to_close": max(0, 960 - (gate_dt.hour * 60 + gate_dt.minute)),
                    }
                )

    # Concurrent work candidates: two arrivals on same day with cap >= 6 where first is container/lorry arriving before second
    concurrent_candidates: list[dict[str, Any]] = []
    arrs_grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for a in tables["arrivals"]:
        arrs_grouped[parse_ts(a["occurred_at"]).date().isoformat()].append(a)
    for day_str, alist in sorted(arrs_grouped.items()):
        if len(alist) >= 2 and wf_by_day.get(day_str, {}).get("cap", 0) >= 6:
            ordered = sorted(alist, key=lambda x: x["occurred_at"])
            concurrent_candidates.append(
                {
                    "day": day_str,
                    "cap": wf_by_day[day_str]["cap"],
                    "request_ids": [x["request_id"] for x in ordered[:2]],
                }
            )

    repeated_cust_days = [
        {"customer_id": cid, "requested_day": day_s, "count": cnt}
        for (cid, day_s), cnt in sorted(
            Counter((r["customer_id"], r["requested_day"]) for r in tables["requests"] if r["customer_id"]).items()
        )
        if cnt >= 2
    ]
    anon_reqs = [r["id"] for r in tables["requests"] if r["customer_id"] is None]
    structural_events = [
        ev for ev in tables["calendar_events"] if ev["scope"] == "customer" and ev["kind"] == "promotion"
    ]

    pool_offer_days = {
        str(val): [w["day"] for w in wf_all if w["offered"] == val][:3]
        for val in (0, 2, 4)
    }

    challenges = {
        "quiet_normal_peak_weeks": {
            "covered": bool(zero_arrival_days and busiest_days and busiest_days[0][1] >= 4),
            "scenario_id": scenario_id,
            "zero_arrival_days": zero_arrival_days[:5],
            "busiest_days": [{"day": d, "arrivals": n} for d, n in busiest_days[:3]],
        },
        "customer_preference_change": {
            "covered": bool(pref_changed_custs),
            "scenario_id": scenario_id,
            "customers": pref_changed_custs,
            "dates": [
                p["effective_at"][:10]
                for cid in pref_changed_custs
                for p in prefs_by_cust[cid]
                if p["revision"] == 2
            ],
        },
        "declined_demand_and_later_cancellation": {
            "covered": bool((state_counts["rejected"] + state_counts["waitlisted"]) > 0 and state_counts["cancelled"] > 0),
            "scenario_id": scenario_id,
            "rejected": state_counts["rejected"],
            "waitlisted_unresolved": state_counts["waitlisted"],
            "cancelled": state_counts["cancelled"],
            "dates": sorted(
                {
                    req_by_id[rid]["requested_day"]
                    for rid, st in states.items()
                    if st["state"] in ("rejected", "cancelled")
                }
            )[:6],
        },
        "month_boundary": {
            "covered": bool(cross_month_reqs),
            "scenario_id": scenario_id,
            "crossings": cross_month_reqs[:5],
            "dates": sorted({c["arrival_day"] for c in cross_month_reqs})[:5],
        },
        "saturday_backlog": {
            "covered": bool(sat_containers and sat_late_lorries),
            "scenario_id": scenario_id,
            "saturday_containers": sat_containers[:5],
            "saturday_late_lorries": sat_late_lorries[:5],
            "dates": sorted({x["arrival_day"] for x in sat_containers + sat_late_lorries}),
        },
        "concurrent_work": {
            "covered": bool(concurrent_candidates),
            "scenario_id": scenario_id,
            "candidates": concurrent_candidates[:3],
            "dates": [c["day"] for c in concurrent_candidates[:3]],
        },
        "pool_and_tier": {
            "covered": all(bool(pool_offer_days[k]) for k in ("0", "2", "4")),
            "scenario_id": scenario_id,
            "offer_days": pool_offer_days,
            "dates": [pool_offer_days[k][0] for k in ("0", "2", "4") if pool_offer_days[k]],
        },
        "workforce_disruption": {
            "covered": bool(zero_res_disrupt and res_exceed_cap),
            "scenario_id": scenario_id,
            "zero_reserve_disruption_days": zero_res_disrupt[:5],
            "reserves_exceed_capacity_days": res_exceed_cap[:5],
            "dates": sorted(set(zero_res_disrupt[:2] + res_exceed_cap[:2])),
        },
        "data_quality": {
            "covered": bool(anon_reqs and repeated_cust_days and (late_gate_n > 0 or late_event_n > 0) and same_minute_pairs),
            "scenario_id": scenario_id,
            "anonymous_requests": anon_reqs[:5],
            "repeated_customer_same_day": repeated_cust_days[:5],
            "same_minute_gates": same_minute_pairs,
            "late_recorded_arrivals": late_gate_n,
            "late_recorded_events": late_event_n,
            "dates": sorted({ts[:10] for ts in same_minute_pairs})[:3],
        },
        "structural_shift": {
            "covered": bool(structural_events),
            "scenario_id": scenario_id,
            "events": [
                {"id": e["id"], "day": e["day"], "customer_id": e["customer_id"], "known_at": e["known_at"]}
                for e in structural_events
            ],
            "dates": [e["day"] for e in structural_events],
        },
    }

    report: dict[str, Any] = {
        "contract": CONTRACT,
        "scenario_id": scenario_id,
        "split": meta_info.get("split"),
        "seed": meta_info.get("seed"),
        "time_zone": TIME_ZONE_NAME,
        "date_range": {
            "start": meta_info.get("start"),
            "end": meta_info.get("end"),
            "tail_end": meta_info.get("tail_end"),
        },
        "sqlite_checks": {
            "integrity_check": "ok",
            "foreign_key_check_rows": 0,
            "journal_mode": journal_mode,
            "csv_sqlite_exact_match": True,
        },
        "table_counts": {k: len(tables[k]) for k in TABLE_ORDER},
        "canonical_row_digest": digest_obj(tables),
        "customers": {
            "total": len(tables["customers"]),
            "by_segment": dict(sorted(Counter(c["segment"] for c in tables["customers"]).items())),
            "preference_revisions_total": len(tables["customer_preferences"]),
            "customers_with_preference_change": len(pref_changed_custs),
            "anonymous_requests": len(anon_reqs),
        },
        "demand_and_outcomes": {
            "demand_denominator_submitted_requests": total_reqs,
            "reconciled_states": dict(sorted(state_counts.items())),
            "reconciled_total_matches_requests": sum(state_counts.values()) == total_reqs,
            "vehicle_mix": {
                "containers": len(containers),
                "lorries": len(lorries),
                "container_loose": {"count": c_loose, "denominator": len(containers), "share": round(c_loose / len(containers), 4) if containers else None},
                "lorry_palletised": {"count": l_pal, "denominator": len(lorries), "share": round(l_pal / len(lorries), 4) if lorries else None},
            },
            "rates_over_submitted": {
                "arrived": {"count": state_counts["arrived"], "denominator": total_reqs, "share": round(state_counts["arrived"] / total_reqs, 4) if total_reqs else 0.0},
                "cancelled": {"count": state_counts["cancelled"], "denominator": total_reqs, "share": round(state_counts["cancelled"] / total_reqs, 4) if total_reqs else 0.0},
                "postponed": {"count": postponed_n, "denominator": total_reqs, "share": round(postponed_n / total_reqs, 4) if total_reqs else 0.0},
                "capacity_refusals_rejected": {"count": state_counts["rejected"], "denominator": total_reqs, "share": round(state_counts["rejected"] / total_reqs, 4) if total_reqs else 0.0},
                "waitlisted_unresolved": {"count": state_counts["waitlisted"], "denominator": total_reqs, "share": round(state_counts["waitlisted"] / total_reqs, 4) if total_reqs else 0.0},
                "pending_unresolved": {"count": state_counts["pending"], "denominator": total_reqs, "share": round(state_counts["pending"] / total_reqs, 4) if total_reqs else 0.0},
                "no_show": {"count": state_counts["no_show"], "denominator": total_reqs, "share": round(state_counts["no_show"] / total_reqs, 4) if total_reqs else 0.0},
                "eta_revisions": {"count": eta_rev_n, "denominator": total_reqs, "share": round(eta_rev_n / total_reqs, 4) if total_reqs else 0.0},
                "customs_delays": {"count": customs_n, "denominator": total_reqs, "share": round(customs_n / total_reqs, 4) if total_reqs else 0.0},
            },
            "preferences_honoured": {
                "count": pref_honoured,
                "denominator": pref_eligible,
                "share": round(pref_honoured / pref_eligible, 4) if pref_eligible else None,
            },
            "late_disclosures": {
                "arrivals_recorded_after_gate": late_gate_n,
                "events_recorded_after_effective": late_event_n,
            },
        },
        "calendar_totals": {
            "closed_dates": sorted(d.isoformat() for d in closed_dates),
            "forecast_feature_requests_by_month": dict(sorted(req_by_month.items())),
            "final_label_arrivals_by_month": dict(sorted(arr_by_month.items())),
            "requests_by_iso_weekday": {str(k): req_by_weekday[k] for k in range(1, 7)},
            "arrivals_by_iso_weekday": {str(k): arr_by_weekday[k] for k in range(1, 7)},
            "in_horizon_zero_arrival_open_days": zero_arrival_days,
            "daily_request_totals_summary": {"min": min((req_by_day[w["day"]] for w in in_horizon_wf), default=0), "max": max((req_by_day[w["day"]] for w in in_horizon_wf), default=0)},
            "daily_arrival_totals_summary": {"min": min((arr_by_day[w["day"]] for w in in_horizon_wf), default=0), "max": max((arr_by_day[w["day"]] for w in in_horizon_wf), default=0)},
        },
        "workforce_summary": {
            "open_shifts": wf_n,
            "min_cap": min((w["cap"] for w in wf_all), default=None),
            "max_cap": max((w["cap"] for w in wf_all), default=None),
            "two_person_days": two_person_days,
            "low_saturday_cap_days": low_sat_days,
            "disruptions": {"count": disrupted_n, "denominator": wf_n, "share": round(disrupted_n / wf_n, 4) if wf_n else 0.0},
            "absences_distribution": {str(k): absences_dist[k] for k in range(4)},
            "reserves_offered_distribution": {str(k): offered_dist[k] for k in range(5)},
        },
        "challenge_coverage": challenges,
    }

    if meta_info.get("is_worked_example"):
        # Verify exact Section 4 Monday arithmetic checks
        r1 = req_by_id["R01"]
        r2 = req_by_id["R02"]
        public_minutes = distribution_for(r1["size"], r1["cargo"])[1] + distribution_for(r2["size"], r2["cargo"])[1]
        r1_due = container_due_at(parse_ts(arr_by_id["R01"]["occurred_at"]), closed_dates)
        # Disclosed ETA & gate checks at 09:52, 09:55, 10:22, 10:23
        r2_evs = [e for e in tables["request_events"] if e["request_id"] == "R02"]
        def eta_at(ts_s: str) -> int:
            cutoff = parse_ts(ts_s)
            known = [e for e in r2_evs if parse_ts(e["recorded_at"]) <= cutoff and e["eta"] is not None]
            return known[-1]["eta"]
        r2_arr = arr_by_id["R02"]
        we_checks = {
            "total_rows_across_9_tables": sum(len(tables[k]) for k in TABLE_ORDER),
            "cartons": r1["quantity"],
            "pallets": r2["quantity"],
            "public_reference_minutes": public_minutes,
            "r01_due_at": fmt_ts(r1_due),
            "weighted_hours_commit6_absent2_reserves2": 10 * (4 + 1.25 * 2),
            "weighted_hours_commit6_absent2_reserves3": 10 * (4 + 2.0 * 3),
            "r02_disclosed_eta_at_0952": eta_at("2026-02-02T09:52:00+08:00"),
            "r02_disclosed_eta_at_0955": eta_at("2026-02-02T09:55:00+08:00"),
            "r02_gate_visible_at_1022": parse_ts(r2_arr["recorded_at"]) <= parse_ts("2026-02-02T10:22:00+08:00"),
            "r02_gate_visible_at_1023": parse_ts(r2_arr["recorded_at"]) <= parse_ts("2026-02-02T10:23:00+08:00"),
        }
        expected_we = {
            "total_rows_across_9_tables": 18,
            "cartons": 1050,
            "pallets": 8,
            "public_reference_minutes": 450,
            "r01_due_at": "2026-02-04T18:00:00+08:00",
            "weighted_hours_commit6_absent2_reserves2": 65.0,
            "weighted_hours_commit6_absent2_reserves3": 100.0,
            "r02_disclosed_eta_at_0952": 600,
            "r02_disclosed_eta_at_0955": 620,
            "r02_gate_visible_at_1022": False,
            "r02_gate_visible_at_1023": True,
        }
        if we_checks != expected_we:
            raise ValueError(f"Worked example checks failed: {we_checks} != {expected_we}")
        report["worked_example_checks"] = we_checks
    return report


# ---------------------------------------------------------------------------
# 5. Separate invalid fixtures required by Section 5 (line 220)
# ---------------------------------------------------------------------------

def _write_raw_csv_and_unconstrained_db(
    folder: Path,
    tables: dict[str, list[dict[str, Any]]],
    expected_error: dict[str, Any],
) -> None:
    """Write deliberate invalid fixture (both CSVs and an unconstrained SQLite snapshot)."""
    csv_dir = folder / "csv"
    csv_dir.mkdir(parents=True, exist_ok=False)
    db_path = folder / "warehouse.db"

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA foreign_keys=OFF")
        for name in TABLE_ORDER:
            table = TABLES[name]
            fields = list(table.c.keys())
            col_defs = []
            for col in table.c:
                sql_type = "INTEGER" if isinstance(col.type, sa.Integer) else "REAL" if isinstance(col.type, sa.Float) else "TEXT"
                col_defs.append(f"{col.name} {sql_type}")
            conn.execute(f"CREATE TABLE {name} ({', '.join(col_defs)})")
            rows = tables[name]
            if rows:
                placeholders = ", ".join(["?"] * len(fields))
                conn.executemany(
                    f"INSERT INTO {name} ({', '.join(fields)}) VALUES ({placeholders})",
                    [[row[k] for k in fields] for row in rows],
                )
            with (csv_dir / f"{name}.csv").open("x", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
                writer.writeheader()
                for row in rows:
                    writer.writerow({k: "" if row[k] is None else row[k] for k in fields})
        conn.commit()
    finally:
        conn.close()
    write_json(folder / "expected_error.json", expected_error)


def build_invalid_fixtures(root: Path) -> list[dict[str, Any]]:
    """Build the 3 negative-test fixtures required by Section 5 line 220."""
    base_tables, _ = generate_worked_example()
    specs = []

    # 1. Duplicate gates
    dup = {k: [dict(r) for r in v] for k, v in base_tables.items()}
    dup["arrivals"].append(
        {
            "request_id": "R01",
            "occurred_at": "2026-02-02T09:12:00+08:00",
            "recorded_at": "2026-02-02T09:12:00+08:00",
        }
    )
    _write_raw_csv_and_unconstrained_db(
        root / "invalid_fixtures" / "duplicate_gates",
        dup,
        {
            "fixture": "duplicate_gates",
            "expected_outcome": "reject",
            "violations": ["Duplicate primary key request_id='R01' in arrivals"],
        },
    )
    specs.append({"fixture_id": "duplicate_gates", "path": "invalid_fixtures/duplicate_gates", "violation": "duplicate_gate_pk"})

    # 2. Orphan IDs
    orp = {k: [dict(r) for r in v] for k, v in base_tables.items()}
    orp["requests"][0]["customer_id"] = "C999"
    orp["arrivals"].append(
        {
            "request_id": "R999",
            "occurred_at": "2026-02-02T11:00:00+08:00",
            "recorded_at": "2026-02-02T11:00:00+08:00",
        }
    )
    _write_raw_csv_and_unconstrained_db(
        root / "invalid_fixtures" / "orphan_ids",
        orp,
        {
            "fixture": "orphan_ids",
            "expected_outcome": "reject",
            "violations": [
                "requests.customer_id='C999' has no parent row in customers",
                "arrivals.request_id='R999' has no parent row in requests",
            ],
        },
    )
    specs.append({"fixture_id": "orphan_ids", "path": "invalid_fixtures/orphan_ids", "violation": "orphan_foreign_keys"})

    # 3. Impossible time order (effective > recorded, occurred > recorded, arrival after terminal cancellation)
    bad = {k: [dict(r) for r in v] for k, v in base_tables.items()}
    bad["request_events"].append(
        {
            "id": "E006",
            "request_id": "R01",
            "kind": "cancelled",
            "service_day": None,
            "eta": None,
            "effective_at": "2026-02-01T15:00:00+08:00",
            "recorded_at": "2026-02-01T14:50:00+08:00",  # effective > recorded AND terminal cancel with arrival!
        }
    )
    bad["arrivals"][1]["recorded_at"] = "2026-02-02T10:15:00+08:00"  # occurred (10:20) > recorded (10:15)
    _write_raw_csv_and_unconstrained_db(
        root / "invalid_fixtures" / "impossible_time_order",
        bad,
        {
            "fixture": "impossible_time_order",
            "expected_outcome": "reject",
            "violations": [
                "request_events E006 has effective_at > recorded_at",
                "R01 has a physical arrival after terminal cancelled event E006",
                "arrivals R02 has occurred_at > recorded_at",
            ],
        },
    )
    specs.append({"fixture_id": "impossible_time_order", "path": "invalid_fixtures/impossible_time_order", "violation": "impossible_time_order"})
    return specs


# ---------------------------------------------------------------------------
# 6. Full bundle assembly & verification CLI
# ---------------------------------------------------------------------------

def _package_versions() -> dict[str, str]:
    out = {}
    for pkg in ("numpy", "sqlalchemy", "pydantic", "tzdata"):
        try:
            out[pkg] = pkg_version(pkg)
        except PackageNotFoundError:
            out[pkg] = "unavailable"
    return out


def _render_bundle_readme(cfg: ScenarioConfig, world_entries: list[dict[str, Any]], bundle_checks: dict[str, Any]) -> str:
    lines = [
        f"# PrideLogix V4.1 Synthetic Scenario Bundle (`{cfg.dataset_id}`)",
        "",
        f"- **Contract**: `{CONTRACT}`",
        f"- **Time zone**: `{TIME_ZONE_NAME}` (`+08:00`)",
        f"- **Scope**: Fictional inbound containers and lorries only (zero real company identifiers or exports).",
        f"- **Development range**: `{cfg.start.isoformat()}` through `{cfg.end.isoformat()}` (completion tail through `{cfg.tail_end.isoformat()}`; no new test demand after `{cfg.end.isoformat()}`).",
        f"- **Generator version**: `{GENERATOR_VERSION}` on Python `{platform.python_version()}`",
        "",
        "## Included Worlds and Fixtures",
        "",
        "| Split | Scenario ID | Seed | Start | End | Tail End | Requests | Arrivals | Workforce Days |",
        "|---|---|---:|---|---|---|---:|---:|---:|",
    ]
    for w in world_entries:
        tc = w["table_counts"]
        lines.append(
            f"| `{w['split']}` | `{w['scenario_id']}` | {w['seed']} | `{w['start']}` | `{w['end']}` | `{w['tail_end']}` "
            f"| {tc['requests']} | {tc['arrivals']} | {tc['workforce']} |"
        )
    lines += [
        "",
        "### Separate Negative-Test (`invalid_fixtures/`) Directory",
        "- `invalid_fixtures/duplicate_gates/` — duplicate `request_id` gate rows in `arrivals`",
        "- `invalid_fixtures/orphan_ids/` — nonexistent `customer_id` in `requests` and nonexistent `request_id` in `arrivals`",
        "- `invalid_fixtures/impossible_time_order/` — `effective_at > recorded_at`, `occurred_at > recorded_at`, and gate after terminal cancellation",
        "",
        "## How to Regenerate",
        "",
        "From the repository root (or standalone from inside `generator/` using Python 3.12 with `generator/requirements-lock.txt`):",
        "",
        "```powershell",
        f".\\.venv\\Scripts\\python.exe -B generator\\generate_scenarios.py build --config generator\\config.json --output <fresh-output-dir>",
        f".\\.venv\\Scripts\\python.exe -B generator\\generate_scenarios.py verify --root <bundle-dir>",
        "```",
        "",
        "## Assumptions and Limitations",
        "",
        "- **Synthetic calendar**: All holiday, promotion, closure, and disruption labels in `calendar_events` are explicitly synthetic and do not represent PrideLogix company records.",
        "- **Independent random streams**: Separate keyed `numpy.random.default_rng([seed, stream_id, ...])` streams drive `customers`, `preferences`, `calendar_shocks`, `bookings`, `arrival_times`, `workload`, `staffing_supply`, and `collection`. Manager staffing actions never redraw environment outcomes.",
        "- **Workload model**: `simulator_truth` draws four-worker full-cycle minutes from `pridelogix.inbound.distribution_for` and splits via `partition_full_cycle` without adding secondary cargo multipliers. Container collection lag is `60..240` min; lorry lag is `0`.",
        "- **Challenge separation**: `development/dev_40001` is pure stochastic sampling from seed `40001`. `challenge/challenge_202612` is a separate labelled challenge fixture outside main estimates guaranteeing sharp deterministic coverage of all 10 Section 5 release checks (e.g., exact 15:55 Saturday lorry, closed-Monday Saturday backlog, same-minute gates, exact pool-of-3 offers `{0, 2, 4}`).",
        "- **Evaluator isolation**: `simulator_truth` is private evaluator evidence and must never be exposed to manager APIs or forecast features.",
        "- **Reproducibility verified**: Double-run canonical row digest match = "
        f"`{bundle_checks.get('double_run_reproducible')}`.",
        "",
    ]
    return "\n".join(lines)


def build_bundle(cfg: ScenarioConfig, output_root: Path) -> dict[str, Any]:
    root = output_root.resolve()
    if root.exists():
        raise FileExistsError(f"Output directory already exists (use a new dataset_id): {root}")
    if "v4-a" in root.parts or root.suffix in {".db", ".sqlite"}:
        raise ValueError(f"Refusing unsafe output path: {root}")

    root.mkdir(parents=True, exist_ok=False)

    # Copy generator code, config, and locked dependencies into `<bundle>/generator/`
    gen_dir = root / "generator"
    gen_dir.mkdir()
    src_file = Path(__file__).resolve()
    shutil.copy2(src_file, gen_dir / "generate_scenarios.py")
    write_json(gen_dir / "config.json", cfg.model_dump(mode="json"))
    pkgs = _package_versions()
    lock_lines = [f"# Python {platform.python_version()}"] + [
        f"{k}=={v}" for k, v in sorted(pkgs.items()) if v != "unavailable"
    ]
    (gen_dir / "requirements-lock.txt").write_text("\n".join(lock_lines) + "\n", encoding="utf-8")

    # Verify double-run reproducibility of stochastic seed before writing
    run_a, meta_a = generate_stochastic_world(cfg)
    run_b, _ = generate_stochastic_world(cfg)
    digest_a = digest_obj(run_a)
    digest_b = digest_obj(run_b)
    if digest_a != digest_b:
        raise RuntimeError(f"Reproducibility check failed: {digest_a} != {digest_b}")

    worlds_to_build: list[tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]] = []
    if cfg.include_worked_example:
        worlds_to_build.append(generate_worked_example())
    worlds_to_build.append((run_a, meta_a))
    if cfg.include_challenge_fixture:
        worlds_to_build.append(generate_challenge_fixture(cfg))

    world_entries: list[dict[str, Any]] = []
    combined_challenge_coverage: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for tables, meta_info in worlds_to_build:
        rel_dir = f"{meta_info['split']}/{meta_info['scenario_id']}"
        folder = root / meta_info["split"] / meta_info["scenario_id"]
        write_world_sqlite_and_csv(folder, tables)
        _, checks = verify_world(folder, meta_info)
        checks["reproducibility"] = {
            "double_run_seed_verified": True,
            "canonical_row_digest": checks["canonical_row_digest"],
        }
        write_json(folder / "checks.json", checks)

        for cname, cdata in checks["challenge_coverage"].items():
            if cdata["covered"]:
                combined_challenge_coverage[cname].append(
                    {"scenario_id": meta_info["scenario_id"], "split": meta_info["split"], "dates": cdata.get("dates", [])}
                )

        world_entries.append(
            {
                "split": meta_info["split"],
                "scenario_id": meta_info["scenario_id"],
                "path": rel_dir,
                "seed": meta_info["seed"],
                "generator_version": GENERATOR_VERSION,
                "parameters": meta_info["parameters"],
                "time_zone": TIME_ZONE_NAME,
                "start": meta_info["start"],
                "end": meta_info["end"],
                "tail_end": meta_info["tail_end"],
                "table_counts": checks["table_counts"],
                "canonical_row_digest": checks["canonical_row_digest"],
            }
        )

    invalid_entries = build_invalid_fixtures(root) if cfg.include_invalid_fixtures else []

    bundle_checks = {
        "double_run_reproducible": True,
        "all_10_section5_challenges_covered": len(combined_challenge_coverage) == 10,
        "challenge_coverage_map": dict(sorted(combined_challenge_coverage.items())),
    }
    (root / "README.md").write_text(
        _render_bundle_readme(cfg, world_entries, bundle_checks),
        encoding="utf-8",
    )

    # Compute SHA-256 of every shipped file relative to the bundle, excluding manifest.json itself
    files_sha: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.name != "manifest.json":
            rel = p.relative_to(root).as_posix()
            files_sha[rel] = sha256_file(p)

    manifest = {
        "contract": CONTRACT,
        "dataset_id": cfg.dataset_id,
        "generator_version": GENERATOR_VERSION,
        "time_zone": TIME_ZONE_NAME,
        "python_version": platform.python_version(),
        "packages": pkgs,
        "streams": STREAMS,
        "bundle_checks": bundle_checks,
        "worlds": world_entries,
        "invalid_fixtures": invalid_entries,
        "files": files_sha,
    }
    write_json(root / "manifest.json", manifest)
    return manifest


def verify_bundle(root: Path) -> dict[str, Any]:
    """Full end-to-end verification of a shipped `pridelogix.scenarios.1` bundle."""
    root = root.resolve(strict=True)
    manifest_path = root / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("contract") != CONTRACT:
        raise ValueError(f"Unsupported contract: {manifest.get('contract')}")

    # 1. Exact file inventory & SHA-256 verification
    actual_files = {
        p.relative_to(root).as_posix(): sha256_file(p)
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.name != "manifest.json"
    }
    if actual_files != manifest["files"]:
        missing = sorted(set(manifest["files"]) - set(actual_files))
        extra = sorted(set(actual_files) - set(manifest["files"]))
        changed = sorted(k for k in set(actual_files) & set(manifest["files"]) if actual_files[k] != manifest["files"][k])
        raise ValueError(f"Manifest file hash mismatch: missing={missing}, extra={extra}, changed={changed}")

    # 2. Verify every valid world (SQLite integrity, FKs, CSV parity, temporal order, canonical digest)
    all_challenges_hit: set[str] = set()
    for w in manifest["worlds"]:
        w_dir = root / w["path"]
        tables, checks = verify_world(
            w_dir,
            {
                "split": w["split"],
                "scenario_id": w["scenario_id"],
                "seed": w["seed"],
                "start": w["start"],
                "end": w["end"],
                "tail_end": w["tail_end"],
                "is_worked_example": w["split"] == "worked_example",
                "parameters": w["parameters"],
            },
        )
        if checks["canonical_row_digest"] != w["canonical_row_digest"]:
            raise ValueError(f"{w['path']}: canonical_row_digest mismatch")
        if checks["table_counts"] != w["table_counts"]:
            raise ValueError(f"{w['path']}: table_counts mismatch")
        for cname, cdata in checks["challenge_coverage"].items():
            if cdata["covered"]:
                all_challenges_hit.add(cname)

    # 3. Verify every invalid fixture actually fails validation!
    for inv in manifest.get("invalid_fixtures", []):
        inv_dir = root / inv["path"]
        failed_as_expected = False
        try:
            verify_world(inv_dir, {"scenario_id": inv["fixture_id"]})
        except (ValueError, sqlite3.Error, sa.exc.SQLAlchemyError):
            failed_as_expected = True
        if not failed_as_expected:
            # Also explicitly verify raw CSV semantic failure for fixtures whose unconstrained SQLite differs
            raise AssertionError(f"Invalid fixture {inv['path']} unexpectedly passed verification!")

    return {
        "contract": manifest["contract"],
        "dataset_id": manifest["dataset_id"],
        "worlds_verified": len(manifest["worlds"]),
        "invalid_fixtures_rejected": len(manifest.get("invalid_fixtures", [])),
        "files_hashed": len(actual_files),
        "section5_challenges_covered": sorted(all_challenges_hit),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PrideLogix V4.1 scenario dataset generator and verifier")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_build = sub.add_parser("build", help="Generate a new frozen scenario bundle")
    p_build.add_argument("--config", type=Path, help="Optional JSON config file")
    p_build.add_argument("--dataset-id", type=str, help="Dataset ID (defaults to config value)")
    p_build.add_argument("--start", type=date.fromisoformat, help="Start date YYYY-MM-DD")
    p_build.add_argument("--end", type=date.fromisoformat, help="End date YYYY-MM-DD")
    p_build.add_argument("--tail-end", type=date.fromisoformat, help="Completion tail end date YYYY-MM-DD")
    p_build.add_argument("--seed", type=int, help="World seed (default 40001)")
    p_build.add_argument("--output", type=Path, required=True, help="Fresh target directory")

    p_verify = sub.add_parser("verify", help="Verify an existing scenario bundle")
    p_verify.add_argument("--root", type=Path, required=True, help="Bundle directory")

    args = parser.parse_args(argv)
    if args.cmd == "build":
        raw: dict[str, Any] = {}
        if args.config is not None:
            raw = json.loads(args.config.read_text(encoding="utf-8"))
        for field in ("dataset_id", "start", "end", "tail_end", "seed"):
            val = getattr(args, field)
            if val is not None:
                raw[field] = val
        cfg = ScenarioConfig.model_validate(raw)
        manifest = build_bundle(cfg, args.output)
        summary = verify_bundle(args.output)
        print(json.dumps({"built": manifest["dataset_id"], "verified": summary}, indent=2))
        return 0

    summary = verify_bundle(args.root)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
