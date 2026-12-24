"""Unified Alembic migration runner for PrideLogix SQLite (v5 bootstrap -> v6 -> v7 head)."""
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

V6_TABLES = {
    "alembic_version",
    "request_revisions",
    "service_segments",
    "staffing_decisions",
    "forecast_issues",
    "forecast_values",
}

V7_TABLES = {
    "customer_aliases",
    "customer_match_reviews",
    "customer_preferences",
    "calendar_disruptions",
    "weekly_roster_defaults",
    "roster_overrides",
    "worker_profiles",
    "workforce_attendance",
    "reserve_pools",
    "cargo_quantities",
    "crew_assignment_intervals",
    "import_journal",
    "runtime_state",
    "local_notices",
    "daily_outlook_versions",
}

EXTRA = V6_TABLES | V7_TABLES
HEAD_REVISION = "v7"
HEAD_USER_VERSION = 7


def migrate(sql, required, version):
    schema = sa.inspect(sql)
    names = set(schema.get_table_names())
    fields = {c["name"] for c in schema.get_columns("manager_requests")} if "manager_requests" in names else set()
    if not {"id", "customer_id", "revision", "booking_id", "quantity", "vehicle_format"} <= fields:
        raise ValueError("Invalid v5 request schema")
    expected_v5 = {
        "manager_requests": {
            "requested_day", "created_at", "status", "payload", "vehicle_type", "cargo_type", "urgent",
        },
        "customers": {"id", "created_at", "segment", "metadata"},
        "manager_request_outcomes": {"request_id", "outcome", "target_day", "recorded_at"},
        "yard_events": {"booking_id", "event", "occurred_at", "written_at", "payload"},
        "shift_workforce": {"day", "available_workers", "actual_workers", "recorded_at"},
    }
    for name, columns in expected_v5.items():
        if name not in names or not columns <= {c["name"] for c in schema.get_columns(name)}:
            raise ValueError(f"Unsupported v5 schema for {name}")
    if version >= 5 and not any(
        c["referred_table"] == "customers" for c in schema.get_foreign_keys("manager_requests")
    ):
        raise ValueError("Unsupported customer relationship")

    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent))
    cfg.attributes["connection"] = sql

    if names == required and version <= 5:
        command.stamp(cfg, "v5")
        command.upgrade(cfg, "head")
    elif names == required | V6_TABLES and version <= 6:
        if sql.scalar(sa.text("SELECT version_num FROM alembic_version")) != "v6":
            raise ValueError("Incompatible Alembic schema at v6")
        command.upgrade(cfg, "head")
    elif names != required | EXTRA:
        raise ValueError("SQLite schema does not match its declared version")

    if version < 5 and names == required | EXTRA:
        # Partial restore of a supported legacy table (e.g., manager_crew_plans drop + v2 reset).
        command.stamp(cfg, HEAD_REVISION)
        sql.exec_driver_sql(f"PRAGMA user_version = {HEAD_USER_VERSION}")

    if (
        sql.scalar(sa.text("SELECT version_num FROM alembic_version")) != HEAD_REVISION
        or set(sa.inspect(sql).get_table_names()) != required | EXTRA
    ):
        raise ValueError("Incompatible Alembic schema")

    actual = sa.inspect(sql)
    expected_head = {
        "request_revisions": {"request_id", "revision", "recorded_at", "effective_at", "snapshot"},
        "manager_requests": {"quantity_unit", "client_name", "oms_declared", "origin", "handover_at"},
        "manager_request_outcomes": {"effective_at"},
        "staffing_decisions": {"phase", "service_day", "revision", "input_digest", "approved", "final"},
        "forecast_values": {"issue_id", "target", "scope", "entity_key", "prediction"},
        "service_segments": {"booking_id", "segment_no", "shift_date", "stage", "workers"},
        "customer_aliases": {"customer_id", "raw_name", "normalized_name", "approved", "decided_at"},
        "customer_match_reviews": {"id", "request_id", "entered_name", "status", "recorded_at"},
        "customer_preferences": {"customer_id", "revision", "effective_at", "recorded_at", "arrival_preference"},
        "calendar_disruptions": {"id", "day", "kind", "scope", "closed", "effective_at", "recorded_at"},
        "weekly_roster_defaults": {"weekday", "headcount", "shift_start", "shift_end", "closed"},
        "roster_overrides": {"day", "headcount", "effective_at", "recorded_at"},
        "worker_profiles": {"id", "display_name", "qualifications", "active"},
        "workforce_attendance": {"id", "day", "role", "status", "effective_at", "recorded_at"},
        "reserve_pools": {"week_start", "workers", "effective_at", "recorded_at"},
        "cargo_quantities": {"id", "request_id", "kind", "quantity", "unit", "source", "effective_at", "recorded_at"},
        "crew_assignment_intervals": {"id", "booking_id", "shift_date", "stage", "worker_ids", "start_at", "end_at"},
        "import_journal": {"dataset_id", "content_digest", "version", "contract", "status", "summary"},
        "runtime_state": {"key", "value", "updated_at"},
        "local_notices": {"id", "kind", "subject", "status", "created_at", "dedupe_key"},
        "daily_outlook_versions": {"id", "as_of", "model", "source_digest", "payload", "recorded_at"},
    }
    for name, columns in expected_head.items():
        if not columns <= {c["name"] for c in actual.get_columns(name)}:
            raise ValueError(f"Unsupported {HEAD_REVISION} schema for {name}")
    if sql.exec_driver_sql("PRAGMA user_version").scalar() != HEAD_USER_VERSION:
        raise ValueError("Inconsistent SQLite and Alembic versions")
