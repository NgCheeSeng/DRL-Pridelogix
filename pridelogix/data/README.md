# PrideLogix History Exchange Guide

**Contract:** `pridelogix.history.1` · **Schema Version:** `1` · **Time Zone:** `Asia/Kuala_Lumpur` (`+08:00`) · **Scope:** Inbound warehouse operations (January 2025 – January 2027)

This guide defines the blank SQLite template (`PrideLogix-history-template.sqlite`) and validation rules for generating the complete 25-month synthetic inbound history.

---

## 1. Quick Commands (Windows PowerShell)

SQLite files are excluded by `.gitignore`. Generate a fresh blank template directly from source, validate any populated file before sharing, and run the real-scenario future-day prediction demo:

```powershell
$py = '.\.venv\Scripts\python.exe'
$out = Join-Path $env:TEMP 'pridelogix-handoff'
New-Item -ItemType Directory -Path $out -Force | Out-Null

# 1. Generate the blank exchange template (zero operational rows + SHA-256)
& $py -B -m pridelogix.backend.history template --out "$out\PrideLogix-history-template.sqlite"

# 2. Optional: generate a developer reference fixture to inspect valid rows
& $py -B -m pridelogix.backend.history fixture --seed 4201 --out "$out\sample-fixture.sqlite"

# 3. Validate a populated exchange file read-only and write coverage + error report
& $py -B -m pridelogix.backend.history validate --source "$out\PrideLogix-history-template.sqlite" --report "$out\validation.json"

# 4. Run the real-scenario future-day staffing prediction demo on any exchange file
& $py -B -m pridelogix.backend.demo_future_prediction --source "$out\sample-fixture.sqlite" --as-of "2026-12-20T16:00:00+08:00" --days 7
```

---

## 2. Timestamp, Unit, and Identity Rules

1. **Timestamps**: Every timestamp MUST be ISO-8601 with explicit offset (prefer `+08:00`, e.g., `2026-12-21T08:00:00+08:00`). Business dates use `YYYY-MM-DD` in `Asia/Kuala_Lumpur`.
2. **Event Time vs. Disclosure Time**: Record **both** when an event happened (`effective_at` / `occurred_at`) and when the warehouse learned it (`recorded_at`). Never backdate `recorded_at` for late disclosures.
3. **Cargo Units**:
   - `loose` cargo MUST use `cartons` (or `NULL` if unknown).
   - `palletised` cargo MUST use `pallets` (or `NULL` if unknown).
   - Contradictory combinations (e.g., `loose` with `pallets`) fail validation with the offending `record_id`.
   - Keep `estimated_quantity` (customer booking declaration) separate from `actual_quantity` (manager count at unloading finish). Never overwrite the booking estimate with the actual count.
4. **Customer Identities**:
   - Assign stable fictional customer IDs (`C001`, `C014`, ...). Never reuse an OMS order reference as a customer ID.
   - Leave `customer_id = NULL` when a booking came from an unfamiliar or ambiguous company name (e.g., `"ABC Trading"` when two companies share that prefix).
   - Record approved spelling variants in `customer_aliases`.
5. **Inbound Scope & Outbound Safety**:
   - The system models inbound containers (`20ft`, `40ft`, `40ft_high_cube`) and lorries (`truck_lorry`).
   - Any legacy `direction = 'outbound'` rows are preserved in the source file and flagged in `validation.json`, but excluded from inbound capacity, queues, and policy inputs during import.
6. **Physical Constraints Validated**:
   - Single unloading bay: no two distinct inbound bookings may overlap during `setup` or `unloading`.
   - Worker exclusivity: no worker ID may appear in two overlapping `crew_intervals`.
   - Concurrent workers per day must not exceed the day's effective staffing cap (`roster_overrides` > `weekly_roster_defaults`).
   - Chronological milestones: `submitted <= decision`, `submitted <= gate <= unloading_finish <= stock_visible` (containers only), `unloading_finish <= empty_collection`, `unloading_finish <= driver_departure` (lorries).
   - Valid unfinished orders carried across shift closing or open at the January 2027 cutoff are allowed and reported under `totals.open_tails`.

---

## 3. Table & Field Dictionary (17 Tables)

