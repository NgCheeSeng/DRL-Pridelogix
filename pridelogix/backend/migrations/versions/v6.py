"""Append-only operational history. Roll back using the verified pre-upgrade backup."""
import sqlalchemy as sa
from alembic import op

revision = "v6"
down_revision = "v5"


def upgrade():
    op.add_column(
        "manager_requests",
        sa.Column("quantity_unit", sa.String, sa.CheckConstraint("quantity_unit IN ('cartons','pallets')")),
    )
    op.execute(
        """UPDATE manager_requests SET quantity_unit = CASE
           WHEN json_extract(payload,'$.load.pallets') IS NOT NULL THEN 'pallets'
           WHEN json_extract(payload,'$.load.cartons') IS NOT NULL THEN 'cartons' END"""
    )
    op.add_column("manager_request_outcomes", sa.Column("effective_at", sa.String))
    op.execute("UPDATE manager_request_outcomes SET effective_at=recorded_at")
    op.create_table(
        "request_revisions",
        sa.Column("request_id", sa.Text, sa.ForeignKey("manager_requests.id"), primary_key=True),
        sa.Column("revision", sa.Integer, primary_key=True),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("snapshot", sa.JSON, nullable=False),
        sa.Column("effective_at", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
    )
    op.create_index("request_cutoff", "request_revisions", ["request_id", "recorded_at", "revision"])
    op.create_table(
        "service_segments",
        sa.Column("booking_id", sa.Text, sa.ForeignKey("bookings.id"), primary_key=True),
        sa.Column("segment_no", sa.Integer, primary_key=True),
        sa.Column("shift_date", sa.Text, nullable=False),
        sa.Column("stage", sa.Text, nullable=False),
        sa.Column("start_at", sa.Text, nullable=False),
        sa.Column("end_at", sa.Text, nullable=False),
        sa.Column("workers", sa.Integer, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
        sa.CheckConstraint("workers > 0 AND start_at < end_at"),
    )
    op.create_table(
        "forecast_issues",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("target_month", sa.Text, nullable=False),
        sa.Column("cutoff", sa.Text, nullable=False),
        sa.Column("model", sa.Text, nullable=False),
        sa.Column("source_digest", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
    )
    op.create_index("forecast_cutoff", "forecast_issues", ["target_month", "cutoff"])
    op.create_table(
        "forecast_values",
        sa.Column("issue_id", sa.Text, sa.ForeignKey("forecast_issues.id"), primary_key=True),
        sa.Column("target", sa.Text, primary_key=True),
        sa.Column("scope", sa.Text, primary_key=True),
        sa.Column("entity_key", sa.Text, primary_key=True),
        sa.Column("prediction", sa.JSON, nullable=False),
    )
    counts = ("cap", "recommendation", "approved", "committed", "attending", "absent", "offered", "called", "final")
    op.create_table(
        "staffing_decisions",
        sa.Column("service_day", sa.Text, sa.ForeignKey("manager_days.day"), primary_key=True),
        sa.Column("phase", sa.Text, primary_key=True),
        sa.Column("revision", sa.Integer, primary_key=True),
        sa.Column("cutoff", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
        *(sa.Column(k, sa.Integer, sa.CheckConstraint(f"{k} >= 0")) for k in counts),
        sa.Column("forecast_id", sa.Text, sa.ForeignKey("forecast_issues.id")),
        sa.Column("input_digest", sa.Text, nullable=False),
        sa.Column("policy", sa.Text, nullable=False),
        sa.Column("reason", sa.Text),
        sa.Column("inputs", sa.JSON, nullable=False),
        sa.CheckConstraint("phase IN ('COMMIT','REVISE') AND committed <= cap AND final <= cap"),
    )
    op.create_index("decision_cutoff", "staffing_decisions", ["service_day", "recorded_at", "revision"])
    op.execute("PRAGMA user_version = 6")
