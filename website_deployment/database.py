import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from pridelogix.domain import Booking, Warehouse
from pridelogix.manager import vehicle_type


from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from .migrations import migrate

LATEST_VERSION = 6


def engine(path, *, readonly=False):
    return create_engine("sqlite://", creator=lambda: connect(path, readonly=readonly), poolclass=NullPool)

LEGACY_TABLES = {"bookings", "warehouse", "schedules"}
V5_TABLES = {"customers", "manager_request_outcomes", "yard_events", "shift_workforce"}

BASE_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS bookings (
        id TEXT PRIMARY KEY, day TEXT NOT NULL, vehicle TEXT NOT NULL, payload TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS bookings_day ON bookings(day, vehicle)",
    "CREATE UNIQUE INDEX IF NOT EXISTS booking_identity_day ON bookings(id, day)",
    "CREATE TABLE IF NOT EXISTS warehouse (day TEXT PRIMARY KEY, payload TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS schedules (day TEXT PRIMARY KEY, payload TEXT NOT NULL)",
)

CLAIM_SCHEMA = (
    """CREATE TABLE manager_claims (
        booking_id TEXT NOT NULL, day TEXT NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('appointment','protection','service')),
        dock_id TEXT NOT NULL, starts REAL NOT NULL, ends REAL NOT NULL, releases REAL NOT NULL,
        crew_size INTEGER NOT NULL CHECK(crew_size BETWEEN 1 AND 32),
        PRIMARY KEY(booking_id, kind, day),
        FOREIGN KEY(booking_id, day) REFERENCES bookings(id, day),
        FOREIGN KEY(day, dock_id) REFERENCES manager_docks(day, id),
        CHECK(starts >= 0 AND starts < ends AND ends <= releases AND releases <= 86400))""",
    """CREATE INDEX manager_dock_claims ON manager_claims(day, dock_id, starts, releases)""",
    """CREATE TABLE manager_claim_workers (
        booking_id TEXT NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL, worker_id TEXT NOT NULL,
        PRIMARY KEY(booking_id, kind, day, worker_id),
        FOREIGN KEY(booking_id, kind, day) REFERENCES manager_claims(booking_id, kind, day) ON DELETE CASCADE,
        FOREIGN KEY(day, worker_id) REFERENCES manager_workers(day, id))""",
    """CREATE INDEX manager_worker_claims ON manager_claim_workers(day, worker_id)""",
)

