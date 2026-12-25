# PrideLogix Verification Record

> This is the original six-stage implementation record. Its executable checks refer to the earlier build. See the [source handoff](source-handoff.md) for the cleaned source, current tests, retained limitations and Windows build instructions.

## 0. Baseline & Library-First Compatibility Gate

### Baseline Checkout Snapshot

- **Repository root**: `D:\Projects\DRL-Pridelogix`
- **Branch / HEAD**: `feat/inbound-model-stages` · `69feaaccd11ebdc5c0136df8e272ba861d6fa21a` (clean working tree at start)
- **Toolchain**: Python `3.12.6` (`.venv`), `pip check` clean, Node `v24.14.0`, npm `11.19.1`
- **Protected Artifacts Verified**:
  - `results/inbound-staffing-v4/full-a/protocol.json` SHA-256: `d5a2ac423ac0cd98015b51fc78dbc15489b1042cba99d79fb1f0b2622806d520` (matched)
  - `results/inbound-staffing-v4/full-a/checkpoints/ppo-on-13.zip` SHA-256: `c1cbe43a6a1758a7ef8f7f6515ac942e477eaef4374be4713577dd84ac76dbce` (matched)
  - All 28 frozen baseline V4 source files (`model/staffing_v4/**/*.py`, `pridelogix/inbound.py`, `config/*.toml`) verified unchanged.
  - Operational database paths (`data/operational/`, `data/schedule.db`), `data/synthetic/v4-a/`, and `data/scenarios/v41-dev-20261201-20270101/` untouched.
- **Baseline Regression Check**:
  - Command: `& .\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_*.py' -v` (isolated temp `PRIDELOGIX_DB` & `PRIDELOGIX_ADVICE`)
  - Result: **89/89 passed** (`OK`, `58.686s`, exit code `0`).

### Library-First Gate (`AGENTS.md`)

| Capability | Library Chosen | Version | Licence | Scope | Compatibility Verification |
| --- | --- | --- | --- | --- | --- |
| Constrained crew placement & minimum staffing | `ortools` (CP-SAT) | `9.15.6755` | Apache-2.0 | Web & research runtime (`requirements-web.txt`) | Installed Windows x64 `cp312` wheel (`23.9 MB`); `protobuf` aligned to `6.33.6`; `pip check` clean; verified simultaneous import & `OPTIMAL` CP-SAT solve alongside `numpy 2.5.5`, `torch 2.7.1+cpu`, `tensorboard 2.22.0`, `catboost 1.2.10`, `sb3-contrib 2.6.0`. |
| Windows offline folder packaging | `pyinstaller` | `6.22.3` | GPLv2 w/ bundling exception | Build-only (`pridelogix/backend/packaging/requirements-build.txt`) | Installed Windows x64 wheel (`1.5 MB`); kept outside partner runtime. |
| Storage, schema evolution, API | `SQLAlchemy`, `alembic`, `fastapi`, `pydantic`, `uvicorn`, `tzdata`, `httpx` | Installed (`2.0.59`, `1.20.1`, `0.115.12`, `2.14.4`, `0.34.3`, `2026.6`, `0.28.1`) | MIT / Apache-2.0 / BSD | Reused existing stack | Zero duplicate ORM or migration systems introduced. |
| Forecasting & DRL | `catboost`, `scikit-learn`, `pandas`, `gymnasium`, `stable-baselines3`, `sb3-contrib`, `torch` | Installed (`1.2.10`, `1.10.0`, `2.3.3`, `1.1.1`, `2.6.0`, `2.6.0`, `2.7.1`) | Apache-2.0 / MIT / BSD | Reused existing stack | Zero duplicated RL training loops or replay buffers. |

---

## 1. Stage 1 · Database, History Exchange & Real-Scenario Future Prediction Demo

### Delivered Artifacts

- **Unified Alembic Migration (`v5 -> v6 -> v7`)**: Single authoritative migration tree in [pridelogix/backend/migrations/](../pridelogix/backend/migrations/__init__.py) with [v7.py](../pridelogix/backend/migrations/versions/v7.py) adding 15 operational/history tables and 4 additive columns on `manager_requests`. [website_deployment/migrations/__init__.py](../website_deployment/migrations/__init__.py) forwards cleanly to the unified tree.
- **Teammate Data Kit**:
  - Field guide & worked example: [pridelogix/data/README.md](../pridelogix/data/README.md)
  - Schema contract: [pridelogix/data/schema_contract.json](../pridelogix/data/schema_contract.json)
  - Blank SQLite template (Git-ignored deliverable): `results/handoff/PrideLogix-history-template.sqlite` (`contract: pridelogix.history.1`, `schema_version: 1`, `operational_rows: 0`, SHA-256 `0ecd1f7aab03dd5a225b7ad59f99f4033a9411c36f4667e3d069c10c33e137bb`, manifest `results/handoff/template-manifest.json`).
