# PrideLogix manager API and SQLite operations

The manager API uses `/api/v1`. The legacy calendar, warehouse, booking, health and A* policy routes remain available. The application runs without policy archives or the training dependencies. Interactive OpenAPI is available at `/docs` and the machine-readable contract at `/openapi.json`.

## Manager requests

Read `GET /api/v1/days/{day}` before each action. Dates and operational timestamps use Asia/Kuala_Lumpur. Every mutation takes an `Idempotency-Key` header and the day’s `expected_revision`. Use the affected revisions in successful responses to refresh the day views. Alternate-date confirmations take the requested day’s revision and the alternate day’s `expected_target_revision`.

| Method and route | Example JSON body |
| --- | --- |
| PUT `/api/v1/warehouses/2027-01-04/roster` | `{"expected_revision":0,"headcount":6,"generate_worker_ids":true}` |
| POST `/api/v1/requests` | `{"expected_revision":1,"requested_day":"2027-01-04","vehicle_type":"lorry","direction":"inbound","eta":"09:00","arrival_until":"10:30","reference":"INT-10","load":{"pallets":1}}` |
| POST `/api/v1/requests/{id}/decisions` | `{"expected_revision":2,"action":"waitlist","reason_code":"no_slot","reason":"No dock can finish before closing"}` |
| POST `/api/v1/requests/{id}/decisions` | `{"expected_revision":3,"action":"confirm","reason":"Next day agreed","target_day":"2027-01-05","expected_target_revision":1}` |
| POST `/api/v1/bookings/{id}/reservation` | `{"expected_revision":2,"action":"protect","reason":"Priority appointment agreed"}` |
| POST `/api/v1/bookings/{id}/events` | `{"expected_revision":3,"event":"arrival","occurred_at":"2027-01-05T08:55:00+08:00"}` |
| POST `/api/v1/bookings/{id}/events` | `{"expected_revision":4,"event":"assign","occurred_at":"2027-01-05T09:00:00+08:00","dock_id":"D2","worker_ids":["W01","W02"]}` |
| POST `/api/v1/bookings/{id}/events` | `{"expected_revision":5,"event":"start","occurred_at":"2027-01-05T09:10:00+08:00"}` |
| POST `/api/v1/bookings/{id}/events` | `{"expected_revision":6,"event":"complete","occurred_at":"2027-01-05T10:00:00+08:00"}` |

Use `GET /api/v1/dispatch/recommendation?date=2027-01-05` to get either `action: "assign"` with a recommendation ID, estimated interval, crew options and priority, or `action: "wait"` with a reason and the next known decision time when available. Include the returned `recommendation_id` when approving a displayed recommendation. A changed crew or dock requires `override_reason`. The assignment commits the crew and dock for setup. The start event records physical unloading. Completion records actual closeout and extends occupation through the warehouse buffer. The start event exposes `wait_minutes` from gate arrival. A late closeout can record overtime and affected planned commitments while preserving the actual buffer. The operational workflow requires observations and release to stay on the committed operating date.

Supply an explicit worker list or generate stable `W01`-style IDs. Unavailability windows are supplied under `unavailable` by worker ID as `{"start":"12:00","end":"12:30"}` pairs. The day response includes the configured shift, resources, opening snapshot, live assignments and individual worker availability. Legacy whole-crew bookings retain their calendar projection. Where a legacy crew has no individual mapping, its scheduled lane conservatively occupies the entire manager roster. A legacy protected lock with an unknown crew blocks assignment and confirmation until the manager supplies a `legacy_crews` mapping.

Request states are `pending`, `waitlisted`, `confirmed` and `declined`. Use `waitlist` again to record a review, or `decline` with a reason to close the request. Confirmation sets the immutable service date. Booking progress runs through `confirmed`, `arrived`, `preparing`, `in_progress` and `completed`. Protection is independent. `protect` without resource fields uses the appointment, `amend` specifies a complete interval, dock and crew, and `release` removes protection. Missed protection retains its historical slot and booking identity. The snapshot reports a missed slot separately from its recorded reservation.

