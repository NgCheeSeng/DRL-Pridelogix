"""PrideLogix history exchange contract, SQLite schema, timestamp helpers, and path safeguards."""
from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HISTORY_CONTRACT = "pridelogix.history.1"
HISTORY_SCHEMA_VERSION = 1
LOCAL_TZ = ZoneInfo("Asia/Kuala_Lumpur")
REPO_ROOT = Path(__file__).resolve().parents[3]

TEMPLATE_TABLES = (
    "metadata",
    "customers",
    "customer_aliases",
    "customer_preferences",
    "calendar_events",
    "weekly_roster_defaults",
    "roster_overrides",
    "worker_profiles",
    "workforce_attendance",
    "reserve_pools",
    "staffing_decisions",
    "requests",
    "request_events",
    "arrivals",
    "cargo_quantities",
    "crew_intervals",
    "yard_outcomes",
)

TEMPLATE_DDL = (
    """CREATE TABLE metadata (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
    """CREATE TABLE customers (
        id TEXT PRIMARY KEY,
        display_name TEXT NOT NULL,
        created_at TEXT NOT NULL,
        segment TEXT NOT NULL DEFAULT 'general',
        group_name TEXT
    )""",
    """CREATE TABLE customer_aliases (
        id TEXT PRIMARY KEY,
        customer_id TEXT NOT NULL REFERENCES customers(id),
        alias_name TEXT NOT NULL,
        approved INTEGER NOT NULL DEFAULT 1 CHECK(approved IN (0, 1)),
        effective_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL
    )""",
    """CREATE TABLE customer_preferences (
        customer_id TEXT NOT NULL REFERENCES customers(id),
        revision INTEGER NOT NULL CHECK(revision >= 1),
        effective_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        preferred_weekday INTEGER CHECK(preferred_weekday IS NULL OR preferred_weekday BETWEEN 1 AND 6),
        arrival_preference TEXT NOT NULL DEFAULT 'not_sure' CHECK(arrival_preference IN ('morning','afternoon','not_sure')),
        typical_vehicle TEXT CHECK(typical_vehicle IS NULL OR typical_vehicle IN ('container','lorry')),
        typical_cargo TEXT CHECK(typical_cargo IS NULL OR typical_cargo IN ('palletised','loose')),
        lead_days INTEGER CHECK(lead_days IS NULL OR lead_days >= 0),
        source TEXT NOT NULL DEFAULT 'declared',
        PRIMARY KEY(customer_id, revision)
    )""",
    """CREATE TABLE calendar_events (
        id TEXT PRIMARY KEY,
        day TEXT NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('holiday','promotion','closure','disruption','bay_outage','delay')),
        label TEXT NOT NULL,
        scope TEXT NOT NULL CHECK(scope IN ('warehouse','customer')),
        customer_id TEXT REFERENCES customers(id),
        demand_factor REAL NOT NULL DEFAULT 1.0 CHECK(demand_factor >= 0),
        closed INTEGER NOT NULL DEFAULT 0 CHECK(closed IN (0, 1)),
        effective_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        origin TEXT NOT NULL DEFAULT 'history',
        CHECK((scope = 'warehouse' AND customer_id IS NULL) OR (scope = 'customer' AND customer_id IS NOT NULL)),
        CHECK(NOT (scope = 'customer' AND closed = 1))
    )""",
    """CREATE TABLE weekly_roster_defaults (
        weekday INTEGER PRIMARY KEY CHECK(weekday BETWEEN 0 AND 6),
        headcount INTEGER NOT NULL CHECK(headcount BETWEEN 0 AND 32),
        shift_start TEXT NOT NULL,
        shift_end TEXT NOT NULL,
        closed INTEGER NOT NULL DEFAULT 0 CHECK(closed IN (0, 1)),
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE roster_overrides (
        day TEXT PRIMARY KEY,
        headcount INTEGER NOT NULL CHECK(headcount BETWEEN 0 AND 32),
        reason TEXT NOT NULL DEFAULT '',
        effective_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        origin TEXT NOT NULL DEFAULT 'history'
    )""",
    """CREATE TABLE worker_profiles (
        id TEXT PRIMARY KEY,
        display_name TEXT NOT NULL,
        qualifications TEXT NOT NULL DEFAULT '["container","lorry","checking","putaway"]' CHECK(json_valid(qualifications)),
        active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE workforce_attendance (
        id TEXT PRIMARY KEY,
        day TEXT NOT NULL,
        worker_id TEXT REFERENCES worker_profiles(id),
        role TEXT NOT NULL CHECK(role IN ('regular','reserve')),
        status TEXT NOT NULL CHECK(status IN ('planned','present','absent','offered','called')),
        start_at TEXT,
        end_at TEXT,
        effective_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        origin TEXT NOT NULL DEFAULT 'history'
    )""",
    """CREATE TABLE reserve_pools (
        week_start TEXT PRIMARY KEY,
        workers INTEGER NOT NULL CHECK(workers BETWEEN 0 AND 32),
        effective_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        origin TEXT NOT NULL DEFAULT 'history'
    )""",
    """CREATE TABLE staffing_decisions (
        id TEXT PRIMARY KEY,
        service_day TEXT NOT NULL,
        phase TEXT NOT NULL CHECK(phase IN ('COMMIT','REVISE')),
        cap INTEGER NOT NULL CHECK(cap >= 0),
        recommended INTEGER CHECK(recommended IS NULL OR recommended >= 0),
        applied INTEGER NOT NULL CHECK(applied >= 0),
        committed INTEGER CHECK(committed IS NULL OR committed >= 0),
        attending INTEGER CHECK(attending IS NULL OR attending >= 0),
        absent INTEGER CHECK(absent IS NULL OR absent >= 0),
        offered INTEGER CHECK(offered IS NULL OR offered >= 0),
        called INTEGER CHECK(called IS NULL OR called >= 0),
        final INTEGER CHECK(final IS NULL OR final >= 0),
        policy TEXT NOT NULL,
        reason TEXT NOT NULL DEFAULT '',
        effective_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        origin TEXT NOT NULL DEFAULT 'history'
    )""",
    """CREATE TABLE requests (
        id TEXT PRIMARY KEY,
        booking_id TEXT UNIQUE,
        customer_id TEXT REFERENCES customers(id),
        client_name TEXT NOT NULL DEFAULT '',
        reference TEXT NOT NULL,
        oms_declared INTEGER NOT NULL DEFAULT 1 CHECK(oms_declared IN (0, 1)),
        direction TEXT NOT NULL DEFAULT 'inbound' CHECK(direction IN ('inbound','outbound')),
        submitted_at TEXT NOT NULL,
        requested_day TEXT NOT NULL,
        eta_minute INTEGER NOT NULL CHECK(eta_minute BETWEEN 0 AND 1439),
        arrival_preference TEXT NOT NULL DEFAULT 'not_sure' CHECK(arrival_preference IN ('morning','afternoon','not_sure')),
        vehicle_type TEXT NOT NULL CHECK(vehicle_type IN ('container','lorry')),
        vehicle_format TEXT NOT NULL CHECK(vehicle_format IN ('20ft','40ft','40ft_high_cube','truck_lorry')),
        cargo_type TEXT NOT NULL CHECK(cargo_type IN ('palletised','loose')),
        sku_count INTEGER CHECK(sku_count IS NULL OR sku_count >= 1),
        mixed_load TEXT NOT NULL DEFAULT 'unknown' CHECK(mixed_load IN ('yes','no','unknown')),
        special_handling INTEGER NOT NULL DEFAULT 0 CHECK(special_handling IN (0, 1)),
        urgent INTEGER NOT NULL DEFAULT 0 CHECK(urgent IN (0, 1)),
        estimated_quantity INTEGER CHECK(estimated_quantity IS NULL OR estimated_quantity >= 0),
        estimated_unit TEXT CHECK(estimated_unit IS NULL OR estimated_unit IN ('cartons','pallets')),
        recorded_at TEXT NOT NULL,
        origin TEXT NOT NULL DEFAULT 'history'
    )""",
    """CREATE TABLE request_events (
        id TEXT PRIMARY KEY,
        request_id TEXT NOT NULL REFERENCES requests(id),
        kind TEXT NOT NULL CHECK(kind IN (
            'submitted','confirmed','postponed','waitlisted','rejected','eta','rescheduled','cancelled','no_show'
        )),
        service_day TEXT,
        eta_minute INTEGER CHECK(eta_minute IS NULL OR eta_minute BETWEEN 0 AND 1439),
        reason TEXT NOT NULL DEFAULT '',
        effective_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        origin TEXT NOT NULL DEFAULT 'history'
    )""",
    """CREATE TABLE arrivals (
        request_id TEXT PRIMARY KEY REFERENCES requests(id),
        booking_id TEXT NOT NULL,
        occurred_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        origin TEXT NOT NULL DEFAULT 'history'
    )""",
    """CREATE TABLE cargo_quantities (
        id TEXT PRIMARY KEY,
        request_id TEXT NOT NULL REFERENCES requests(id),
        kind TEXT NOT NULL CHECK(kind IN ('estimate','actual','correction')),
        quantity INTEGER CHECK(quantity IS NULL OR quantity >= 0),
        unit TEXT CHECK(unit IS NULL OR unit IN ('cartons','pallets')),
        source TEXT NOT NULL,
        effective_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL
    )""",
    """CREATE TABLE crew_intervals (
        id TEXT PRIMARY KEY,
        request_id TEXT NOT NULL REFERENCES requests(id),
        booking_id TEXT NOT NULL,
        shift_date TEXT NOT NULL,
        stage TEXT NOT NULL CHECK(stage IN ('setup','unloading','checking','putaway','buffer')),
        worker_ids TEXT NOT NULL CHECK(json_valid(worker_ids)),
        bay_id TEXT,
        start_at TEXT NOT NULL,
        end_at TEXT NOT NULL,
        trigger_code TEXT NOT NULL DEFAULT 'shift_plan',
        effective_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        origin TEXT NOT NULL DEFAULT 'history'
    )""",
    """CREATE TABLE yard_outcomes (
        id TEXT PRIMARY KEY,
        request_id TEXT NOT NULL REFERENCES requests(id),
        booking_id TEXT NOT NULL,
        event TEXT NOT NULL CHECK(event IN (
            'unloading_finish','checking_start','putaway_finish',
            'stock_visible','driver_departure','container_dropoff','empty_collection'
        )),
        occurred_at TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        actual_quantity INTEGER CHECK(actual_quantity IS NULL OR actual_quantity >= 0),
        actual_unit TEXT CHECK(actual_unit IS NULL OR actual_unit IN ('cartons','pallets')),
        origin TEXT NOT NULL DEFAULT 'history',
        UNIQUE(request_id, event)
    )""",
    "CREATE INDEX req_events_req ON request_events(request_id, recorded_at, id)",
    "CREATE INDEX crew_intervals_day ON crew_intervals(shift_date, start_at)",
    "CREATE INDEX yard_outcomes_req ON yard_outcomes(request_id, occurred_at)",
    "CREATE INDEX cargo_quantities_req ON cargo_quantities(request_id, recorded_at)",
)


def normalize_company_name(name: str) -> str:
    """Case- and punctuation-normalised company key (never merges distinct legal entities blindly)."""
    cleaned = re.sub(r"[^a-z0-9]+", " ", (name or "").strip().lower()).strip()
    return re.sub(r"\s+", " ", cleaned)


def parse_aware_ts(value: str, *, field: str = "timestamp") -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing {field}")
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone offset: {value!r}")
    return dt


def to_utc_iso(dt: datetime) -> str:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("Timestamp must be offset-aware")
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def to_myt_date(dt: datetime) -> str:
    return dt.astimezone(LOCAL_TZ).date().isoformat()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _same_path(a: Path, b: Path) -> bool:
    ra, rb = a.resolve(), b.resolve()
    if ra == rb:
        return True
    if ra.exists() and rb.exists():
        try:
            return os.path.samefile(ra, rb)
        except OSError:
            return False
    return False


def _protected_roots() -> tuple[Path, ...]:
    return (
        (REPO_ROOT / "model" / "artifacts").resolve(),
        (REPO_ROOT / "database" / "backups").resolve(),
        (REPO_ROOT / "database" / "imports").resolve(),
    )


def assert_safe_generator_target(path: Path) -> Path:
    """Protect operational database, model artifacts, backups, and imports from generators."""
    resolved = path.resolve()
    for root in _protected_roots():
        if resolved == root or resolved.is_relative_to(root):
            raise ValueError(f"Refusing to write generated file inside protected path: {resolved}")
    active_default = (REPO_ROOT / "database" / "schedule.db").resolve()
    if _same_path(resolved, active_default):
        raise ValueError(f"Refusing to overwrite active operational database: {resolved}")
    env_db = os.environ.get("PRIDELOGIX_DB")
    if env_db and _same_path(resolved, Path(env_db)):
        raise ValueError(f"Refusing to write generator output into active PRIDELOGIX_DB: {resolved}")
    if resolved.name == "warehouse.db":
        raise ValueError("Refusing to overwrite a source warehouse.db path")
    return resolved


def assert_safe_import_paths(source: Path, target: Path) -> tuple[Path, Path]:
    """Validate distinct source/target paths and block writing into templates, backups, or model artifacts."""
    src = source.resolve(strict=True)
    dst = target.resolve()
    if _same_path(src, dst):
        raise ValueError("Import source and destination must not be the same file")
    lower_name = dst.name.lower()
    if "template" in lower_name or "backup" in lower_name or lower_name.startswith("pridelogix-history"):
        raise ValueError(f"Refusing to import into a template or backup path: {dst}")
    for protected in (*_protected_roots(), (REPO_ROOT / "database" / "templates").resolve()):
        if dst == protected or dst.is_relative_to(protected):
            raise ValueError(f"Refusing to import into protected path: {dst}")
    return src, dst