MANAGER_SCHEMA = (
    """CREATE TABLE legacy_schedule_archive (
        day TEXT PRIMARY KEY, payload TEXT NOT NULL CHECK(json_valid(payload)))""",
    """CREATE TABLE manager_days (
        day TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0 CHECK(revision >= 0),
        roster TEXT CHECK(roster IS NULL OR json_valid(roster)))""",
    """CREATE TABLE manager_workers (
        day TEXT NOT NULL REFERENCES manager_days(day), id TEXT NOT NULL, PRIMARY KEY(day, id))""",
    """CREATE TABLE manager_docks (
        day TEXT NOT NULL REFERENCES manager_days(day), id TEXT NOT NULL, PRIMARY KEY(day, id))""",
    """CREATE TABLE manager_requests (
        id TEXT PRIMARY KEY, requested_day TEXT NOT NULL REFERENCES manager_days(day),
        status TEXT NOT NULL CHECK(status IN ('pending','waitlisted','confirmed','declined')),
        revision INTEGER NOT NULL DEFAULT 0 CHECK(revision >= 0),
        created_at TEXT, payload TEXT NOT NULL CHECK(json_valid(payload)),
        booking_id TEXT UNIQUE REFERENCES bookings(id),
        CHECK((status = 'confirmed') = (booking_id IS NOT NULL)))""",
    """CREATE INDEX manager_waitlist ON manager_requests(requested_day, status, created_at, id)""",
    """CREATE TABLE manager_decisions (
        id INTEGER PRIMARY KEY, request_id TEXT NOT NULL REFERENCES manager_requests(id),
        action TEXT NOT NULL CHECK(action IN ('confirm','waitlist','decline')),
        reason_code TEXT NOT NULL, reason TEXT NOT NULL, decided_at TEXT NOT NULL)""",
    """CREATE TABLE manager_legacy_locks (
        booking_id TEXT PRIMARY KEY, day TEXT NOT NULL, payload TEXT NOT NULL CHECK(json_valid(payload)),
        resolved INTEGER NOT NULL DEFAULT 0 CHECK(resolved IN (0,1)),
        FOREIGN KEY(booking_id, day) REFERENCES bookings(id, day))""",
    *CLAIM_SCHEMA,
    """CREATE TABLE manager_events (
        id INTEGER PRIMARY KEY, booking_id TEXT NOT NULL REFERENCES bookings(id),
        event TEXT NOT NULL CHECK(event IN ('arrival','assign','start','complete')),
        occurred_at TEXT NOT NULL, written_at TEXT NOT NULL, payload TEXT NOT NULL CHECK(json_valid(payload)),
        UNIQUE(booking_id,event))""",
    """CREATE TABLE manager_openings (
        day TEXT PRIMARY KEY REFERENCES manager_days(day), id TEXT NOT NULL UNIQUE,
        payload TEXT NOT NULL CHECK(json_valid(payload)))""",
    """CREATE TABLE manager_audit (
        id INTEGER PRIMARY KEY, day TEXT NOT NULL REFERENCES manager_days(day), revision INTEGER NOT NULL,
        operation TEXT NOT NULL, actor TEXT NOT NULL, written_at TEXT NOT NULL,
        payload TEXT NOT NULL CHECK(json_valid(payload)), UNIQUE(day, revision))""",
    """CREATE TABLE manager_inputs (
        day TEXT NOT NULL, revision INTEGER NOT NULL, observed_at TEXT NOT NULL,
        payload TEXT NOT NULL CHECK(json_valid(payload)), PRIMARY KEY(day, revision),
        FOREIGN KEY(day, revision) REFERENCES manager_audit(day, revision))""",
    """CREATE INDEX manager_cutoff_history ON manager_inputs(day, observed_at, revision)""",
    """CREATE TABLE manager_retries (
        scope TEXT NOT NULL, key TEXT NOT NULL, fingerprint TEXT NOT NULL,
        response TEXT NOT NULL CHECK(json_valid(response)), PRIMARY KEY(scope, key))""",
)


CREW_PLAN_SCHEMA = """CREATE TABLE manager_crew_plans (
    day TEXT NOT NULL REFERENCES manager_days(day),
    revision INTEGER NOT NULL CHECK(revision >= 0),
    previous_revision INTEGER,
    payload TEXT NOT NULL CHECK(json_valid(payload)),
    PRIMARY KEY(day,revision),
    FOREIGN KEY(day,previous_revision) REFERENCES manager_crew_plans(day,revision),
    CHECK((revision = 0 AND previous_revision IS NULL) OR
          (revision > 0 AND previous_revision IS NOT NULL AND previous_revision = revision - 1))
)"""

V5_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS customers (
        id TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        segment TEXT NOT NULL DEFAULT 'general',
        metadata TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(metadata))
    )""",
    """CREATE TABLE IF NOT EXISTS manager_request_outcomes (
        id INTEGER PRIMARY KEY,
        request_id TEXT NOT NULL REFERENCES manager_requests(id),
        outcome TEXT NOT NULL CHECK(outcome IN ('confirmed','rejected','waitlisted','postponed','cancelled')),
        target_day TEXT,
        reason_code TEXT NOT NULL,
        reason TEXT NOT NULL,
        recorded_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS manager_request_outcomes_req ON manager_request_outcomes(request_id, recorded_at)",
    """CREATE TABLE IF NOT EXISTS yard_events (
        id INTEGER PRIMARY KEY,
        booking_id TEXT NOT NULL REFERENCES bookings(id),
        event TEXT NOT NULL CHECK(event IN (
            'unloading_finish','checking_start','putaway_finish',
            'stock_visible','driver_departure','container_dropoff','empty_collection'
        )),
        occurred_at TEXT NOT NULL,
        written_at TEXT NOT NULL,
        payload TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(payload)),
        UNIQUE(booking_id, event)
    )""",
    "CREATE INDEX IF NOT EXISTS yard_events_booking ON yard_events(booking_id, occurred_at)",
    """CREATE TABLE IF NOT EXISTS shift_workforce (
        day TEXT PRIMARY KEY REFERENCES manager_days(day),
        available_workers INTEGER NOT NULL CHECK(available_workers >= 0),
        recommended_workers INTEGER CHECK(recommended_workers IS NULL OR recommended_workers >= 0),
        actual_workers INTEGER CHECK(actual_workers IS NULL OR actual_workers >= 0),
        policy_source TEXT,
        recorded_at TEXT NOT NULL
    )""",
)