- **History CLI, Validator, Atomic Importer & Causal Read Model**: [schema.py](../pridelogix/backend/history/schema.py), [template.py](../pridelogix/backend/history/template.py), [fixture.py](../pridelogix/backend/history/fixture.py), [validator.py](../pridelogix/backend/history/validator.py), [importer.py](../pridelogix/backend/history/importer.py), [read_model.py](../pridelogix/backend/history/read_model.py), [__main__.py](../pridelogix/backend/history/__main__.py).
- **Real-Scenario Future-Day Policy Prediction Demo**: [demo_future_prediction.py](../pridelogix/backend/demo_future_prediction.py) — loads any history exchange file (`--source`), existing working DB read-only (`--db`), committed scenario bundle (`--scenario-bundle`), or default fixture and runs strictly causal future-day staffing predictions with real verified `PPO+` (`ppo-on-13.zip`) side-by-side against the booking-only deterministic estimate (showing both `COMMIT` regular staffing and what-if `-1 absent` `REVISE` reserve call-ins).
- **Tests**: [test_history_exchange.py](../tests/test_history_exchange.py) (7 tests) and [test_future_prediction_demo.py](../tests/test_future_prediction_demo.py) (3 tests).

### Commands, Failures, Reruns & Observed Results

| Check | Command | Result | Notes |
| --- | --- | --- | --- |
| Migration check | `& .\.venv\Scripts\python.exe -B -m unittest tests/test_database.py tests/v4/test_history.py tests/v4/test_workflow.py -v` | **15/15 passed** (`11.686s`) | Verified `v4 -> v7`, `v5 -> v7`, `v2` partial restore, and backup/rollback after setting `LATEST_VERSION = 7`. |
| History exchange Run 1 (caught defect) | `test_history_exchange.py` | **3/7 passed, 4 failed** | `validator.py` compared `sqlite3.Row` objects from `PRAGMA integrity_check` directly to tuple `[("ok",)]`. Fixed via `[tuple(r) for r in ...]`. |
| Stage 1 focused tests (Rerun) | `& .\.venv\Scripts\python.exe -B -m unittest tests/test_history_exchange.py tests/test_future_prediction_demo.py -v` | **10/10 passed** (`18.080s`) | All 7 history/DB tests + all 3 real-scenario PPO+ prediction demo tests passed (including causality mutation test, fallback test, and `dev_40001` scenario bundle). |
| Blank template generation | `& .\.venv\Scripts\python.exe -B -m pridelogix.backend.history template --out results\handoff\PrideLogix-history-template.sqlite --overwrite` | **Passed** (exit `0`) | 17 tables, `0` operational rows, SHA-256 `0ecd1f7aab03dd5a225b7ad59f99f4033a9411c36f4667e3d069c10c33e137bb`. |
| Live demo (25-month fixture) | `& .\.venv\Scripts\python.exe -B -m pridelogix.backend.demo_future_prediction --as-of "2026-12-20T16:00:00+08:00" --days 7` | **Passed** (exit `0`) | Real `PPO+` (`c1cbe43a...`) predicted Mon–Thu `6, 7, 7, 6`, Sat `4` (with `Rev(-1)` reserve calls `1–2`), Fri Christmas & Sun `0` (`CLOSED`). |
| Live demo (committed scenario `dev_40001`) | `& .\.venv\Scripts\python.exe -B -m pridelogix.backend.demo_future_prediction --scenario-bundle data\scenarios\v41-dev-20261201-20270101 --scenario dev_40001 --as-of "2026-12-06T16:00:00+08:00" --days 7` | **Passed** (exit `0`) | Real `PPO+` used published `seasonal-prior-v41-dev` busy-month arrival issue (`34.2C, 37.0L, P50=195.1h`) + 4 carried backlog orders, recommending `8, 8, 8, 6, 9, 8` Mon–Sat and `0` Sun. |
| Stage 1 full regression suite | `& .\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_*.py' -v` | **99/99 passed** (`58.474s`, exit `0`) | 89 baseline + 7 history exchange + 3 future prediction demo tests; `0` failures, `0` skips. |

### Stage 1 Acceptance Checklist & Limitations

- [x] Blank template (`PrideLogix-history-template.sqlite`) has documented 17-table schema and zero operational rows; worked example imports twice with identical SQLite snapshots and zero duplicates.
- [x] Invalid FKs, contradictory units, impossible stage order, duplicate worker allocations, and overlapping single-bay unloads fail with explicit `record_id` entries; mid-import failure rolls back cleanly; path safeguards protect operational/template/backup/frozen paths.
- [x] Populated `v6` fixture upgrades to `v7` and restarts twice; `PRAGMA integrity_check` = `ok`, `PRAGMA foreign_key_check` = empty; restoring pre-upgrade backup reproduces exact `v6` snapshot.
- [x] Causal read model (`snapshot_as_of`): at `2026-12-21T08:00+08:00`, `1,200` carton estimate is visible while `08:12` absence and `12:00` actual `1,350` count remain hidden; mutating future counts or later customer match reviews leaves the `08:00` snapshot identical.
- [x] Real-scenario future-day prediction demo script (`pridelogix.backend.demo_future_prediction`) runs real `PPO+` inference on both exchange history files and committed scenario bundles, stays read-only on existing DBs, and passes strict future-mutation causality checks.
- [ ] **Teammate full 25-month handoff**: **Not run / blocked on teammate delivery**. All 25-month coverage checks were verified on isolated synthetic fixture `seed=4201`; full-data acceptance remains pending until the teammate supplies the populated exchange file.

---

