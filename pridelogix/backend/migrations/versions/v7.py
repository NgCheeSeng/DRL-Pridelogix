"""Schema evolution: customer identity & preferences, cargo quantity revisions,
weekly roster defaults & overrides, named workers & attendance, crew intervals,
import journal, runtime cursor, simulated notices, and daily outlook versions."""
import sqlalchemy as sa
from alembic import op

revision = "v7"
down_revision = "v6"


def upgrade():
    op.add_column("manager_requests", sa.Column("client_name", sa.Text))
    op.add_column(
        "manager_requests",
        sa.Column("oms_declared", sa.Integer, nullable=False, server_default="0"),
    )
    op.add_column(
        "manager_requests",
        sa.Column("origin", sa.Text, nullable=False, server_default="local"),
    )
    op.add_column("manager_requests", sa.Column("handover_at", sa.Text))
    op.execute(
        """UPDATE manager_requests
           SET client_name = COALESCE(json_extract(payload, '$.client_name'), json_extract(payload, '$.reference')),
               oms_declared = CASE WHEN json_extract(payload, '$.oms_declared') = 1 THEN 1 ELSE 0 END,
               origin = COALESCE(json_extract(payload, '$.origin'), json_extract(payload, '$.source'), 'local')"""
    )

    op.create_table(
        "customer_aliases",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("customer_id", sa.Text, sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("raw_name", sa.Text, nullable=False),
        sa.Column("normalized_name", sa.Text, nullable=False),
        sa.Column("approved", sa.Integer, nullable=False, server_default="1"),
        sa.Column("decided_at", sa.Text, nullable=False),
        sa.Column("actor", sa.Text, nullable=False, server_default="local-manager"),
        sa.CheckConstraint("approved IN (0, 1)"),
        sa.UniqueConstraint("normalized_name", "customer_id", name="uq_customer_alias_norm"),
    )
    op.create_index("customer_aliases_norm", "customer_aliases", ["normalized_name", "approved"])

    op.create_table(
        "customer_match_reviews",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("request_id", sa.Text, sa.ForeignKey("manager_requests.id"), nullable=False),
        sa.Column("entered_name", sa.Text, nullable=False),
        sa.Column("normalized_name", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("previous_customer_id", sa.Text, sa.ForeignKey("customers.id")),
        sa.Column("resolved_customer_id", sa.Text, sa.ForeignKey("customers.id")),
        sa.Column("approved_alias", sa.Integer, nullable=False, server_default="0"),
        sa.Column("reason", sa.Text, nullable=False, server_default=""),
        sa.Column("reviewed_at", sa.Text),
        sa.Column("recorded_at", sa.Text, nullable=False),
        sa.Column("actor", sa.Text),
        sa.CheckConstraint("status IN ('pending','linked','new_customer','unresolved')"),
        sa.CheckConstraint("approved_alias IN (0, 1)"),
    )
    op.create_index("customer_match_reviews_req", "customer_match_reviews", ["request_id", "recorded_at"])

    op.create_table(
        "customer_preferences",
        sa.Column("customer_id", sa.Text, sa.ForeignKey("customers.id"), primary_key=True),
        sa.Column("revision", sa.Integer, primary_key=True),
        sa.Column("effective_at", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
        sa.Column("preferred_weekday", sa.Integer),
        sa.Column("arrival_preference", sa.Text, nullable=False, server_default="not_sure"),
        sa.Column("typical_vehicle", sa.Text),
        sa.Column("typical_cargo", sa.Text),
        sa.Column("lead_days", sa.Integer),
        sa.Column("source", sa.Text, nullable=False, server_default="declared"),
        sa.CheckConstraint("revision >= 1"),
        sa.CheckConstraint("preferred_weekday IS NULL OR preferred_weekday BETWEEN 1 AND 6"),
        sa.CheckConstraint("arrival_preference IN ('morning','afternoon','not_sure')"),
        sa.CheckConstraint("typical_vehicle IS NULL OR typical_vehicle IN ('container','lorry')"),
        sa.CheckConstraint("typical_cargo IS NULL OR typical_cargo IN ('palletised','loose')"),
        sa.CheckConstraint("lead_days IS NULL OR lead_days >= 0"),
    )
    op.create_index("customer_preferences_cutoff", "customer_preferences", ["customer_id", "recorded_at", "revision"])

    op.create_table(
        "calendar_disruptions",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("day", sa.Text, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("label", sa.Text, nullable=False),
        sa.Column("scope", sa.Text, nullable=False),
        sa.Column("customer_id", sa.Text, sa.ForeignKey("customers.id")),
        sa.Column("demand_factor", sa.Float, nullable=False, server_default="1.0"),
        sa.Column("closed", sa.Integer, nullable=False, server_default="0"),
        sa.Column("effective_at", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
        sa.Column("origin", sa.Text, nullable=False, server_default="local"),
        sa.CheckConstraint("kind IN ('holiday','promotion','closure','disruption','bay_outage','delay')"),
        sa.CheckConstraint("scope IN ('warehouse','customer')"),
        sa.CheckConstraint("(scope = 'warehouse' AND customer_id IS NULL) OR (scope = 'customer' AND customer_id IS NOT NULL)"),
        sa.CheckConstraint("demand_factor >= 0"),
        sa.CheckConstraint("closed IN (0, 1)"),
        sa.CheckConstraint("NOT (scope = 'customer' AND closed = 1)"),
    )
    op.create_index("calendar_disruptions_day", "calendar_disruptions", ["day", "recorded_at"])

    op.create_table(
        "weekly_roster_defaults",
        sa.Column("weekday", sa.Integer, primary_key=True),
        sa.Column("headcount", sa.Integer, nullable=False),
        sa.Column("shift_start", sa.Text, nullable=False),
        sa.Column("shift_end", sa.Text, nullable=False),
        sa.Column("closed", sa.Integer, nullable=False, server_default="0"),
        sa.Column("updated_at", sa.Text, nullable=False),
        sa.CheckConstraint("weekday BETWEEN 0 AND 6"),
        sa.CheckConstraint("headcount BETWEEN 0 AND 32"),
        sa.CheckConstraint("closed IN (0, 1)"),
    )

    op.create_table(
        "roster_overrides",
        sa.Column("day", sa.Text, primary_key=True),
        sa.Column("headcount", sa.Integer, nullable=False),
        sa.Column("reason", sa.Text, nullable=False, server_default=""),
        sa.Column("effective_at", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
        sa.Column("actor", sa.Text, nullable=False, server_default="local-manager"),
        sa.CheckConstraint("headcount BETWEEN 0 AND 32"),
    )

    op.create_table(
        "worker_profiles",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("display_name", sa.Text, nullable=False),
        sa.Column("qualifications", sa.Text, nullable=False, server_default='["container","lorry","checking","putaway"]'),
        sa.Column("active", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_at", sa.Text, nullable=False),
        sa.CheckConstraint("json_valid(qualifications)"),
        sa.CheckConstraint("active IN (0, 1)"),
    )

    op.create_table(
        "workforce_attendance",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("day", sa.Text, nullable=False),
        sa.Column("worker_id", sa.Text, sa.ForeignKey("worker_profiles.id")),
        sa.Column("role", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("start_at", sa.Text),
        sa.Column("end_at", sa.Text),
        sa.Column("effective_at", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
        sa.Column("origin", sa.Text, nullable=False, server_default="local"),
        sa.CheckConstraint("role IN ('regular','reserve')"),
        sa.CheckConstraint("status IN ('planned','present','absent','offered','called')"),
    )
    op.create_index("workforce_attendance_day", "workforce_attendance", ["day", "recorded_at"])

    op.create_table(
        "reserve_pools",
        sa.Column("week_start", sa.Text, primary_key=True),
        sa.Column("workers", sa.Integer, nullable=False),
        sa.Column("effective_at", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
        sa.Column("actor", sa.Text, nullable=False, server_default="local-manager"),
        sa.CheckConstraint("workers BETWEEN 0 AND 32"),
    )

    op.create_table(
        "cargo_quantities",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("request_id", sa.Text, sa.ForeignKey("manager_requests.id"), nullable=False),
        sa.Column("booking_id", sa.Text, sa.ForeignKey("bookings.id")),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("quantity", sa.Integer),
        sa.Column("unit", sa.Text),
        sa.Column("source", sa.Text, nullable=False),
        sa.Column("effective_at", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
        sa.CheckConstraint("kind IN ('estimate','actual','correction')"),
        sa.CheckConstraint("quantity IS NULL OR quantity >= 0"),
        sa.CheckConstraint("unit IS NULL OR unit IN ('cartons','pallets')"),
    )
    op.create_index("cargo_quantities_req", "cargo_quantities", ["request_id", "recorded_at"])

    op.create_table(
        "crew_assignment_intervals",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("booking_id", sa.Text, sa.ForeignKey("bookings.id"), nullable=False),
        sa.Column("shift_date", sa.Text, nullable=False),
        sa.Column("stage", sa.Text, nullable=False),
        sa.Column("worker_ids", sa.Text, nullable=False),
        sa.Column("bay_id", sa.Text),
        sa.Column("start_at", sa.Text, nullable=False),
        sa.Column("end_at", sa.Text, nullable=False),
        sa.Column("planned", sa.Integer, nullable=False, server_default="0"),
        sa.Column("trigger_code", sa.Text, nullable=False),
        sa.Column("effective_at", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
        sa.Column("origin", sa.Text, nullable=False, server_default="local"),
        sa.CheckConstraint("stage IN ('setup','unloading','checking','putaway','buffer')"),
        sa.CheckConstraint("json_valid(worker_ids)"),
        sa.CheckConstraint("planned IN (0, 1)"),
        sa.CheckConstraint("start_at < end_at"),
    )
    op.create_index("crew_intervals_day", "crew_assignment_intervals", ["shift_date", "booking_id", "start_at"])

    op.create_table(
        "import_journal",
        sa.Column("dataset_id", sa.Text, primary_key=True),
        sa.Column("content_digest", sa.Text, primary_key=True),
        sa.Column("version", sa.Text, nullable=False),
        sa.Column("seed", sa.Integer),
        sa.Column("source_name", sa.Text, nullable=False),
        sa.Column("contract", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("summary", sa.Text, nullable=False),
        sa.Column("imported_at", sa.Text, nullable=False),
        sa.CheckConstraint("status IN ('applied','rejected')"),
        sa.CheckConstraint("json_valid(summary)"),
    )

    op.create_table(
        "runtime_state",
        sa.Column("key", sa.Text, primary_key=True),
        sa.Column("value", sa.Text, nullable=False),
        sa.Column("updated_at", sa.Text, nullable=False),
        sa.CheckConstraint("json_valid(value)"),
    )

    op.create_table(
        "local_notices",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("request_id", sa.Text, sa.ForeignKey("manager_requests.id")),
        sa.Column("booking_id", sa.Text, sa.ForeignKey("bookings.id")),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("recipient", sa.Text, nullable=False, server_default=""),
        sa.Column("subject", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="simulated"),
        sa.Column("created_at", sa.Text, nullable=False),
        sa.Column("dedupe_key", sa.Text, unique=True),
    )

    op.create_table(
        "daily_outlook_versions",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("as_of", sa.Text, nullable=False),
        sa.Column("model", sa.Text, nullable=False),
        sa.Column("source_digest", sa.Text, nullable=False),
        sa.Column("horizon_days", sa.Integer, nullable=False, server_default="7"),
        sa.Column("coverage", sa.Text, nullable=False),
        sa.Column("payload", sa.Text, nullable=False),
        sa.Column("recorded_at", sa.Text, nullable=False),
        sa.CheckConstraint("json_valid(coverage) AND json_valid(payload)"),
        sa.CheckConstraint("horizon_days >= 1"),
    )
    op.create_index("daily_outlook_as_of", "daily_outlook_versions", ["as_of", "recorded_at"])

    op.execute("PRAGMA user_version = 7")
