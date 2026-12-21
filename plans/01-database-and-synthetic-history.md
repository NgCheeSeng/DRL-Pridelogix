# 1 · Keep the history before making a decision

Use a separate SQLite file for manager operations, each synthetic world and each archival backup. Results go to a new experiment directory. Training never writes back to the input database.

## Manager history

A request represents a vehicle. Enter a stable customer ID separately from its OMS reference. Anonymous records stay anonymous. Store timestamps for both occurrence and recording. Link booking outcomes, cancellations and revised ETAs to the original request. Log service segments per shift. Distinguish physical departure, unloading, put-away, stock visibility and empty collection. A roster records available staff. Only an approved opening revision sets attendance.

A fresh installation uses `data/operational/schedule.db`. An existing `data/schedule.db` takes precedence when it is the only file. Both files require explicit selection. The application argument takes precedence over `PRIDELOGIX_DB`. Docker retains its existing volume. The supported bootstrap reaches SQLite v5, then Alembic stamps v5 and upgrades to v6 inside the opening transaction. Rehearse on a copy and retain the verified SQLite backup as the rollback point. See the [database runbook](../docs/pridelogix-manager-backend.md).

## Frozen worlds

The [synthetic configuration](../config/synthetic.toml) specifies 24 regular accounts and four later entrants, monthly seasonality, 10% disruption probability and a separate overload profile. These are assumptions. Every world has 2025 history, 2026 evaluation and a four-month supply tail. Stable NumPy streams separate customer activity, booking, gate, work, collection, cap, absences and reserves.

Three container and five lorry reservations may be confirmed per day. Postponed and refused demand remains in the ledger. A cancellation releases its slot at disclosure. Customers can send multiple vehicles. Actual gates may bunch after customs delays. One row per unit type keeps carton and pallet totals separate.

Each split contains a read-only SQLite source and sorted CSV copies of metadata, customers, requests, changes, arrivals, workforce and private simulator truth. The manifest covers versions, seed, time range, mix, counts and content hashes. Inspect the [first notebook](../notebooks/01_synthetic_data.ipynb). Do not append operational customer data to a synthetic world.