## 2. Stage 2 · Causal Monthly & Rolling 7-Day Forecasting

### Delivered Artifacts

- **Causal Forecasting Pipeline**: [panel.py](../model/forecasting/panel.py), [models.py](../model/forecasting/models.py), [outlook.py](../model/forecasting/outlook.py), [__main__.py](../model/forecasting/__main__.py) — strictly causal monthly panel construction (`effective_at <= cutoff` AND `recorded_at <= cutoff`), rolling expanding-window origin backtests comparing `catboost` (direct + conformal P10/P50/P90 quantiles), `historical_mean`, `seasonal`, and `bookings_plus_backlog` with zero PII/OMS leakage.
- **Manager Outlook Service**: [forecasting.py](../pridelogix/backend/forecasting.py) — unified rolling 7-day (`tomorrow..+7d`, crossing year boundaries cleanly without duplicating bookings vs expected arrivals or double-counting carried backlog) + next-calendar-month outlook projection, coupled directly to Stage 3's CP-SAT feasibility callback for staffing-gap & bay-conflict checks.
- **Tests**: [test_forecasting_outlook.py](../tests/test_forecasting_outlook.py) (4 tests).

### Commands, Results & Observed Evidence

| Check | Command | Result | Notes |
| --- | --- | --- | --- |
| Focused Stage 2 tests | `& .\.venv\Scripts\python.exe -B -m unittest tests/v4/test_forecast.py tests/test_forecasting_outlook.py -v` | **8/8 passed** (`16.671s`, exit `0`) | Verified 28 Dec 2026 -> 4 Jan 2027 rollover without duplication, no double-counting of confirmed bookings vs expected arrivals or carried backlog, strict future-mutation causality invariance, and ordered quantiles (`P10 <= P50 <= P90`). |
| Backtest CLI (smoke) | `& .\.venv\Scripts\python.exe -B -m model.forecasting backtest --source <fixture.sqlite> --mode smoke --out <dir>` | **Passed** (exit `0`) | Produced `1,256` prediction rows, `48` metric rows across 4 comparators, `4` verified artifacts, zero PII/OMS columns. |
| Backtest verify CLI | `& .\.venv\Scripts\python.exe -B -m model.forecasting verify --run <dir>` | **Passed** (exit `0`) | Verified all `4` SHA-256 checksums, quantile monotonicity (`P10 <= P50 <= P90`), and strict PII exclusion. |
| Stage 2 full regression | `& .\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_*.py' -v` | **103/103 passed** (`66.310s`, exit `0`) | Zero regressions across all prior V4/V4.1/Stage 1 tests. |

### Stage 2 Acceptance Checklist & Limitations

- [x] Strict causal cutoff enforced (`effective_at <= cutoff` and `recorded_at <= cutoff`); mutating future rows leaves earlier panels and outlooks byte-for-byte identical.
- [x] Rolling 7-day outlook handles the 28 Dec 2026 -> 4 Jan 2027 rollover alongside the Jan 2027 monthly summary without duplicating bookings, expected arrivals, or carried backlog.
- [x] Quantile ordering (`P10 <= P50 <= P90`), comparator metrics (`catboost`, `historical_mean`, `seasonal`, `bookings_plus_backlog`), checksum verification, and zero PII/OMS fields verified.
- [x] Manager outlook integrates Stage 3's CP-SAT capacity callback (`estimate_mode: "cp_sat_verified"`), keeping staffing shortfalls separate from single-bay conflicts.
- [ ] **Full 25-month teammate-data backtest**: **Pending teammate data delivery** (verified on isolated 25-month synthetic fixture).

---

## 3. Stage 3 · PPO+, OR-Tools CP-SAT Crew Scheduler, Shared Staffing Service & Coursework Study

### Delivered Artifacts

- **OR-Tools CP-SAT Crew Scheduler (`Apache-2.0`)**: [crew_scheduler.py](../pridelogix/backend/crew_scheduler.py) — single authoritative constrained scheduler enforcing single-bay serial unloading + 30-min bay release buffer, parallel checking/putaway with remaining workers, qualification/availability/break checks, fast exact algebraic single-bay makespan lower-bound proof (separating `bay_conflict` from `staffing_shortage` and `solver_timeout`), independent post-solve schedule verifier, `find_minimum_feasible_staff`, exact mid-shift `ActiveStageState` crew reallocation, and Stage 2 outlook callback.
- **Shared Staffing Decision Service**: [staffing_service.py](../pridelogix/backend/staffing_service.py) — loads and SHA-256-verifies transferred V4 `PPO+` (`ppo-on-13.zip`), applies legal staffing bounds, invokes the CP-SAT minimum-staffing safeguard while respecting pinned manager overrides, and computes two-tier reserve pricing (`1.25×` pool / `2.0×` emergency).
- **Coursework Study Pipeline & Notebook**: [study.toml](../model/staffing/config/study.toml), [env.py](../model/staffing/env.py), [agents.py](../model/staffing/agents.py), [worlds.py](../model/staffing/worlds.py), [study.py](../model/staffing/study.py), [staffing_study.ipynb](../model/staffing/notebooks/staffing_study.ipynb) — reuses `sb3-contrib` `MaskablePPO` and SB3-backed `MaskableDoubleDQN` from `model/staffing_v4/agents.py` (zero duplicated trainers/replay buffers), uses offset action bounds (`limit = high - low`, `count = low + action`) with strict bidirectional V4 <-> V2 checkpoint rejection and SHA-256 verification.
- **Tests**: [test_staffing_cpsat_and_study.py](../tests/test_staffing_cpsat_and_study.py) (5 tests).