The opening snapshot is immutable. A delayed capture uses the latest recorded inputs available at the opening cutoff. A late first roster or a migrated legacy booking without observation history marks the snapshot incomplete. The application currently uses the deterministic policy. The optional learned shadow is disabled.

### Retry and error examples

An identical command replay returns its original response and revision, even after later changes or a restart. Retry a timeout or a 503 with the same key and payload. After a stale revision, refresh the days, review the action, and issue the revised request with a new key. The demo scopes keys by operation and resource and records the actor as `local-manager`. Deployments that enable authentication must derive the actor from the authenticated server session.

```json
{"detail":{"reason_code":"stale_revision","message":"Refresh this day before retrying the action","day":"2027-01-05","revision":7}}
```

| Status | Reason codes | Handling |
| --- | --- | --- |
| 404 | `not_found` | Refresh the request or booking reference. |
| 409 | `stale_revision`, `stale_recommendation` | Read current state and review again. |
| 409 | `idempotency_key_reused`, `invalid_transition` | Use a new key for a new action or reload progress for an already-applied transition. |
| 409 | `commitment_conflict`, `capacity_unavailable`, `resource_unavailable`, `hold_required` | Review the current locks, roster, holds and available capacity. |
| 422 | `validation_error`, `target_revision_required`, `invalid_observation_time`, `override_reason_required` | Correct the highlighted fields. Schema errors include a `fields` array with location, type and message. |
| 503 | `database_busy` | Retry the original command after the `Retry-After` interval. |

## V4 inbound advisory and recording

Set the roster to the daily availability. A staffing approval is an audit record. It never rewrites worker IDs or existing appointments. Keep customer IDs pseudonymous and separate from the OMS reference. Use the same revision and retry headers as other manager writes.

| Route under `/api/v1` | Manager action |
|---|---|
| `POST /requests/{id}/cancel` | Supply the current revision and a reason. Only unstarted inbound work can be cancelled. History keeps the original submission, postponement and booking. |
| `POST /bookings/{id}/yard-events` | Supply the revision, `event` and offset-aware `occurred_at`. Choices include `container_dropoff`, `unloading_finish`, `driver_departure`, `checking_start`, `putaway_finish`, `stock_visible` and `empty_collection`. For `segment` also supply `stage`, `started_at` and positive `workers`. Split work at closing. |
| `GET /forecasts/{YYYY-MM}` | Inspect the latest published issue and the expected `source` for the local import. |
| `POST /forecasts/{YYYY-MM}` | Send `service_day` in the month, `expected_revision` and the reviewed `source_digest`. The file must match the previous operating close and both warehouse targets. |
| `GET /warehouses/{day}/staffing-decisions?phase=COMMIT` | Read cap, open bookings, advice, history, forecast and input digest. Approve regular workers before opening. |
| `GET /warehouses/{day}/staffing-decisions?phase=REVISE&absent=2&offered=3` | Review absence and reserve figures against the closing commitment. The action is the reserve count. The total includes attendees. |
| `POST /warehouses/{day}/staffing-decisions` | Send `expected_revision`, `input_digest`, `phase`, `approved` and an override `reason` when changed. Include `absent` and `offered` only for REVISE. The service accepts opening attendance from 08:00 MYT on the service day. |

The prototype permits advance review and records the actual approval time. The experiment uses exact previous-close and 08:00 cutoffs. Set `PRIDELOGIX_ADVICE` to a trusted local folder for manager-reviewed JSON. Its absence leaves the labelled booking-only estimate available. This fallback counts open bookings using full public cycle estimates, including partially processed jobs until visibility is recorded. It can overstate remaining work.

- A daily file has the name `YYYY-MM-DD-COMMIT.json` or `YYYY-MM-DD-REVISE.json`. Include `contract` equal to `v4.two-phase.1`, the current `input_digest`, a policy identifier in `policy`, integer `count`, offset-aware `cutoff` and `expires`. A missing, expired, mismatched or out-of-range recommendation cannot control the approved count.
- A monthly file has the name `YYYY-MM.forecast.json`. Copy the three fields from `source`, add `contract` equal to `v4.monthly.1`, versioned `model` and `values`. Each row gives `target` (request or arrival), `scope` (customer or warehouse), `entity_key`, probability, expected containers, lorries, pallets, cartons and hours. Warehouse rows require ordered P10, P50, P90 and regime. See the [executable example](../tests/v4/test_workflow.py). The HTTP service never trains or promotes a model. Synthetic experiment results cannot be imported as operational advice merely by renaming them.

