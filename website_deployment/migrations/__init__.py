"""Reviewed v5 bootstrap to current Alembic head inside the caller's SQLite transaction."""
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

EXTRA = {"alembic_version", "request_revisions", "service_segments", "staffing_decisions",
         "forecast_issues", "forecast_values"}


def migrate(sql, required, version):
    schema = sa.inspect(sql)
    names = set(schema.get_table_names())
    fields = {c["name"] for c in schema.get_columns("manager_requests")} if "manager_requests" in names else set()
    if not {"id", "customer_id", "revision", "booking_id", "quantity", "vehicle_format"} <= fields:
        raise ValueError("Invalid v5 request schema")
    expected = {
        "manager_requests": {"requested_day", "created_at", "status", "payload", "vehicle_type",
                             "cargo_type", "urgent"},
        "customers": {"id", "created_at", "segment", "metadata"},
        "manager_request_outcomes": {"request_id", "outcome", "target_day", "recorded_at"},
        "yard_events": {"booking_id", "event", "occurred_at", "written_at", "payload"},
        "shift_workforce": {"day", "available_workers", "actual_workers", "recorded_at"},
    }
    for name, columns in expected.items():
        if name not in names or not columns <= {c["name"] for c in schema.get_columns(name)}:
            raise ValueError(f"Unsupported v5 schema for {name}")
    if version >= 5 and not any(c["referred_table"] == "customers"
                                for c in schema.get_foreign_keys("manager_requests")):
        raise ValueError("Unsupported customer relationship")
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent))
    cfg.attributes["connection"] = sql
    if names == required and version <= 5:
        command.stamp(cfg, "v5")
        command.upgrade(cfg, "head")
    elif names != required | EXTRA:
        raise ValueError("SQLite schema does not match its declared version")
    if (sql.scalar(sa.text("SELECT version_num FROM alembic_version")) != "v6"
            or set(sa.inspect(sql).get_table_names()) != required | EXTRA):
        raise ValueError("Incompatible Alembic schema")
    if version < 5 and names == required | EXTRA:  # partial restore of a supported legacy table
        command.stamp(cfg, "v6")
        sql.exec_driver_sql("PRAGMA user_version = 6")
    actual = sa.inspect(sql)
    for name, columns in {
        "request_revisions": {"request_id","revision","recorded_at","effective_at","snapshot"},
        "manager_requests": {"quantity_unit"}, "manager_request_outcomes": {"effective_at"},
        "staffing_decisions": {"phase","service_day","revision","input_digest","approved","final"},
        "forecast_values": {"issue_id","target","scope","entity_key","prediction"},
        "service_segments": {"booking_id","segment_no","shift_date","stage","workers"}
    }.items():
        if not columns <= {c["name"] for c in actual.get_columns(name)}:
            raise ValueError(f"Unsupported v6 schema for {name}")
    if sql.exec_driver_sql("PRAGMA user_version").scalar() != 6:
        raise ValueError("Inconsistent SQLite and Alembic versions")