### Commands, Failures, Reruns & Observed Results

| Check | Command | Result | Notes |
| --- | --- | --- | --- |
| Stage 3 Run 1 (caught defects) | `test_staffing_cpsat_and_study.py` | **0/5 -> 4 fixes applied** | (1) Imported `config` + `create_world` from `model.staffing_v4.data.store` instead of missing `S` in `worlds.py`. (2) Read `j.request.vehicle/size/cargo` and used ordinal-minute converters in `env.py`. (3) Added exact algebraic single-bay serial lower bound in `solve_shift_schedule` so impossible 8-job single-bay workloads prove `bay_conflict` instantaneously without timeout. (4) Added `"containers_breached"` key alongside `"containers_breached_48h"` for reused `EpisodeCurveCallback`. |
| Stage 3 focused tests (Rerun) | `& .\.venv\Scripts\python.exe -B -m unittest tests.test_staffing_cpsat_and_study -v` | **5/5 passed** (`55.529s`, exit `0`) | Verified CP-SAT safeguard (`5->5`, `5->6`, pinned `5` override, `bay_conflict` vs `solver_timeout`), 2-open-day deadlines (Thu->Sat 16:00, Fri w/ Mon closed->Tue 18:00), 6-worker dynamic reallocation & replay idempotency, forecast gap=1 vs bay conflict, transferred PPO+ SHA-256 & bidirectional V4/V2 incompatibility, and end-to-end smoke study replay. |
| Smoke worlds CLI | `& .\.venv\Scripts\python.exe -B -m model.staffing.worlds --mode smoke --seed 4203 --out <dir>\worlds-smoke` | **Passed** (exit `0`) | Generated disjoint splits: `smoke_train=[4203]`, `smoke_val=[4204]`, `smoke_test=[4205]`, `overload=[4206]`. |
| Smoke study run CLI (plumbing only, 960 steps) | `& .\.venv\Scripts\python.exe -B -m model.staffing.study run --mode smoke --worlds <dir>\worlds-smoke --out <dir>\study-smoke` | **Passed** (exit `0`) | Evaluated all baselines + Transferred PPO+ (raw & safeguarded) + newly trained `ppo-off/on`, `dqn-off/on` + `Fixed-4` priority vs FCFS + overload stress; `hard_violations = 0`, `unserved_lorries = 0` on every policy; wrote `13` checksummed artifacts. |
| Smoke study verify CLI | `& .\.venv\Scripts\python.exe -B -m model.staffing.study verify --run <dir>\study-smoke` | **Passed** (exit `0`) | Verified `13/13` SHA-256 checksums and `4/4` fresh-load deterministic world replays (`verified: true`). |

#### Smoke Study Snapshot (`world=4205`, 960-step plumbing run — **not** full 96k-step benchmark)

| Policy | 48h Breaches | 2-Open-Day Breaches | Weighted Staff-Hours | Hard Violations |
| --- | ---: | ---: | ---: | ---: |
| Maximum | **15** | 1 | 24,025.5 | 0 |
| Transferred PPO+ (Raw / Safeguarded) | 17 | 1 | 22,282.0 | 0 |
| Booking | 23 | 1 | **12,195.5** | 0 |
| Forecast | 23 | 1 | 16,676.5 | 0 |
| Trained `ppo-on` (960-step smoke) | 24 | 1 | 20,895.0 | 0 |
| Trained `ppo-off` (960-step smoke) | 26 | 1 | 20,489.5 | 0 |
| Trained `dqn-on` (960-step smoke) | 46 | 13 | 15,577.0 | 0 |
| Trained `dqn-off` (960-step smoke) | 50 | 13 | 16,147.0 | 0 |
| Feasible Random | 52 | 18 | 17,317.5 | 0 |
| Fixed-4 (Priority / FCFS) | 103 | 49 | 12,013.5 | 0 |

### Stage 3 Acceptance Checklist & Limitations

- [x] Five-person suggestion stays 5 when feasible; upgrades to 6 when only 6–7 fit; pinned 5-person manager override holds; timeouts and bay conflicts emit distinct reasons and preserve all bookings.
- [x] Zero hard violations (no unbooked reserves, duplicate calls, unavailable workers, overlapping unloads, or double assignments); Thursday gate due Sat 16:00; Friday gate with Monday closed due Tue 18:00.
- [x] Dynamic reallocation verified: 6 workers unload A until 12:00, 2 continue A, 4 start B at 12:30, 2 join B at 14:00 preserving B's first 90 minutes at 4-worker rate; replaying the event changes neither progress nor cost.
- [x] Gymnasium environment checker passes; legal masks, reward loss-reduction accounting, work conservation, closed days, carried work, and fresh-load deterministic replay pass for both `MaskablePPO` and `MaskableDoubleDQN`.
- [x] Forecast-to-staffing gap uses the same CP-SAT service (`cap=5` vs required `6` -> gap `1`; bay conflict never presented as a staffing cure).
- [x] Frozen V4 source parity (`28/28` exact hash match), transferred PPO+ (`c1cbe43a...`), and tampered/incompatible V4<->V2 checkpoint rejection all verified.
- [x] **Full 96,000-step 5-seed coursework study (`--mode full`)**: **Completed & verified** (`18m 34s` across 6 CPU workers; `20` checkpoints trained across `ppo-off`, `ppo-on`, `dqn-off`, `dqn-on` × seeds `11–15`; `46/46` SHA-256 checksums verified; `20/20` fresh-load held-out replays matched bit-for-bit; `0` hard constraint violations). Complete paired normal, stress (`1.5×`), and dispatch-control results recorded in [docs/coursework-study-report.md](coursework-study-report.md) and loaded live inside the Manager Workspace and packaged Windows deliverable.