### Research extract from an authorised copy

Use the [read-only exporter](../website_deployment/history_export.py) on a disposable migrated copy with a fresh output path. The private manager readers retain local references. The dedicated export selects inbound facts, pseudonymises IDs, preserves unknown customer IDs as null and omits raw notes, contacts, reasons and OMS fields. Keep exports private. Pseudonymisation does not guarantee anonymity.

```python
from pathlib import Path
from website_deployment.history_export import export_inbound

counts = export_inbound(Path("scratch/migrated.sqlite"), Path("scratch/review-v4"))
```

The eight files carry request, outcome, revision, event, segment, workforce and staffing histories. Join through pseudonymous keys. Use recorded time and the event ID or revision for stable ordering. A cancellation is an outcome. Historical records missing an event or customer remain unknown.

## SQLite operations

Ordinary startup initializes an absent database or an empty legacy schema. Demo seeding is explicit and idempotent for the same dates. Set `PRIDELOGIX_DB` before launch to specify the native file. A new installation uses `data/operational/schedule.db`. An existing old default at `data/schedule.db` is retained. If both files exist, select one explicitly. The Compose volume is independent.

| Records | Tables and invariants |
| --- | --- |
| Compatibility | `bookings`, `warehouse`, `schedules` retain the legacy contract. `legacy_schedule_archive` preserves the original projection during migration. |
| Intake and decisions | `manager_requests` has at most one booking link. `manager_decisions` records every review with a reason and timestamp. |
| Day and resources | `manager_days`, `manager_workers`, `manager_docks` identify versioned rosters. `manager_claims` and `manager_claim_workers` tie each interval to a booking and concrete dock and worker IDs. `manager_legacy_locks` retains the original named crew details. |
| Operations and evidence | `manager_events` contains append-only observation and write times. `manager_audit` and `manager_inputs` record the committed revisions and opening inputs. `manager_openings` stores one immutable snapshot per day. `manager_retries` stores the fingerprint and response with each successful write. |

Every connection enables foreign keys. The supported legacy bootstrap reaches SQLite v5. Alembic then checks the v5 baseline and applies the v6 revision inside the startup transaction. The Alembic stamp and SQLite version must agree. Schema changes and validation roll back together when legacy rows fail validation. Original legacy payloads and IDs remain available. Historical actual event times stay unknown. Audit, event and retry records currently have no expiry.

Rehearse with copies. For a populated cutover, resolve the exact native path and stop the app and any other SQLite users. Use a durable backup directory outside Git and temporary storage. Restore the timestamped backup to a disposable path, then check the daily and weekly API views and any protected assignments against the original. The CLI compares the schema, ordered records, foreign keys and database integrity under a read snapshot.

```powershell
$backupFile = python -B -m pridelogix database backup D:\data\schedule.db D:\backups\pridelogix
python -B -m pridelogix database restore $backupFile D:\scratch\verified.sqlite
python -B -m pridelogix database migrate D:\scratch\verified.sqlite D:\scratch\migrated.sqlite
```

After validating the migrated copy, a cutover can stage that copy in the native directory. Existing targets require `--replace-existing` and a new `--safety-backup` path. The safety backup must be restorable before replacement. The staged and target databases are checkpointed with `TRUNCATE` and checked for sidecars before the same-filesystem replacement.

```powershell
python -B -m pridelogix database restore D:\scratch\migrated.sqlite D:\data\schedule.db --replace-existing --safety-backup D:\backups\pridelogix\before-cutover.sqlite
python -B -m pridelogix database rollback D:\backups\pridelogix\before-cutover.sqlite D:\data\schedule.db --replace-existing --safety-backup D:\backups\pridelogix\before-rollback.sqlite
```

Check the expected rows and calendar through two ordinary restarts before resuming manager traffic. A rollback to a populated legacy version needs the matching pre-migration application version. An empty reset of populated native data requires separate authorization for the exact target and the verified durable backup.
