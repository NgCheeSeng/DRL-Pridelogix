# PrideLogix System Database Folder

This directory stores all operational records for PrideLogix directly inside the application folder.

## Folder Structure

```text
database/
├── schedule.db                                     # Active operational SQLite database (WAL mode, Alembic v7, 43 tables)
├── backups/                                        # Timestamped atomic SQLite backups created from the UI
├── imports/                                        # Read-only archived copies of imported operations logs
├── models/                                         # Hot-plugged DRL model bundles (MaskablePPO / MaskableDoubleDQN)
├── templates/
│   └── PrideLogix-operations-log-template.sqlite   # Blank 17-table operations log template for data preparation
└── logs/
    └── pridelogix.log                              # PII-free application startup and runtime log
```

## Active Database Table Groups (`schedule.db`)

- **Inbound bookings & requests**: `bookings`, `manager_requests`, `manager_request_outcomes`, `request_revisions`, `manager_events`, `yard_events`, `cargo_quantities`, `local_notices`.
- **Customer directory & matching**: `customers`, `customer_aliases`, `customer_preferences`, `customer_match_reviews`.
- **Workforce, roster & scheduling**: `weekly_roster_defaults`, `roster_overrides`, `worker_profiles`, `workforce_attendance`, `reserve_pools`, `shift_workforce`, `staffing_decisions`, `crew_assignment_intervals`, `service_segments`, `manager_days`, `manager_inputs`, `manager_claims`, `manager_claim_workers`, `calendar_disruptions`.
- **Forecasting & audit**: `forecast_issues`, `forecast_values`, `daily_outlook_versions`, `import_journal`, `idempotency_keys`, `manager_audit`, `runtime_state`, `alembic_version`.

## Importing a Warehouse Operations Log

1. Populate a copy of `database/templates/PrideLogix-operations-log-template.sqlite` following [pridelogix/data/README.md](../pridelogix/data/README.md).
2. Open **Operations Settings** in the top navigation bar and click **Import operations log (.sqlite)** (or launch with `--import-history <path>`).
3. The importer validates every foreign key, unit, timestamp, and single-bay rule atomically, archives a copy under `database/imports/`, publishes causal monthly arrival forecasts automatically, and activates PPO+ advance staffing predictions.