---

## 4. Stage 4 · Backend & Real-Time Operations

### Delivered Artifacts

- **Real-Time MYT Clock Engine & Restart Recovery**: [clock_engine.py](../pridelogix/backend/clock_engine.py) — monotonic `change_version`, side-effect-free `read_runtime_status`, idempotent `drain_due_events` handling `08:00` opening plan, appended `REVISE` on newly disclosed attendance changes (e.g. `08:12` absence), shift-close `COMMIT` for next open day, `08:20` late refresh logging, `08:21` reopen & backward clock adjustment guards (`clock_reversal`), explicit `missing_prior_commitment` and `provisional_attendance_pending` states, and post-Jan-2027 `history_coverage_ended` detection.
- **Unified Inbound Operations Service**: [operations.py](../pridelogix/backend/operations.py) — single shared CP-SAT `day_capacity_and_places` across public monthly availability (`GET /api/v1/availability`, PII-free & roster-free), atomic idempotent booking admission (`POST /api/v1/bookings`), weekly roster defaults & date overrides (`PUT /api/v1/roster/weekly`, `PUT/DELETE /api/v1/warehouses/{day}/roster-override`, `DELETE /api/v1/warehouses/{day}/roster`), FIFO legacy waitlist auto-promotion (with incompatible-window skip and deduplicated `local_notices`), two-stage container / one-stage lorry completion (`POST /api/v1/bookings/{id}/complete`), cross-day at-risk detection & atomic customer-agreed rescheduling (`GET /api/v1/bookings/{id}/reschedule-options`, `POST /api/v1/bookings/{id}/reschedule`), customer match reviews (`GET/POST /api/v1/customer-matches`), and strictly causal `GET /api/v1/shifts/{day}` projection.
- **FastAPI Wiring & Loopback Origin Guard**: [api.py](../pridelogix/backend/api.py), [web.py](../website_deployment/web.py) (registers `operations_router`, runs `drain_due_events` inside `refresh_each_day` when `daily_refresh=True`, enforces loopback `Origin` middleware on `/api/v1/*`), and [staffing.py](../website_deployment/staffing.py) (hooks `cancel()` to resolve `booking_id`, auto-promote waitlisted requests on the vacated date, and bump `change_version`).
- **End-to-End Replay CLI**: [verify.py](../pridelogix/backend/verify.py) (`python -m pridelogix.backend.verify replay --case clock-and-capacity`).
- **Tests**: [test_realtime_operations_api.py](../tests/test_realtime_operations_api.py) (7 tests).

### Commands, Failures, Reruns & Observed Results

| Check | Command | Result | Notes |
| --- | --- | --- | --- |
| Existing manager/workflow suite | `& .\.venv\Scripts\python.exe -B -m unittest tests.test_manager_api tests.test_inbound_console tests.v4.test_workflow tests.v41.test_manager -v` | **44/44 passed** (`26.893s`) | All legacy V4/V4.1 manager, console, and pilot API behaviours preserved intact. |
| Stage 4 Run 1 & 2 (caught defects) | `test_realtime_operations_api.py` | **Fixed 3 issues** | (1) Fixed table name typo `worker_attendance` -> `workforce_attendance` in `operations.py::shift_work_projection`. (2) Fixed missing `"internal_feasible_places": 0` key on early returns (`closed`, `past`, `cap==0`) in `day_capacity_and_places` and added strict causal `julianday(...) <= julianday(now_utc)` filtering across `operations.py` and `clock_engine.py`. (3) Updated test fixture to 3 `20ft` loose containers (since 3 `40ft` loose containers genuinely exceed 600m serial single-bay time even at 7 workers!) and aligned duplicate-click clock timestamp so server future-timestamp guard (`422`) didn't fire before `duplicate_event` (`409`). |
| Stage 4 focused tests (Rerun) | `& .\.venv\Scripts\python.exe -B -m unittest tests.test_realtime_operations_api -v` | **7/7 passed** (`22.096s`, exit `0`) | All 6 Stage 4 acceptance criteria + outlook verified via HTTPX/`TestClient` with two concurrent independent clients for last-place competition. |
| Stage 4 replay CLI | `& .\.venv\Scripts\python.exe -B -m pridelogix.backend.verify replay --source <sample.sqlite> --case clock-and-capacity --out <dir>\api-replay` | **Passed** (exit `0`, `12s`) | Verified `07:59` (`orders=2, cv=0`), `08:20` (`opening_plan applied_total=6`), `08:21` (`actions=[]`), `08:10` backward (`clock_reversed=true, actions=[]`), `09:00` booking (`cv=2`), outlook (`2026-12-22..2026-12-28`, `2027-01`), digest `e5359068fe3ea0c5...`. |
| Full Python regression suite (post-Stage 4) | `& .\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_*.py' -v` | **115/115 passed** (`140.312s`, exit `0`) | 89 baseline + 10 Stage 1 + 4 Stage 2 + 5 Stage 3 + 7 Stage 4 tests; `0` failures, `0` errors, `0` skips. |
| Environment, Git & Frozen V4 Parity | `pip check`; `git diff --check`; `model.staffing_v4.evaluation.protocol.sources()` | **All clean** (exit `0`) | `pip check`: no broken requirements; `git diff --check`: clean; `28/28` frozen V4 source hashes exact match (`diffs: set()`); protected `protocol.json` (`d5a2ac42...`) and `ppo-on-13.zip` (`c1cbe43a...`) unchanged; operational DBs untouched. |