| Table | Primary Key | Key Columns & Allowed Values |
| --- | --- | --- |
| `metadata` | `key` | Required keys: `contract` (`pridelogix.history.1`), `schema_version` (`1`), `dataset_id`, `version`, `seed`, `timezone` (`Asia/Kuala_Lumpur`), `synthetic_label` |
| `customers` | `id` | `id`, `display_name`, `created_at`, `segment` (`retail`, `manufacturing`, `wholesale`, `occasional`, `general`), `group_name` (nullable) |
| `customer_aliases` | `id` | `id`, `customer_id` (FK `customers.id`), `alias_name`, `approved` (`0\|1`), `effective_at`, `recorded_at` |
| `customer_preferences` | `(customer_id, revision)` | `customer_id`, `revision` (`>=1`), `effective_at`, `recorded_at`, `preferred_weekday` (`1..6` or NULL), `arrival_preference` (`morning\|afternoon\|not_sure`), `typical_vehicle` (`container\|lorry`), `typical_cargo` (`palletised\|loose`), `lead_days`, `source` |
| `calendar_events` | `id` | `id`, `day`, `kind` (`holiday\|promotion\|closure\|disruption\|bay_outage\|delay`), `label`, `scope` (`warehouse\|customer`), `customer_id` (NULL for warehouse), `demand_factor` (`>=0`), `closed` (`0\|1`, warehouse only), `effective_at`, `recorded_at`, `origin` |
| `weekly_roster_defaults` | `weekday` | `weekday` (`0=Mon..6=Sun`), `headcount` (`0..32`), `shift_start` (`HH:MM`), `shift_end` (`HH:MM`), `closed` (`0\|1`), `updated_at` |
| `roster_overrides` | `day` | `day`, `headcount` (`0..32`; `0` means zero workers available, distinct from no override), `reason`, `effective_at`, `recorded_at`, `origin` |
| `worker_profiles` | `id` | `id` (e.g. `W01`), `display_name`, `qualifications` (JSON array e.g. `["container","lorry","checking","putaway"]`), `active` (`0\|1`), `created_at` |
| `workforce_attendance` | `id` | `id`, `day`, `worker_id` (FK `worker_profiles.id`), `role` (`regular\|reserve`), `status` (`planned\|present\|absent\|offered\|called`), `start_at`, `end_at`, `effective_at`, `recorded_at`, `origin` |
| `reserve_pools` | `week_start` | `week_start` (Monday `YYYY-MM-DD`), `workers` (`0..32`), `effective_at`, `recorded_at`, `origin` |
| `staffing_decisions` | `id` | `id`, `service_day`, `phase` (`COMMIT\|REVISE`), `cap`, `recommended`, `applied`, `committed`, `attending`, `absent`, `offered`, `called`, `final`, `policy`, `reason`, `effective_at`, `recorded_at`, `origin` |
| `requests` | `id` | `id`, `booking_id` (unique nullable), `customer_id` (nullable FK), `client_name`, `reference`, `oms_declared` (`0\|1`), `direction` (`inbound\|outbound`), `submitted_at`, `requested_day`, `eta_minute` (`0..1439`), `arrival_preference`, `vehicle_type` (`container\|lorry`), `vehicle_format` (`20ft\|40ft\|40ft_high_cube\|truck_lorry`), `cargo_type` (`palletised\|loose`), `sku_count`, `mixed_load` (`yes\|no\|unknown`), `special_handling` (`0\|1`), `urgent` (`0\|1`), `estimated_quantity`, `estimated_unit` (`cartons\|pallets`), `recorded_at`, `origin` |
| `request_events` | `id` | `id`, `request_id` (FK), `kind` (`submitted\|confirmed\|postponed\|waitlisted\|rejected\|eta\|rescheduled\|cancelled\|no_show`), `service_day`, `eta_minute`, `reason`, `effective_at`, `recorded_at`, `origin` |
| `arrivals` | `request_id` | `request_id` (FK), `booking_id`, `occurred_at`, `recorded_at`, `origin` |
| `cargo_quantities` | `id` | `id`, `request_id` (FK), `kind` (`estimate\|actual\|correction`), `quantity` (nullable), `unit` (`cartons\|pallets`), `source`, `effective_at`, `recorded_at` |
| `crew_intervals` | `id` | `id`, `request_id` (FK), `booking_id`, `shift_date`, `stage` (`setup\|unloading\|checking\|putaway\|buffer`), `worker_ids` (JSON array; empty allowed only for `buffer`), `bay_id` (`D1` or NULL), `start_at`, `end_at`, `trigger_code`, `effective_at`, `recorded_at`, `origin` |
| `yard_outcomes` | `id` | `id`, `request_id` (FK), `booking_id`, `event` (`unloading_finish\|checking_start\|putaway_finish\|stock_visible\|driver_departure\|container_dropoff\|empty_collection`), `occurred_at`, `recorded_at`, `actual_quantity`, `actual_unit`, `origin` |

---

## 4. Worked Example Day (21 December 2026)

Generated automatically by `pridelogix.backend.history fixture --seed 4201`:

1. **18 Dec 10:00**: `REQ-20261221-EX1` (`C014`, `"ABC Trading Sdn. Bhd."`, `40ft` `loose` container) booked for 21 Dec with `estimated_quantity = 1200 cartons`.
2. **21 Dec 08:00**: Container A arrives (`arrivals`), `W01–W06` start unloading (`crew_intervals` 08:00–12:00). At **08:00**, only the `1,200` carton estimate is known.
3. **21 Dec 08:12**: Worker `W07` absence is disclosed (`workforce_attendance`, `recorded_at = 2026-12-21T08:12:00+08:00`). Invisible to the 08:00 snapshot, visible to subsequent revisions.
4. **21 Dec 12:00**: Container A finishes unloading (`unloading_finish`) with `actual_quantity = 1350 cartons` (`cargo_quantities` kind `actual`, `recorded_at = 2026-12-21T12:00:00+08:00`). Bay buffer runs 12:00–12:30 (`buffer`, `D1`). `W05–W06` check/put away Container A from 12:00–14:00.
5. **21 Dec 12:30**: Container B (`REQ-20261221-EX2`) starts unloading in `D1` with `W01–W04` (12:30–14:00).
6. **21 Dec 14:00**: `W05–W06` finish Container A and join `W01–W04` on Container B (new split interval `14:00–15:30` with `W01–W06`, preserving the first 90 minutes at 4-worker pace).
7. **21 Dec 14:15**: Manager records `stock_visible` on Container A (closes container order without restarting bay buffer).

---

## 5. Full 25-Month Handoff Acceptance Checklist

When the teammate delivers `PrideLogix-history-template.sqlite` covering **January 2025 – January 2027**:

- [ ] `validation.json` reports `"valid": true` and `"errors": []`.
- [ ] `coverage.full_25_month_complete` is `true` (`2025-01` through `2027-01`).
- [ ] SHA-256 digest of the exchange file is recorded before and after import (file stays read-only).
- [ ] Document how the baseline staffing policy and demand were synthesized and label the file synthetic (`metadata.synthetic_label`).