V5_REQUEST_COLUMNS = (
    ("customer_id", "TEXT REFERENCES customers(id)"),
    ("vehicle_type", "TEXT CHECK(vehicle_type IS NULL OR vehicle_type IN ('container','lorry'))"),
    ("vehicle_format", "TEXT"),
    ("cargo_type", "TEXT CHECK(cargo_type IS NULL OR cargo_type IN ('palletised','loose'))"),
    ("quantity", "INTEGER CHECK(quantity IS NULL OR quantity >= 0)"),
    ("urgent", "INTEGER NOT NULL DEFAULT 0 CHECK(urgent IN (0,1))"),
)

V5_REQUEST_INDEXES = (
    "CREATE INDEX IF NOT EXISTS manager_requests_customer_day ON manager_requests(customer_id, requested_day)",
    "CREATE INDEX IF NOT EXISTS manager_requests_day_vehicle ON manager_requests(requested_day, vehicle_type)",
)


def connect(path, *, readonly=False, timeout=5):
    if readonly:
        connection = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=timeout)
    else:
        connection = sqlite3.connect(path, timeout=timeout)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def encode(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def request_metadata_from_payload(payload):
    load = payload.get("load") or {}
    vehicle = payload.get("vehicle_type")
    if vehicle == "truck":
        vehicle = "lorry"
    cargo = load.get("cargo")
    if cargo not in ("palletised", "loose"):
        cargo = None
    quantity = load.get("pallets") if load.get("pallets") is not None else load.get("cartons")
    return (
        payload.get("customer_id"),
        vehicle,
        payload.get("vehicle_format"),
        cargo,
        quantity,
        int(bool(payload.get("urgent"))),
    )


def request_columns(connection):
    return {row[1] for row in connection.execute("PRAGMA table_info(manager_requests)")}


def legacy_request(connection, booking, written_at=None):
    day = booking.day.isoformat()
    connection.execute("INSERT OR IGNORE INTO manager_days(day) VALUES (?)", (day,))
    payload = {"requested_day": day, "vehicle_type": vehicle_type(booking.vehicle),
               "direction": booking.direction, "reference": booking.customer, "eta": booking.eta,
               "arrival_until": booking.arrival_until, "urgent": booking.urgent,
               "load": booking.workload.model_dump(), "source": "legacy"}
    if "vehicle_type" in request_columns(connection):
        customer_id, vtype, vformat, cargo, quantity, urgent = request_metadata_from_payload(payload)
        connection.execute(
            """INSERT INTO manager_requests(
                   id, requested_day, status, revision, created_at, payload, booking_id,
                   customer_id, vehicle_type, vehicle_format, cargo_type, quantity, urgent
               ) VALUES (?, ?, 'confirmed', 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("legacy:" + booking.id, day, written_at, encode(payload), booking.id,
             customer_id, vtype, vformat, cargo, quantity, urgent),
        )
    else:
        connection.execute(
            """INSERT INTO manager_requests(id, requested_day, status, revision, created_at, payload, booking_id)
               VALUES (?, ?, 'confirmed', 0, ?, ?, ?)""",
            ("legacy:" + booking.id, day, written_at, encode(payload), booking.id),
        )


def table_names(connection):
    return {row[0] for row in connection.execute(
        "SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}


def foreign_keys(connection):
    violations = connection.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise ValueError(f"Invalid SQLite references: {violations[:10]}")


def widen_claim_headcount(connection):
    connection.execute("ALTER TABLE manager_claim_workers RENAME TO old_manager_claim_workers")
    connection.execute("ALTER TABLE manager_claims RENAME TO old_manager_claims")
    for statement in CLAIM_SCHEMA:
        if statement.startswith("CREATE TABLE"):
            connection.execute(statement)
    connection.execute("INSERT INTO manager_claims SELECT booking_id,day,kind,dock_id,starts,ends,releases,crew_size FROM old_manager_claims")
    connection.execute("INSERT INTO manager_claim_workers SELECT booking_id,day,kind,worker_id FROM old_manager_claim_workers")
    connection.execute("DROP TABLE old_manager_claim_workers")
    connection.execute("DROP TABLE old_manager_claims")
    for statement in CLAIM_SCHEMA:
        if statement.startswith("CREATE INDEX"):
            connection.execute(statement)


def upgrade_v5(connection):
    for statement in V5_SCHEMA:
        connection.execute(statement)
    existing = request_columns(connection)
    for column, definition in V5_REQUEST_COLUMNS:
        if column not in existing:
            connection.execute(f"ALTER TABLE manager_requests ADD COLUMN {column} {definition}")
    for index_sql in V5_REQUEST_INDEXES:
        connection.execute(index_sql)
    rows = connection.execute(
        "SELECT id, payload FROM manager_requests WHERE vehicle_type IS NULL"
    ).fetchall()
    for request_id, raw_payload in rows:
        data = json.loads(raw_payload)
        customer_id, vtype, vformat, cargo, quantity, urgent = request_metadata_from_payload(data)
        if customer_id is not None:
            connection.execute(
                "INSERT OR IGNORE INTO customers(id, created_at, segment, metadata) VALUES (?, ?, 'general', '{}')",
                (customer_id, data.get("created_at") or "1970-01-01T00:00:00+08:00"),
            )
        connection.execute(
            """UPDATE manager_requests
               SET customer_id = COALESCE(customer_id, ?),
                   vehicle_type = ?, vehicle_format = ?, cargo_type = ?, quantity = ?, urgent = ?
               WHERE id = ?""",
            (customer_id, vtype, vformat, cargo, quantity, urgent, request_id),
        )


def initialize(path, *, allow_populated=False, rebuild=None):
    with engine(path).connect() as sql:
        connection = sql.connection.driver_connection
        with sql.begin():
            connection.execute("BEGIN IMMEDIATE")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version > LATEST_VERSION:
                raise ValueError(f"Unknown SQLite schema version {version}")
            if version < 2:
                tables = table_names(connection)
                if tables and tables != LEGACY_TABLES:
                    raise ValueError("Unexpected tables in the legacy SQLite schema")
                populated = any(connection.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in tables)
                if populated and not allow_populated:
                    raise ValueError("Populated legacy database requires a staged database migrate cutover")
                for statement in BASE_SCHEMA:
                    connection.execute(statement)
                if version == 0:
                    connection.execute("PRAGMA user_version = 1")
                for statement in MANAGER_SCHEMA:
                    connection.execute(statement)
                backfill(connection)
                connection.execute("PRAGMA user_version = 2")
            if version < 3:
                connection.execute(CREW_PLAN_SCHEMA)
                connection.execute("PRAGMA user_version = 3")
            if version < 4:
                if version >= 2:
                    widen_claim_headcount(connection)
                connection.execute("PRAGMA user_version = 4")
            if version < 5:
                upgrade_v5(connection)
                connection.execute("PRAGMA user_version = 5")
            required = LEGACY_TABLES | {statement.split()[2] for statement in MANAGER_SCHEMA
                                        if statement.startswith("CREATE TABLE")}
            required.add("manager_crew_plans")
            required.update(V5_TABLES)
            migrate(sql, required, version)
            if version < 2 and rebuild is not None:
                rebuild(connection)
            foreign_keys(connection)
        connection.execute("PRAGMA journal_mode = WAL")


def backfill(connection):
    bookings = {}
    for booking_id, day, vehicle, payload in connection.execute("SELECT id, day, vehicle, payload FROM bookings"):
        booking = Booking.model_validate_json(payload)
        if (booking.id, booking.day.isoformat(), booking.vehicle) != (booking_id, day, vehicle):
            raise ValueError(f"Legacy booking columns mismatch for {booking_id!r}")
        bookings[booking_id] = day
        legacy_request(connection, booking)
    for day, payload in connection.execute("SELECT day, payload FROM warehouse"):
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError(f"Invalid warehouse day {day!r}")
        site = Warehouse.model_validate_json(payload)
        for lock in site.locked:
            if bookings.get(lock.booking_id) != day:
                raise ValueError(f"Invalid legacy locked booking reference {lock.booking_id!r}")
            connection.execute("INSERT INTO manager_legacy_locks VALUES (?, ?, ?, 0)",
                               (lock.booking_id, day, encode(lock.model_dump())))
    for day, payload in connection.execute("SELECT day, payload FROM schedules"):
        schedule = json.loads(payload)
        if date.fromisoformat(day).isoformat() != day or not isinstance(schedule, dict) or schedule.get("day", day) != day:
            raise ValueError(f"Invalid legacy schedule for {day}")
        for name in ("assignments", "deferred"):
            rows = schedule.get(name)
            if not isinstance(rows, list) or any(
                not isinstance(row, dict) or bookings.get(row.get("booking_id")) != day for row in rows
            ):
                raise ValueError(f"Invalid legacy schedule references for {day} in {name}")
        connection.execute("INSERT INTO legacy_schedule_archive VALUES (?,?)", (day, payload))


def snapshot(connection):
    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed")
    foreign_keys(connection)
    schema = connection.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY type,name").fetchall()
    data = {}
    for table in sorted(table_names(connection)):
        quoted = '"' + table.replace('"', '""') + '"'
        rows = connection.execute(f"SELECT * FROM {quoted}").fetchall()
        data[table] = sorted(rows, key=repr)
    return connection.execute("PRAGMA user_version").fetchone()[0], schema, data


def backup(source, destination):
    source, destination = Path(source).resolve(strict=True), Path(destination).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if any(path.exists() for path in sidecars(destination)):
        raise ValueError("Backup destination has SQLite sidecars")
    with destination.open("xb"):
        pass
    try:
        with closing(connect(source, readonly=True)) as original, closing(connect(destination)) as copied:
            original.execute("BEGIN")
            expected = snapshot(original)
            original.backup(copied)
            if snapshot(copied) != expected:
                raise ValueError("Backup comparison failed")
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return destination


def sidecars(path):
    return tuple(Path(str(path) + suffix) for suffix in ("-wal", "-shm", "-journal"))


def checkpoint(path):
    if not path.exists():
        return
    with closing(connect(path, timeout=0.1)) as connection:
        # A TRUNCATE checkpoint returns (busy, frames, checkpointed).
        mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
        if mode == "wal" and connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone() != (0, 0, 0):
            raise ValueError(f"Database checkpoint was busy: {path}")


def replace_from(source, target, *, before_replace=None, prepare=None, replace_existing=False):
    source, target = Path(source).resolve(strict=True), Path(target).resolve()
    if source == target:
        raise ValueError("Source and target must be separate paths")
    target_existed = target.exists()
    if (target_existed and not replace_existing) or (replace_existing and before_replace is None):
        raise ValueError("Existing target requires explicit replacement and a separate safety backup")
    if before_replace is not None:
        safety = Path(before_replace).resolve()
        if safety == source or safety == target:
            raise ValueError("Safety backup must be a separate path")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".pridelogix-", dir=target.parent) as directory:
        staged = Path(directory) / target.name
        backup(source, staged)
        if prepare is not None:
            prepare(staged)
        with closing(connect(staged, readonly=True)) as connection:
            snapshot(connection)
        if target.exists() != target_existed:
            raise ValueError("Target changed during staging")
        if target_existed:
            backup(target, before_replace)
            with TemporaryDirectory(prefix="pridelogix-restore-proof-") as rehearsal:
                backup(before_replace, Path(rehearsal) / "verified.sqlite")
        checkpoint(staged)
        checkpoint(target)
        if any(path.exists() for database in (staged, target) for path in sidecars(database)):
            raise ValueError("SQLite sidecars remain; close all database users before replacing the target")
        if target_existed:
            os.replace(staged, target)
        elif os.name == "nt":
            # Windows rename fails if the destination already exists.
            staged.rename(target)
        else:
            os.link(staged, target)
    return target