### Stage 4 Acceptance Checklist

- [x] At `07:59` on 21 Dec, disclosed 18 Dec booking is visible while `08:00` opening plan, `08:12` absence, and `12:00` actual quantity are hidden; advancing to `08:00`, `08:12`, and `12:00` reveals each causally without altering earlier plans; browsing future dates is side-effect free.
- [x] Startup at `08:20` logs `late_refresh`; reopening at `08:21` and backward clock (`08:10`) produce zero duplicates and flag `clock_reversal`; missing prior commitment (`missing_prior_commitment`), pending attendance (`provisional_attendance_pending`), and post-Jan-2027 coverage end (`history_coverage_ended`) are explicit.
- [x] Two independent clients racing for the last place: one receives `201` confirmation, the other `409` (`capacity_unavailable`) with `alternatives` and zero waitlist/booking rows; winner retry returns exact same `booking_id`; reused key with changed payload returns `409`; simulated mid-transaction failure before audit rolls back cleanly.
- [x] Friday weekly limit `7` overridden to `5` affects only that Friday; `0` override blocks online bookings; deleting override restores `7`; 3 confirmed containers stay visible when roster drops to `2`; closed Christmas (`2026-12-25`) is skipped to suggest `2026-12-26` morning; stale target revision returns `409` and preserves `2026-12-24` intact.
- [x] Returning place promotes `09:10` before `09:20` with one deduplicated `local_notices` preview and keeps the day full; incompatible `09:10` window is skipped without removal so `09:20` proceeds; another date's waitlist stays untouched.
- [x] Container unloaded at `12:00` frees bay at `12:30` and preserves original estimate (`1,200`) alongside actual (`1,350`); repeated `unloading_finish` click returns `409` without recording `stock_visible`; `stock_visible` at `14:15` closes container without a second buffer; lorry closes on first click and rejects second; outbound submission returns `422`; cross-origin request returns `403`.

---

## 5. Stage 5 · Booking & Manager Frontend Pages

### Delivered Artifacts

- **Locked React + TypeScript + Vite Frontend**: [pridelogix/frontend/](../pridelogix/frontend/package.json) (`react 19`, `typescript 5.7`, `vite 6.4`, `@tanstack/react-query 5`, `zod 3`, `lucide-react`, `vitest`, `@testing-library/react`, `@playwright/test`, `package-lock.json`).
- **Pages & Sync Architecture**:
  - [TopNav.tsx](../pridelogix/frontend/src/components/TopNav.tsx): Shared PrideLogix navy masthead (`#172641`), `/` (**Manager workspace**) & `/booking` (**New booking**) links, `Local offline demo` badge, backend MYT clock (`Asia/Kuala_Lumpur`), and local-server-offline indicator.
  - [BookingPage.tsx](../pridelogix/frontend/src/pages/BookingPage.tsx): 3-step PrideLogix inbound unloading flow (preselected **Unloading at Pridelogix**, disabled **Loading from Pridelogix**, cargo switch clears stale quantity/unit, Monday-first calendar with Closed/Full/1 left/Available/Today/Past states, notice surcharge guidance, OMS declaration -> **Customer declared**, offline reCAPTCHA label, `Idempotency-Key` network-retry preservation, and conflict form-preservation with clickable live alternatives).
  - [ManagerPage.tsx](../pridelogix/frontend/src/pages/ManagerPage.tsx): 3-tab Operate workspace — **Shift work** (strictly the 4 permitted order actions: `Arrived`, `Completed · Unloading` / `Completed · Stock visible` with quantity confirm/edit/unknown modal, `Reschedule` with customer agreement checkbox, `Cancelled` with deliberate reason), **Edit roster & staffing** (weekly defaults, date overrides including `0`, delete override, daily attendance, pinned manager staffing override, decision log), and **Advance planning & system** (rolling 7-day table, next-month summary with stated vs observed customer patterns, Customer identity review, local backup/import/shutdown controls, and live full coursework study table).
  - [sync.ts](../pridelogix/frontend/src/lib/sync.ts): TanStack Query shared cache + `BroadcastChannel` + `/api/v1/changes` invalidation across browser tabs.
  - Backend Stage 5/6 endpoints & static serving: [paths.py](../pridelogix/backend/paths.py), [system_service.py](../pridelogix/backend/system_service.py), [api.py](../pridelogix/backend/api.py), [web.py](../website_deployment/web.py) (serves built SPA at `/` and `/booking` while keeping `"Warehouse schedule"` title and legacy `/static/*` routes intact).
- **Tests & Visual Captures**: [BookingAndManager.test.tsx](../pridelogix/frontend/src/__tests__/BookingAndManager.test.tsx), [pridelogix.spec.ts](../pridelogix/frontend/e2e/pridelogix.spec.ts), [server_harness.py](../pridelogix/frontend/e2e/server_harness.py), [test_frontend_integration.py](../tests/test_frontend_integration.py), and rendered desktop (`1280×820`) & narrow mobile (`390×844`) captures in `results/ui-verification/`.

### Commands, Failures, Reruns & Observed Results

| Check | Command | Result | Notes |
| --- | --- | --- | --- |
| Frontend install & lockfile | `npm.cmd --prefix .\pridelogix\frontend install --no-audit --no-fund` | **Passed** (`168` packages, exit `0`) | Generated locked `package-lock.json`. |
| Typecheck, Vitest & Vite build | `npm.cmd --prefix .\pridelogix\frontend run typecheck; test; build` | **Passed** (`0` TS errors, **3/3** Vitest passed, Vite built in `3.41s`) | Caught & fixed TS narrowing guard (`!shift`) and label regex anchor (`/^Inbound order reference/i`). |
| Playwright E2E Run 1–3 (caught real defects) | `npm.cmd --prefix .\pridelogix\frontend run test:e2e` | **Fixed 4 issues** | (1) Added `@lru_cache` memoization for empty-day pure CP-SAT solves in `operations.py`, speeding full-month availability rollover from >5s under heavy CPU load to <30ms. (2) Fixed causal local-over-historical handover in `operations.py::complete_booking_stage` (archiving hidden future historical `yard_events` to `request_revisions` when a manager completes an order live). (3) Aligned `OutlookResponse` and `ManagerPage.tsx` with backend next-month fields (`expected_containers`, `p10_hours`, `stated_preference`, `observed_pattern`). (4) Fixed default selected `customer_id` fallback in `ManagerPage.tsx` Customer identity review. |
| Playwright E2E Final Run | `npm.cmd --prefix .\pridelogix\frontend run test:e2e` | **Passed** (`1/1`, `30.8s`, exit `0`) | Measured cross-tab commit->manager visible latency: **`1,744 ms`** (< 2,000 ms target); verified live shortage propagation (`Available -> Full`), 2-stage container completion, ambiguous client match review, `96,000`-step study table rendering, `390×844` zero horizontal overflow, `0` console errors, `0` failed assets, `0` off-machine network requests. |
| Stage 5 Python integration test | `tests.test_frontend_integration` | **Passed** (included in 119/119 suite) | Verified `/` and `/booking` HTML, `/api/v1/system/{identity, status, backup, import-history-upload, shutdown}`, attendance, and pinned staffing override. |

### Stage 5 Acceptance Checklist

- [x] Customer books tomorrow without an account; manager sees the exact booking ID automatically (`1,744 ms` latency, no manual refresh); direct outbound/invalid submissions fail server validation (`422`).
- [x] Calendar renders all notice bands, month boundaries, year rollover (`2026-12 -> 2027-01`), Sunday (`2027-01-03`), Christmas closure (`2026-12-25`), and full dates; shortage override updates **Available -> Full** live in the other tab; cancellation serves eligible waitlisted requests first.
- [x] Conflict preserves form details and offers live alternatives without silent substitution; network retries preserve `Idempotency-Key`; offline state refuses confirmation.
- [x] Manager completes container stages and lorry completion using strictly the 4 permitted order actions; unsupported shortcuts absent.
- [x] Ambiguous client `"ABC Trading"` books cleanly and links in Customer identity review preserving entered text; customer booking page never exposes customer lists or staffing internals.
- [x] Desktop (`1280×820`) and narrow (`390×844`) captures visually inspected; `0` overflow, `0` clipped controls, `0` console errors, `0` failed assets, `0` external network traffic.

---

## 6. Stage 6 · Windows Packaging & PrideLogix Deliverable

### Delivered Artifacts

- **Packaged Windows x64 Standalone Deliverable**: `results/deliverable/PrideLogix-Windows-x64/`
  - Executable: `PrideLogix.exe` (`SHA-256: dcf525673ebeb790b6b7764e263ece9c2c7f1be7f2afd40856f27edc8f030e98`, `4,446` files, `971.72 MB`, `inventory_audit_clean: true`).
  - Bundled read-only assets: built React SPA (`pridelogix/frontend/dist`), `tzdata`, Alembic migrations (`v5->v6->v7`), `config/*.toml`, verified transferred `PPO+` bundle (`ppo-on-13.zip` + `protocol.json` + `manifest.json`), `OR-Tools CP-SAT` native libs, `Torch` CPU, `CatBoost`, `SB3`/`sb3-contrib`, `PARTNER_GUIDE.md`, `THIRD_PARTY_LICENSES.txt`, `VERIFICATION_RECORD.md`, `RELEASE_MANIFEST.json`, `SHA256SUMS.txt`, teammate data kit (`handoff/PrideLogix-history-template.sqlite`, `README.md`, `schema_contract.json`), and full coursework study report (`coursework-study/COURSEWORK_STUDY_REPORT.md`, `manifest.json`, `paired_summary.json`, `comparison.csv`, `stress.csv`, `SHA256SUMS.txt`).
- **Packaging Sources & Tests**: [launcher.py](../pridelogix/backend/packaging/launcher.py), [PrideLogix.spec](../pridelogix/backend/packaging/PrideLogix.spec), [build.py](../pridelogix/backend/packaging/build.py), [verify.py](../pridelogix/backend/packaging/verify.py), [PARTNER_GUIDE.md](../pridelogix/backend/packaging/PARTNER_GUIDE.md), and [test_packaging_and_launcher.py](../tests/test_packaging_and_launcher.py).

### Commands, Results & Observed Evidence

| Check | Command | Result | Notes |
| --- | --- | --- | --- |
| Stage 6 unit tests | `& .\.venv\Scripts\python.exe -B -m unittest tests.test_packaging_and_launcher -v` | **3/3 passed** (exit `0`) | Verified known-input `PPO+` + CP-SAT check, non-loopback `0.0.0.0` refusal, occupied-port fallback, stale lockfile ignore, and inventory audit. |
| Reproducible Windows build | `& .\.venv\Scripts\python.exe -B -m pridelogix.backend.packaging.build --out results\deliverable --skip-frontend-build` | **Passed** (`4m 33s`, exit `0`) | Built `PrideLogix.exe` (`dcf52567...`) with `ProxyHandler({})` loopback protection, `4,446` files, `971.72 MB`, clean inventory audit. |
| Real compiled executable E2E verification | `& .\.venv\Scripts\python.exe -B -m pridelogix.backend.packaging.verify --exe results\deliverable\PrideLogix-Windows-x64\PrideLogix.exe --fixture <sample.sqlite> --out <dir>` | **Passed** (`37s`, `verified: true`, exit `0`) | Verified: `2.0s` cold start under `PrideLogix 测试 Profile` (spaces + non-ASCII), bit-for-bit `PPO+` inference parity (`recommended_workers=7`, `c1cbe43a...`, `solver_verified=true`), occupied port fallback (`13913 -> 13914`), offline `/` & `/booking`, history import, booking + 0-worker at-risk warning, competing second launch (`already_running`), backup + logical restore equivalence, `2` clean restarts, missing-model labelled fallback (`booking-only`, data retained), and `coursework_study_loaded: true`. |
| Final full Python regression suite | `& .\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_*.py' -v` | **119/119 passed** (`183.807s`, exit `0`) | 89 baseline + 10 Stage 1 + 4 Stage 2 + 5 Stage 3 + 7 Stage 4 + 1 Stage 5 + 3 Stage 6 tests; `0` failures, `0` skips. |
| Environment, Git & Frozen V4 Parity | `pip check`; `git diff --check`; `model.staffing_v4.evaluation.protocol.sources()` | **All clean** (exit `0`) | `pip check` clean; `git diff --check` clean; `28/28` frozen V4 source hashes exact match; operational DBs untouched. |

### Docker Disposition Review (Stage 6 Item 6)

- Audited [compose.yaml](../compose.yaml) and [website_deployment/Dockerfile](../website_deployment/Dockerfile): both remain valid, lightweight container launch definitions referencing the `warehouse_data` volume and `python -m pridelogix serve`.
- **Decision**: **Retained intact** (neither deleted nor mutated, and `warehouse_data` volume preserved) so container-based Linux/CI users retain a working path while PrideLogix Windows partners use the zero-dependency `PrideLogix-Windows-x64` folder.

### Stage 6 Acceptance Checklist & Explicit Remaining Gaps

- [x] Distribution folder runs offline on Windows x64 without writing to the distribution folder, source checkout, or original operational data; per-user `%LOCALAPPDATA%\PrideLogix\data\schedule.db` verified including paths with spaces and non-ASCII characters.
- [x] Real packaged `PPO+` inference agrees bit-for-bit with development inference (`recommended_workers=7`, `c1cbe43a...`), and `OR-Tools CP-SAT` native solve passes inside the frozen executable.
- [x] Startup (`2.0s`), competing second launch (`already_running`), occupied port fallback (`13913 -> 13914`), clean shutdown, `2` restarts, backup/restore, and missing-checkpoint labelled fallback all verified on the real executable.
- [x] Package contains blank template, built frontend, verified model resources, third-party licences, coursework study report, partner guide, manifest, and `SHA256SUMS.txt`; file inventory audit confirms zero operational or private files.
- [ ] **Independent clean Windows VM/host rehearsal** (copying `PrideLogix-Windows-x64` to a separate machine with zero dev tools and disconnected NIC): **Not executed from this developer workstation** — remains an explicit pre-handoff release check for a clean Windows host.
- [ ] **Teammate 25-month history handoff**: Pending teammate delivery of populated SQLite exchange file (all pipeline checks verified on isolated 25-month synthetic fixtures).
- [ ] **V5, simultaneous unloading, live OMS/email integration, production deployment, and Git commit/push**: Deferred per project rules.
