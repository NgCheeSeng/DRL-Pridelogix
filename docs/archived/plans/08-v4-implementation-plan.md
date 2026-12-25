# PrideLogix V4 implementation plan

Help the warehouse manager decide how many workers to commit at the previous operating day's close and how many reserves to call at 08:00. Protect the 48-hour container deadline first. When service is equal, balance paid labour against every minute a lorry driver spends waiting for unloading to finish.

**Implementation completed and verified.** This handoff records the original design and pre-upgrade baseline. See the [actual experiments](05-training-and-verification.md) and [verification record](../docs/v4-verification.md) for results, limitations and recovery instructions. Historical commands below apply to the restored snapshot.

**Reading guide.** Start with the handoff prompt and Saturday walkthrough below. Sections 2–4 cover the repository and schema. Sections 5–8 define the data, forecast, warehouse and reward contracts. Sections 9–11 give the experiment, tests and PowerShell runbook.

## 1. Handoff and scope

### Prompt for the implementation session

> Implement this document from the repository root. Read `AGENTS.md` and inspect the actual worktree first. Start with the archive and baseline checks in section 3. Preserve user work and all operational databases. Complete the V4 stages in order, run their acceptance tests, train and verify the corrected policies, and report the exact commands, results, limitations and artifact locations. Keep V5 deferred. Make no production cutover, external upload, Git commit or push as part of this handoff.

**In scope.** Retire V3 and older research code after external archival. Persist 24-month synthetic datasets as SQLite databases with CSV exports. Forecast customer requests and actual arrivals separately. Implement two daily staffing decisions, attendance disruptions, limited reserves, revised rewards, paired experiments, a local manager workflow and a reproducible weekly replay.

**Deferred.** V5, simultaneous unloading, splitting workers between bays, forklift concurrency, discretionary interruptions, outbound optimisation and production deployment. Three container parking spaces are available. Only one inbound job can receive service at any instant. Keep existing unrelated web functions working.

**How to read the plan.** The operating choices in sections 5–8 reflect the team's decisions. Numerical inputs are synthetic research assumptions until the warehouse validates them. Directory names, schema extensions, training budgets, scenario timing details and reward scaling below are proposed implementation defaults. Record deviations and their reason in the new run protocol.

### What a manager should see

| Time in Malaysia | What is known | Decision or outcome |
|---|---|---|
| Saturday 16:00 | Monday's cap is eight. Bookings, open work and the latest issued monthly forecast are visible. | Recommend six regular workers for Monday. Record the manager's commitment separately. |
| Monday 08:00 | Two of the six are absent. Three reserves are available. New bookings and gate events have been recorded. | Four regular workers attend. The agent can add zero to three reserves. It selects two. |
| Monday 08:00–18:00 | Six workers share one job at a time. A lorry arrives at 09:07 and finishes unloading at 10:12. | The driver accumulates 65 minutes. Checking and put-away can continue after departure. |
| Monday 18:00 | The shift used 40 regular and 20 reserve hours. | Record 60 actual staff-hours, 65 weighted labour hours and 455 cost units at the primary weight if this is the only lorry. Carry unfinished work into Tuesday's decision. |

### Starting point to verify

- The current [research index](README.md) and [initial experiment report](05-training-and-verification.md) describe `inbound-staffing-v4`. Preserve `model/results/training/inbound-staffing-v4/full-20261220/`, including all 20 checkpoints, TensorBoard data, protocol, manifest, reports and checksums. Its figures are historical and provisional.
- The earlier recorded run passed 103 tests. Its verifier checked 59 file digests and replayed the selected forecast-enabled PPO and Double DQN against breach and staff-hour totals. Recheck before changes. These checks do not establish forecast causality or full trace equivalence.
- The old notebook loads `container-dispatch-v3`. The replay builder imports V3 and earlier scheduling code. The V3 full run contains `containers.csv` with 1,299 rows, including 652 held-out records. No distinct V3.1 profile was identified. Include any such local variants found during inventory.
- The V4 runner currently regenerates history in memory. A SQLite writer exists, but the normal training path does not call it. The current reports cannot reconstruct the full ledger by themselves.
- SQLite schema version 5 already exists. Its version is independent of the research model version. The initial V4 environment takes one action at shift opening. Its forecast uses sampled future work and its episode filter consults eventual arrivals. Address both before trusting any new benchmark.

## 2. Target repository layout

Keep one active implementation of each rule. Retain `model.staffing_v4` as the public research package to limit import churn. Organise its internals by function. Do not create empty packages for future work.

```text
DRL-Pridelogix/
├── AGENTS.md
├── README.md
├── requirements.txt, requirements-dev.txt, requirements-web.txt
├── compose.yaml
├── config/
│   ├── warehouse.toml       # clock, capacity, priorities, stage durations
│   ├── synthetic.toml       # customer mix, event distributions, seeds
│   ├── forecasting.toml     # monthly targets, features, validation
│   └── training.toml        # agent, cost, experiment and run settings
├── data/                    # private, ignored
│   ├── operational/schedule.db
│   ├── synthetic/<dataset-id>/<split>/seed_<seed>/
│   │   ├── warehouse.db
│   │   ├── customers.csv, requests.csv, request_events.csv
│   │   ├── arrivals.csv, workforce.csv, simulator_truth.csv
│   │   └── manifest.json
│   └── backups/
├── pridelogix/              # shared domain, manager types, resources, CLI
├── website_deployment/
│   ├── database.py, store.py, history_export.py
│   ├── migrations/         # Alembic revisions after the current schema
│   ├── manager_api.py, manager_service.py, manager_dispatch.py
│   ├── static/             # existing manager workspace and structured forms
│   └── web.py, Dockerfile
├── model/staffing_v4/
│   ├── config.py, experiment.py
│   ├── data/               # generator, SQLite dataset I/O, CSV and manifests
│   ├── forecasting/        # time cutoffs, two targets, estimators, reports
│   ├── simulation/         # clock, workload, yard, dispatch, service state
│   ├── env.py              # Gymnasium phases, observations, masks and rewards
│   ├── agents.py, baselines.py
│   └── evaluation/         # audit, metrics, replay, reporting and verification
├── notebooks/
│   ├── 01_synthetic_data.ipynb
│   ├── 02_warehouse_simulation.ipynb
│   ├── 03_monthly_forecasting.ipynb
│   ├── 04_drl_training.ipynb
│   └── 05_policy_comparison.ipynb
├── results/inbound-staffing-v4/<run-id>/     # ignored, immutable after verification
├── tests/                   # retain manager and database coverage
│   └── v4/                  # data, forecasting, simulation, policy, replay, integration
├── docs/
└── plans/                   # this handoff, current V4 guides and decision log
```

Use Python 3.12 `tomllib` and validated configuration models. Keep `data/`, generated `results/`, local secrets and model binaries out of Git. Update ignore rules for new output paths before generating data. Check that source, examples and configuration templates are still visible to Git. Include `__init__.py` where needed for imports and `unittest discover`. Keep all five notebooks thin. They call the same package functions as the CLI and default to reading a specified saved run. Training requires an explicit mode.

| Current responsibility | Migration |
|---|---|
| `synthetic_history.py` and the history writer | Move into `data/`. Separate exogenous inputs, hidden outcomes and observed events. |
| `forecast.py` | Split panel construction, fitting, scoring and reporting under `forecasting/`. |
| `simulator.py`, `dispatch.py` and workload helpers | Move into `simulation/`. Both heuristics and DRL use the same clock and dispatch implementation. |
| `env.py`, `agents.py`, `baselines.py` | Preserve public entry points. Replace the single-decision contract and magic observation indices. |
| `audit.py`, `reporting.py` and evaluation logic in `experiment.py` | Move into `evaluation/`. Keep `python -m model.staffing_v4.experiment` as the runner. |
| Root and model READMEs, numbered plans, tests and notebook imports | Point to the new locations. Keep a labelled snapshot of the old V4 documentation beside its archived run. |

Keep existing shared modules, tests and deployment files omitted from the diagram unless the dependency audit proves they belong exclusively to retired research. Preserve package import paths needed to load the historical V4 run in its archived environment. Give new data, observations, actions, rewards and checkpoints distinct contract IDs.

## 3. Stage 0 — Verify and retire the legacy research code

### Inventory and recovery

1. Record the repository root, branch, HEAD, tracked changes, untracked files, relevant ignored results and checkpoints, installed versions and test logs. Read all three requirements files and the current library policy. Check whether another session changed a candidate file before moving it.
2. Run the existing suite and V4 verifier from section 11. Inventory dependencies in imports, notebooks, CLI entry points, packaging, Docker, docs, tests and `container-replay/build.py`. Save a per-file classification of retain, migrate, archive or unrelated. Preserve mixed-purpose tests by splitting out their active assertions first.
3. Create a **new private directory outside the checkout**, for example `D:\Projects\DRL-Pridelogix-archives\<UTC>-<short-head>\`. Resolve and check paths. Leave any existing `DRL-Pridelogix-legacy` sibling untouched. If the destination is unavailable, keep removal pending and continue independent work. Never substitute a Git-only backup for untracked or ignored files.
4. Copy the V0–V3 research sources, tests, configs, complete old plan trees, notebooks, standalone replay and builder, source assets, datasets, results, model weights, manifests and reproduction commands. Include a separate snapshot of the original V4 source and evidence before refactoring. Keep user data, credentials, live databases, environment folders and caches out of the research archive.
5. Write relative paths, byte counts and SHA-256 digests into an archive manifest. Check **every** copied file against its source. Restore into an empty scratch directory, verify hashes again, open the archived training data and reproduce the saved V3 and V4 verification there. Record missing artifacts explicitly. Keep the old files in place if recovery fails.
6. Migrate active references, then remove only verified, inventoried legacy files from the active tree. Candidate groups include the standalone `model/container_*.py` modules, earlier `dispatch*`, `manpower*`, `scheduling*`, `study_train.py`, original simulation and learning scripts, superseded notebooks, results and the V3 replay. These are review groups, never deletion globs. Keep `pridelogix/scheduler.py`, resource helpers and manager modules that the application still imports.
7. Verify the app and V4 in a clean copy without the archive on the import path. Retain a mapping of old tests to archived, migrated and newly added tests. A lower test count requires an explanation. No stale V3 imports, notebook cells or broken links may remain in active instructions.

**Acceptance.** A teammate can restore the old studies separately and can run the current application and V4 without them. Git-ignored run directories and private SQLite files cannot be the only copy of irreplaceable evidence.

### Library-first gate

Before substantial new infrastructure, follow [AGENTS.md](../AGENTS.md). Record the existing option and one or two maintained alternatives, license, Python 3.12 support, footprint, contract fit and choice. Verify these against the versions actually installed. Keep training dependencies outside the web image.

Reuse Gymnasium, SB3, sb3-contrib, the existing masked Double DQN adapter, CatBoost, scikit-learn, NumPy, FastAPI, Pydantic and the current test stack. Evaluate SQLAlchemy 2 and Alembic for schema changes. Use the existing SQLite backup path. Keep custom code limited to warehouse physics, time-aware inputs, domain scoring, adapters and small academic baselines. Avoid duplicate trainers, replay buffers, hand-built migration ladders and new scheduling solvers.

## 4. Stage 1 — Storage, schema and data collection

### Separate three kinds of data

| Store | Owns | Access rule |
|---|---|---|
| Operational SQLite | Manager-entered requests, bookings, outcomes, shifts and actual events | Only the manager service writes here. Training uses synthetic data by default. |
| Frozen synthetic SQLite per scenario | Exogenous request and gate histories, workforce supply and hidden simulation draws | Generate once. Open read-only for every policy. Derive CSV exports from this database. |
| Results per experiment | Forecast snapshots, policy decisions, service events, metrics, models and replay | Write to a new run directory. Never attach policy-specific outcomes to the common input dataset. |

The current native path is an explicit `create_app(db=...)` argument, then `PRIDELOGIX_DB`, then `data/schedule.db` relative to launch. For new installations use `data/operational/schedule.db`. Resolve both paths before creating a file. Keep using an existing old default until an explicit, backed-up migration. If both exist, require an explicit path. Preserve the Docker volume `warehouse_data` at `/var/lib/pridelogix/schedule.db`. The new path must never silently create an empty replacement.

### Schema contract

Use stable text IDs, ISO calendar dates and timezone-aware event timestamps. Store instants consistently in UTC and convert to `Asia/Kuala_Lumpur` for shift and month boundaries. Normalise old offset timestamps before comparing. Preserve both when an event happened and when the system first knew it. Use foreign keys, non-negative count checks, unique natural event keys and indexed cutoff queries. Use named SQLAlchemy mappings for new persistence.

**Operational database.** Retain existing tables and constraints. Add append-only history through reviewed migrations. The columns below are the minimum logical contract. Reuse an existing field when it has the same meaning.

| Table | Key fields and behaviour |
|---|---|
| `customers` | `id` PK, creation time, segment, metadata. Stable pseudonymous customer ID. Keep unknown historical identities null on requests. Never infer identity from an OMS reference. |
| `manager_requests` | `id` PK, `customer_id` nullable FK, original `requested_day`, `created_at`, direction, vehicle type and format, cargo, quantity and unit, urgency, preference, reference, current state, revision, booking FK. Keep the original request even if refused. |
| `manager_request_outcomes` and `bookings` | Link by request and booking. Append confirmation, postponement, waitlist, rejection and cancellation with target date, reason, event time and recorded time. Preserve the old status constraints. Use outcomes to reconstruct the effective state, including cancellations. |
| `request_revisions` (new) | PK `(request_id, revision)`, event kind, changed fields or full versioned snapshot, `effective_at`, `recorded_at`. Capture original submission, confirmed date, ETA changes, release and edits. Index `(request_id, recorded_at, revision)`. |
| `manager_events` and `yard_events` | Keep existing arrival, assign, start and complete events. Record drop-off, unloading finish, checking start, put-away finish, stock visible, driver departure and empty collection separately. Preserve `occurred_at` and `written_at`. Stock visibility requires its own event. |
| `service_segments` (new) | PK `(booking_id, segment_no)`, shift date, stage, start and end timestamps, actual worker count, recorded time. Split at close without creating a second booking or overwriting the original start. |
| `shift_workforce` | Daily summary of available, recommended and actual workers and policy source. Preserve earlier recommendations in the decision log below. Never copy the planned roster into actual attendance before check-in. |
| `staffing_decisions` (new) | PK `(service_day, phase, revision)`, decision cutoff, recorded time, cap, recommendation, manager-approved count, commitment, attendance, absences, reserves offered and called, final headcount, forecast ID, input digest, policy/version, override reason. Future fields remain null until disclosed. |
| `forecast_issues` and `forecast_values` (new) | Issue ID, target month, cutoff, model/version, source digest. Child key `(issue_id, target, scope, entity_key)` for customer or warehouse. Store probability, expected counts, quantities by unit and workload intervals. One immutable issue per published version. |

Preserve `manager_days`, rosters, audit, retry keys, input history, claims and crew plans. Daily resource claims are limited to one day. Use service segments to link actual cross-day work. Keep original request and booking IDs. Enforce one active booking per vehicle request and uniqueness of retries. Store late corrections as linked revisions with a new recording time. Never rewrite an old decision snapshot.

**Synthetic dataset.** Use the same public request and event meanings. A separate research schema may use the following tables and read-only projections. Keep it outside the operational schema validator.

| Table | Minimum fields |
|---|---|
| `dataset_meta` | Dataset ID, schema and generator versions, split, seed, regime, calendar bounds, configuration digest and RNG stream map. |
| `customers`, `requests` | Customer creation time, one request ID per vehicle, submission, requested service date, original booking fields, quantity and unit. |
| `request_events`, `arrivals` | Event ID, request FK, event kind, service date or ETA, outcome, effective and recorded timestamps. Physical gate time is a separate event with its own disclosure time. |
| `workforce` | Service date PK, published cap and publication time, attendance disruption, potential absences, reserve draw and morning disclosure time. Expose only fields known at a decision. |
| `simulator_truth` | Request FK, sampled stage minutes at four workers, collection lag and hidden generation variables. Only the simulator and retrospective auditor read these fields. |

Use normalised CSV tables in each result directory for `decision_log`, `service_events`, `vehicle_outcomes` and `cost_ledger`. Key every row by run, split, world, policy, forecast condition and a stable local event ID. Include the training seed for model results. Keep generated inputs and policy consequences distinguishable.

### Key constraints and disclosures

- Index request and staffing history by entity, recording time and revision. Use a unique ID for each recorded event. Retain an explicit unit of cartons or pallets with each quantity. Never add carton and pallet units into one volume total.
- A confirmation time and a future service date are separate fields. Keep the original requested date unchanged. Order records with equal timestamps by a stable sequence. Store the issue time and recording time of an ETA update separately from the ETA itself.
- Only facts that the manager can see may enter observations. The simulator owns the hidden workload and future event queue. The auditor may join those records after replay. Do not export contact names, phone numbers, emails or unredacted OMS references to research files.

### Migration and manager workflow

1. Detect empty, pre-v5, v5 and already-upgraded files. Use the existing bootstrap or staged migration to reach v5. Validate its schema before stamping a v5 Alembic baseline. Use reviewed forward revisions with SQLite batch support for subsequent changes. Update the exact table allowlist, version checks, backup, restore and snapshot logic together, including Alembic metadata. Reject unknown newer schemas.
2. Test on disposable copies only. Make a WAL-consistent SQLite backup, restore to a second path, compare canonical data and IDs, run integrity and foreign-key checks and prove rollback. A populated operational cutover is outside this task. No reset, reseed, destructive migration or replacement of a live database.
3. Extend `/api/v1/requests` and the existing structured intake form with separate customer and OMS fields. Preserve customers without an ID as unknown. Keep request history for waitlisted, rejected and cancelled vehicles. Exclude outbound activity from V4 features and scores.
4. Add `POST /api/v1/bookings/{id}/yard-events`, `GET /api/v1/forecasts/{month}` and `GET/POST /api/v1/warehouses/{day}/staffing-decisions`. Reuse the existing roster, ETA, arrival and decision routes. Write with idempotency keys, expected revisions, an audit entry and one transaction. A stale revision returns a conflict. A read-only session cannot write.
5. Show the manager both monthly targets, closing commitment, morning attendance, reserve options, final recommendation, reason and override history. Provide structured event controls for actual driver departure, stock visibility and pickup. Keep recommendations advisory. The web process reads a versioned local forecast or recommendation artifact and checks its input digest and cutoff. Mark missing or stale output clearly. Offer the booking-only rule as a labelled fallback. Never run training in an HTTP request or activate a model automatically.

**Acceptance.** Demonstrate two orders for one customer, an anonymous legacy row, a postponed vehicle, a cancellation, a cross-day container and a lorry departing before stock visibility. Repeating the same write has no additional effect. The database and CSV exports preserve the original sequence of events.

## 5. Stage 2 — Freeze reproducible synthetic histories

Generate January 2025 through December 2026 for each scenario. Use 2025 for history and 2026 for scored operations. Include timed advance bookings before the first date and enough calendar information after the last date to resolve outstanding work. Do not move a delayed arrival back into December to force it into the sample.

- Start with the existing 24 recurring customers plus four later entrants. Keep variation in customer frequency, seasonality, quiet and peak months, size, urgency, lead time, multiple vehicles, postponements, cancellations and late arrivals. Use primarily loose containers and palletised lorries. Version all distributions and record realised distributions. Do not tune demand to favour any policy.
- Save all incoming requests before capacity filtering. Keep one request per vehicle. Normally confirm at most three containers and five lorries per service date. A rejected or waiting request remains part of demand. A cancellation releases future booked capacity only once known. Late vehicles may make actual arrivals exceed a booking cap.
- Generate an auditable sequence of submission, confirmation, revised ETA, postponement, cancellation and gate events. Preserve the date each change became known. Include multi-day customs delays as explicit stress cases. Keep unconfirmed requests distinct from vehicles still in transit.
- Use `numpy.random.default_rng` with stable, separately seeded streams for customer behaviour, booking changes, arrivals, workload, collection delays, published capacity, disruptions and reserve supply. Key job draws by stable ID and workforce draws by date. A different policy or random action must never change the input stream.
- Generate and freeze daily manager limits before closing decisions. Treat lower published limits as planned availability. Apply surprise absences once at opening. Use the same potential absence and reserve draws for all policies, capped by each policy's choices.
- For each split and seed, write a new SQLite file in a staging location, validate it, then export stable UTF-8 CSVs sorted by primary key. Include a separate, clearly marked simulation-only truth export. Keep future, private and hidden columns outside the policy feature interface. Never give a policy unrestricted database access.
- Record generator revision, library versions, seed, configuration, row counts, timestamp bounds, schema, file digests and a canonical digest of ordered records in `manifest.json`. Reject overwrite, duplicate IDs, changed schemas, overlapping split seeds, incomplete exports and checksum failures. Run comparisons from the frozen SQLite records. Use CSV for inspection and reconciliation.

**Acceptance.** Two independent builds with one seed yield the same canonical records, CSVs and workloads. Query-to-CSV counts match for every table. Changing the policy leaves all input hashes unchanged. The experimental generator cannot write to the operational database.

## 6. Stage 3 — Forecast next month's demand and arrivals

Issue the forecast for one calendar month at the last operating close before that month. Stamp the issue time. On a month boundary use the new issue only if it was available before the staffing decision. Reuse that frozen issue during the target month. Keep daily changes in the booking and backlog inputs.

| Target | Labels for a customer and month | Use |
|---|---|---|
| Requested demand | Count distinct inbound request IDs by **original requested service date**, including later refusals, cancellations and postponements. Report whether any were requested, vehicle counts, pallets and cartons separately. | Customer and capacity planning. |
| Physical arrivals | Count distinct vehicles by **actual gate timestamp**, including delayed vehicles from an earlier month. Count each once. Report arrival probability, counts, quantities and reference workload. | Monthly staffing context and warehouse workload. |

For example, ten January requests yield six January arrivals, two February arrivals, one cancellation and one refusal. January demand is ten. January arrivals are six. The two February gates count only in February arrivals. A vehicle waiting outside a full yard has already reached the gate.

### Prevent future information from entering features

1. Provide a single `as_of(cutoff)` view for model inputs, dispatch and replay. Reconstruct a record from events available by the cutoff. Require both the recorded time and the relevant occurrence time for actual events. A future appointment may be known through an earlier confirmation. Exclude later corrections, undisclosed cancellations, future attendance, eventual gate times and private service draws.
2. Build the customer list from registrations or submissions already known at issuance. Use pooled rates for sparse histories and an explicit unknown/new-customer component for warehouse totals. Keep unknown future identities out of the customer report. Include zero-demand months for known customers.
3. For advance bookings use the vehicle and cargo distribution's mode or a prior estimate fitted on available history. Remove the use of `req.total_work_4w` from advance features. Define reference workload as the sum of published four-worker estimates for the vehicles in the corresponding target, so the same definition is available in a real export. Report realised simulator workload separately for calibration.
4. Use lags, rolling counts, recency, customer frequency, cargo mix, calendar and known advance bookings. Fit imputers, scaling and encoders on prior data only. Train using labels finalised before issuance. Exclude incomplete months or mark their incomplete portions explicitly. No random row splits. Earlier completed months within a held-out world's history may inform a later forecast through the frozen rolling procedure. Keep its hyperparameters fixed.
5. Compare historical mean, same month last year and pooled CatBoost for both targets. Predict occurrence, counts and quantities. Train direct warehouse workload quantiles at P10, P50 and P90 across training worlds with matched cutoffs. Never sum customer quantiles or apply arbitrary multipliers to manufacture a warehouse P90. For insufficient history, show a labelled historical estimate and report its coverage separately.
6. Display low, medium or high likelihood with numeric probability, expected volume, total workload and monthly busyness. As draft thresholds use below 1/3, 1/3 to below 2/3 and at least 2/3 for likelihood. Compare forecast workload to prior monthly quartiles for quiet, normal and busy. Do not predict exact customer arrival dates.
7. Feed only the arrival forecast to staffing. Supply monthly totals, observed month-to-date arrivals and remaining operating days as separate fields. For the forecast heuristic use the greater of known day workload and the non-negative remaining monthly estimate per remaining operating day. Add carried physical backlog once. Never add the entire monthly estimate on top of confirmed arrivals.

**Acceptance.** Perturb hidden durations for advance bookings in January of world `14301`. The old forecast changed from 81.75 to 84.41 hours. The correction passes when pre-disclosure features, masks, forecasts and deterministic recommendations remain identical, regardless of the new absolute prediction. Test the same property for future gate changes across a month or episode boundary, later cancellations, revised ETAs, unknown future customers and delayed data entry. Include all advance-booking feature columns in these tests.

## 7. Stage 4 — Warehouse clock and two staffing decisions

### One continuous physical system

| Rule | Behaviour |
|---|---|
| Calendar | Malaysia time. Monday–Friday 08:00–18:00. Saturday 08:00–16:00. Sunday closed. Explicit closures are versioned. Assume no lunch closure until confirmed. |
| Time | Record exact event timestamps. Start the next job only on a 15-minute grid. Dispatch an arrival at 09:07 no earlier than 09:15. Preserve exact phase completion times inside a tick. |
| Bay | One crew on one inbound cycle, including setup, unloading, checking and put-away. Finish the active job before choosing another. No discretionary pause, parallel forklift service or overtime. |
| Yard | Three physical container positions including the active container and empties awaiting pickup. Hold excess arrivals in a FIFO queue outside. Their 48-hour clock starts at the gate. Lorries do not consume container parking. |
| Departure | Container driver departs on successful drop-off. Lorry driver departs at physical unloading finish. Customer stock becomes visible after checking and put-away. Record each time independently. |
| Pickup | Retain the sampled 1–4 hour empty collection lag after unloading. Release the position at the later of collection eligibility and the cycle freeing the bay. Process due releases in timestamp order, including overnight. |
| Closing | Stop physical work at close. Persist active stage, fixed and productive minutes remaining, queue age, yard, deadlines, events and all accrued costs. Resume the active cycle first on the next staffed shift. |
| Deadline | Gate plus 2,880 elapsed minutes for containers, including nights, closures and Sunday. Stock visible exactly at the deadline passes. Charge each breach once, even if the entire overrun starts during closure. |

Process events in timestamp order. For ties, finish work and release positions, admit existing outside vehicles in order, then accept new arrivals and updates before making the decision. Process events up to and including close even if they occur after the final grid start. No new service starts at closing. Avoid advancing the accounting clock to tomorrow before capturing today's commitment.

### Reference work and speed

Draw one full-cycle duration per request using NumPy's triangular distribution. Use these **synthetic four-worker minutes**.

| Load | Low | Mode | High |
|---|---:|---:|---:|
| 20 ft loose | 150 | 225 | 300 |
| 40 ft loose | 270 | 390 | 510 |
| 40 ft high cube loose | 300 | 435 | 570 |
| Palletised container, any size | 60 | 105 | 150 |
| Palletised lorry | 45 | 60 | 90 |
| Loose lorry | 75 | 105 | 150 |

Retain the current partition as a trial assumption. Fixed setup is the smaller of 15% of the draw and 15 minutes for containers or 10 minutes for lorries. Divide the remaining reference work into 72% unloading, 14% checking and 14% put-away. Preserve exact totals. The sampled cycle already includes these stages. Do not add V3's buffer or setup again.

For `n > 0`, one working minute consumes `(n / 4)^alpha` reference minutes of productive work. Setup consumes real minutes. With zero workers progress is zero. For constant staffing, total elapsed working time is `fixed + productive × (4 / n)^alpha`. Use `alpha = 0.65` initially. When staff changes at the next opening, apply the new rate only to remaining work. Never resample, restart or expose remaining sampled work to a policy.

### Fixed dispatch and FCFS control

Use the following deterministic priority among arrived, eligible vehicles when the bay is free and staffed.

| Component | Points |
|---|---:|
| Lorry head start | +60 |
| Waiting since gate | +1 per full elapsed minute before service |
| Container with less than 60 operating minutes of projected slack | +120 |
| Container at or past deadline | +240 instead of +120 |

Projected slack equals open minutes until the deadline minus the estimated remaining cycle at today's headcount. Use the public modal estimate and visible progress. The current dispatch helper reads true remaining sampled work. Replace that dependency. Break ties by earlier gate, earlier recorded submission and then request ID. Dispatch whenever eligible work exists. Keep working near closing even when a cycle will cross shifts.

Use strict FCFS with the same eligibility and tie-breaks as the control. Use the same staffing schedule for the direct dispatch comparison. In other experiments keep priority fixed. Report FCFS and priority results separately.

### Commitment and morning revision

The Gymnasium environment alternates `COMMIT` and `REVISE`. The action is always a non-negative integer. The observation identifies the phase, service day and legal maximum. Use a configured upper bound of ten for the initial research network, with each day's actual cap set by the manager. A larger configured bound requires a matching model contract. There is no weekly staffing cap.

| Phase | Information visible | Legal action and transition |
|---|---|---|
| `COMMIT` at the previous operating close | Target day's published cap `A`, shift length, known bookings and changes, backlog, deadline risk, yard, waiting lorries and the latest issued arrival forecast if enabled. | Choose regular commitments `c` from 0 through `A`. Freeze the accepted count, advance through closed hours and reveal only events known by 08:00. Saturday close targets Monday unless a configured closure intervenes. |
| `REVISE` at 08:00 | All information above refreshed at opening, actual attendance, absences and observed reserve supply. | Choose **additional** workers `x` from 0 through `min(R, A - attending)`. Final workforce is `attending + x`. No release of attending regular workers. Run the shift to close. |

Use a shared phase-aware policy and `Discrete(max_headcount + 1)`. Keep one pure function for legal limits. Supply the same mask to baselines, PPO sampling, DQN warm-up, exploration, greedy inference, replay targets and checkpoint reload. Derive DQN's next-state mask from the encoded next phase and limit. Stop reading observation index zero as unconditional daily availability.

- **Disruptions.** Proposed defaults are 90% normal days and 10% disruption days. On a disruption day draw one, two or three potential absences uniformly. Actual absences equal `min(c, potential_absences)`. Normal days have zero absences. Never independently mark every employee absent.
- **Reserves.** Draw `R = 0, 1, 2, 3, 4` with probabilities `20%, 35%, 30%, 10%, 5%`. Initially draw independently of the disruption flag. Reveal both at opening only. Charge only reserves called. A cancellation cannot send attending staff home.
- **Records.** Regular attendance equals commitments less absences. Save planned, absent, attending, offered, called, final and approved counts separately. Enforce `0 ≤ final ≤ A`. Zero capacity permits only action zero. Flag any zero-staff shift with arrived work.
- **Observation contract.** Include the phase, calendar, published cap, legal limit, commitments, opening-only attendance fields with disclosure flags, confirmed counts by type and estimated work for the target shift and next two operating days, unresolved delayed bookings, visible progress, oldest lorry wait, yard and outside counts, container deadline distribution and optional monthly arrival context. Use a versioned feature manifest and train-only scaling. Keep a constant shape for forecast on/off. Zero the whole forecast block when disabled. Never expose internal IDs, scenario seeds, schedule truth, final statuses or future capacity.
- **Invalid actions.** Reject invalid commands at the manager boundary. For Gymnasium's unmasked checker samples, use a documented deterministic in-range fallback with an explicit rejection flag and violation counter. Enforce zero rejected actions in actual training and evaluation. Never silently clamp a recorded policy choice.
- **Human control.** Train and benchmark with automatic acceptance in simulation. In the manager prototype, the approved count determines the next phase's state. Keep the original suggestion and record overrides. Flag inconsistent cap edits for manager resolution.

## 8. Stage 5 — Reward, accounting and end-of-run handling

### Measure actual elapsed time

For each accounting interval `[a, b)` and each arrived lorry, charge the overlap between the interval and `[gate, unloading_finish)`. Use `b` for a still-waiting lorry. Sum across drivers. Accrue queueing, setup, unloading, overnight and weekend minutes exactly once. Stop at physical unloading finish. Report queue-only time separately. Two lorry drivers who each spend two hours on site contribute 240 driver-minutes together.

For shift duration `h` in hours, attending regular count `n` and called reserves `x`, use

```text
actual_staff_hours = h × (n + x)
weighted_labour_hours = h × (n + 1.25 × x)
Cλ = sum_lorry_minutes + λ × sum_weighted_labour_hours
B = count of distinct containers missing the 48-hour deadline
```

Absent workers cost zero. Attending workers and called reserves cost the full shift, including idle time. The primary weight is `λ = 6` lorry minutes per weighted staff-hour. Evaluate `3` and `12` as sensitivity cases. These research units support comparisons. They do not estimate payroll in ringgit.

| No breaches, ten-hour shift | Lorry minutes | Cost at 3 | Cost at 6 | Cost at 12 |
|---|---:|---:|---:|---:|
| 4 attending | 300 | 420 | 540 | 780 |
| 5 attending | 180 | 330 | **480** | 780 |
| 6 attending | 150 | 330 | 510 | 870 |

### Preserve the priority of the 48-hour commitment

For selection, compare policies lexicographically on matched validation worlds. First require zero hard violations, then minimise total breaches, then total `C6`, then actual staff-hours, then lower optimiser seed. Report each metric independently.

For training, use this bounded, undiscounted reward as the proposed default. The previous labour-only denominator cannot bound lorry penalties.

```text
g(C) = C / (C + K)
r_t = −(B_after − B_before) − (g(C_after) − g(C_before))
gamma = 1
```

Use cumulative episode cost. Set `K` to the larger of one and the median full-episode `C6` of the fixed-four rule on the training worlds alone. Record and freeze `K` before training. Expose accrued normalised cost if needed for the state. Never compute a normaliser from tomorrow's realised supply or held-out performance. The secondary term is below one for the entire finite episode. One extra breach outweighs all possible secondary savings on an individual episode. The transform is nonlinear across episodes, so use the raw validation ranking above for model selection.

Charge each attendance bill once, when the opening choice is made. Account for lorry minutes and newly crossed deadlines on the transition in which they occur. No reward for increasing priority, holding a job, partial work, predicting a finish time or declaring completion twice. Check that the summed return is `−B − g(C)` from zero initial counters.

### Evaluation horizon

Use continuous operating streams for the scored year, including the last partial week. Do not restart the yard every 24 shifts. Start with a reproducible common snapshot from December 2025, run with the fixed-four rule. Preserve physical backlog, known future bookings and collection times. Record already charged breaches and start new cost counters at the first decision. Separate carried-in and newly arrived cohorts in reporting.

At the final cutoff stop admitting new scored demand. Keep outstanding future bookings in a dated pending ledger. No arrival gets shifted earlier to fit. Drain every already-arrived job under a common rule that commits up to four workers and uses reserves to restore four when possible, with the same cap and supply rules. Continue scoring labour, waits and deadlines until all corresponding outcomes are known. Report drain costs and backlog at the original cutoff separately. If supply or calendar data runs out, mark the run incomplete and block selection for the affected comparison until every policy can finish on the same input. Never grant free terminal work, drop open drivers or label pending jobs successful.

## 9. Stage 6 — Training and benchmarking

### Freeze the protocol

| Setting | Full study default |
|---|---|
| World seeds | Train `14101–14103`, select on `14201–14202`, evaluate on `14301–14305` for continuity. These last five already informed the earlier review. Reserve fresh worlds `15301–15305` for the final locked confirmation. |
| Model initialisations | `11, 12, 13, 14, 15` for each algorithm and forecast condition. Keep optimiser and world seeds independent. |
| Learners | `sb3_contrib.MaskablePPO` and the existing SB3-backed `MaskableDoubleDQN`. Adapt mask handling and callbacks in one place. |
| Forecast conditions | Arrival forecast enabled and disabled. Both receive identical known bookings, capacities and observed backlog. The forecast-disabled run must have no forecast-derived reserve or hidden feature. |
| Budget | 48,000 **operating shifts** per candidate, equivalent to 96,000 agent transitions after adding two phases. Count automatic drain separately. Record actual transitions and any rollout rounding. |
| Architecture | Start from the current two 64-unit hidden layers. PPO rollout 480, batch 48, 10 epochs, learning rate 0.0003. DQN buffer 50,000, warm-up 1,000, batch 64, train every four transitions, target update every 400, learning rate 0.0004. Retain and log the existing exploration and learning-rate schedules. |
| Output | Five candidates × two learners × two forecast settings = 20 candidate checkpoints. Select one per learner and condition on validation only. Record four winners and all candidate scores. |

Use the existing Python 3.12 project environment. Check dependencies before running. Log package versions, hardware, thread count, device, all seeds, configuration, data and code hashes. Use deterministic inference on CPU for replay. Treat parallel workers as isolated processes with distinct paths. Do not tune on either evaluation cohort.

### Seven comparable policies

All policies see the same cutoff, action mask, non-preemptive dispatcher, customer history, recorded gate times, hidden work and staffing shocks. A rule that targets `q` workers commits the feasible target at close and requests only the legal shortfall at opening. No policy can dismiss attendees.

| Policy | Decision |
|---|---|
| Feasible random | Sample a legal action in each phase using a separate policy RNG. |
| Fixed four | Target four at each phase, clipped to supply. This is a proxy for comparison. |
| Maximum available | Commit the daily cap and restore it at opening as far as reserves allow. |
| Booking deterministic | Choose the smallest crew whose projected cycle times cover the known backlog and booked work within 90% of the shift. Use public estimates, include setup, target zero for zero work and use the feasible maximum if no count fits. |
| Forecast deterministic | Use the booking rule with the monthly arrival workload adjustment in section 6. With the forecast disabled, reproduce booking deterministic exactly. |
| MaskablePPO | Learned commitment and reserve choices under the shared two-phase mask. |
| MaskableDoubleDQN | Learned commitment and reserve choices with legal exploration, online selection and target evaluation. |

### Comparisons and deliverables

1. **Forecast quality.** Compare the three estimators for both targets. Report probability Brier score and calibration, count and quantity MAE, warehouse workload RMSE, pinball loss and measured P90 coverage. Break out cold-start and established customers. Keep per-month errors available.
2. **Staffing.** Evaluate all seven policies under priority dispatch at normal demand. Report paired per-world differences, mean, sample standard deviation and the number of worlds. Distinguish variation between world seeds from variation between training seeds. Report negative results without claiming an untested cause.
3. **Forecast contribution.** Compare enabled and disabled models separately for each learner. Repeat the heuristic comparison and verify forecast-independent controls match. Freeze all choices before opening the fresh confirmation cohort.
4. **Dispatch.** Run FCFS and priority on the same fixed-four commitments and attendance traces. Compare compliance and lorry turnaround. This isolates ordering from learned workforce changes.
5. **Stress and sensitivity.** Evaluate the same selected policies at 1.6× offered demand, `alpha = 0.50, 0.65, 0.80`, Friday/Saturday closures, zero reserves, full yards and disrupted attendance. Regenerate a separately tagged overload dataset with the same seed scheme. Change one factor at a time. Recompute `C3` and `C12` from the same saved outcomes. Label this as fixed-policy sensitivity, with no claim that the learners were optimised at those weights.
6. **Reporting.** For every policy record gate cohort counts, 48-hour compliance, unique breaches, overdue hours, same-day stock visibility, mean and P90 driver turnaround, queue-only wait, total driver minutes, unfinished jobs, utilisation, outside queue, peak yard count, committed, absent, attending, offered and called workers, actual and weighted hours, zero-staff risk, costs, reward and violations. Report denominators and missing outcomes. Pool vehicle-level values before computing rates or percentiles. Mark a metric unavailable if no vehicles qualify.
7. **Replay.** Export one complete Monday–Saturday week from a predeclared evaluation seed for every comparator, with the preceding Saturday's commitment and following closure events. Include snapshots, phase, available actions, observed arrivals, queue, priorities, estimates, decisions, service segments, departures, visibility, pickup, cost increments and reconciliation. Mark private truth as retrospective. Supply JSON, readable CSVs and a notebook view using the same trace.
8. **Run evidence.** Save `protocol.json`, input manifests, selected and candidate model metadata, checkpoints, feature and mask contracts, validation rankings, forecast issues, monthly customer report, per-seed and aggregate results, stress and sensitivity reports, weekly replay, learning curves, audit log and `SHA256SUMS.txt`. Keep each run separate from its predecessors. Hash every evidence file except the checksum file itself. Record exclusions for transient logs.

## 10. Stage 7 — Verification matrix

Write a failing regression for each existing defect before fixing it. Use small deterministic fixtures for exact timings and seeded multi-day runs for conservation checks.

| ID | Test | Required result |
|---|---|---|
| A01 | Restore the external archive and run historical verifiers | Every file matches. The old experiment is recoverable without the active checkout. |
| A02 | Import the active app and V4 with retired folders absent | No legacy research dependency, stale links or broken notebook imports. |
| D01 | Empty database, populated v5 copy, older supported copy, repeated upgrade, newer unknown version, rollback | Known schemas migrate once. Unknown versions fail cleanly. Row IDs, old audit history and foreign keys survive. |
| D02 | Retry, stale revision, concurrent confirmations, same customer with two OMS references, unknown customer | No duplicate action, booking or customer. No capacity overrun. No fabricated historical identities. |
| D03 | Generate twice, export, reload, change policy and corrupt one file | Identical canonical data before corruption. Both report and trainer reject a damaged dataset. |
| F01 | Change undisclosed workload, gate across a window boundary, cancellation, attendance or reserve draw | All earlier observations, features, masks and deterministic actions remain identical. The first legal disclosure can change them. |
| F02 | January ten-request example, delayed arrival, declined order, missing ID, new customer and zero month | Separate request and arrival totals reconcile. No knowledge of a future customer before issuance. |
| F03 | Saturday-to-Monday month boundary and late event entry | Both phases use an issue available at their own cutoff. Later edits cannot change earlier issued forecasts. |
| S01 | Truck at 09:07, service at 09:15, unloading finishes 10:12, stock visible later | Queue wait eight minutes. Turnaround 65 minutes. No extra charge after driver departure. |
| S02 | Friday 15:00 gate, Sunday 15:00 deadline, Monday completion | One breach. Completion exactly at 48 hours passes. Delayed yard entry cannot reset a deadline. |
| S03 | Three parked containers, one empty awaiting pickup, a fourth gate arrival, then pickup | Occupancy never exceeds three. Outside queue advances in order. Every gate and pickup is logged. |
| S04 | Active job at closing, next day different staffing, then zero staff | Progress and fixed setup conserved across shifts. No hidden resampling, negative remainder or double completion. |
| S05 | Arrived lorry competes with a new, waiting or near-deadline container | Check all priority components, strict FCFS order, tie-breaks and no discretionary interruption. |
| W01 | Cap eight, six committed, two absent, three reserves, two called | Four attend, six work, 60 physical hours, 65 weighted hours on a weekday. A fourth reserve action is illegal. |
| W02 | Zero capacity, perfect attendance, disruption greater than commitment, cancellation and no reserves | Masks always include a feasible action. No attendee is released. Absences cost zero. No worker count exceeds the cap. |
| W03 | Saturday commitment for Monday, Sunday event, Monday morning revision | Sunday information cannot enter Saturday's action. A late cancellation updates the revision only when recorded. |
| R01 | Cost table in section 8, lorry-only day, overnight driver and unfinished end-of-run job | Correct costs at all three weights. No free waiting, double charges, free tail labour or positive reward from delay. |
| R02 | Matched trajectories with one extra breach versus a cheaper workforce | Lower breach count wins per episode. Reconstructed return matches the sum of step rewards to absolute tolerance `1e-6`. |
| M01 | Gymnasium checker on both actual learner environments, both phases and forecast conditions | Valid observation shapes and finite values. No rejected actions in masked rollouts or DQN target selection. Exercise random exploration and deterministic inference. |
| M02 | Fresh Python process loads all four winners, verifies every candidate digest and repeats all held-out decisions | Identical discrete decisions, event order, outcomes and per-world metrics within declared numeric tolerances. Reject an old observation or action contract. |
| M03 | Independent replay audit from raw inputs and logged events | Every request has a disposition. All arrived jobs complete or have an explicit unresolved status. Recompute deadline charges, queue time, workload, staff cost, utilisation and capacity without calling the production score helper. |
| U01 | Manager intake, issue display, commitment, revision, override, yard events, stale recommendations and read-only mode | A manager can trace each recommendation, preserve both decisions and record actual events. No automatic changes to a live roster. |
| U02 | Execute the five notebooks in order against isolated saved outputs | All load the V4 data contract, display labels and results and leave the source datasets unchanged. |

## 11. Runbook for the next session

Run commands from the repository root in PowerShell. Check each exit code. Capture the environment, command, duration and result. The commands below are **instructions for future execution**. This planning document does not report a new training run.

### Before moving files — existing commands

```powershell
$python = '.\.venv\Scripts\python.exe'
git status --short --branch
git ls-files --others --exclude-standard
& $python -B -V
& $python -B -m pip check
& $python -B -m unittest discover -s tests -v
& $python -B -m model.scheduling_experiment --verify 'model/results/training/container-dispatch-v3/full-20261217'
& $python -B -m model.staffing_v4.experiment --verify 'model/results/training/inbound-staffing-v4/full-20261220'
```

### After implementation — target CLI contract

Implement these commands as thin wrappers around shared functions. `--mode quick` uses independent smoke seeds, a short training budget and both phase transitions. It never opens any locked confirmation dataset. Use run-specific output directories and fail on existing destinations.

```powershell
$python = '.\.venv\Scripts\python.exe'
$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$data = "data/synthetic/v4-$stamp"
$run = "results/inbound-staffing-v4/$stamp"
& $python -B -m pip check
& $python -B -m unittest discover -s tests/v4 -p 'test_*.py' -v
& $python -B -m unittest discover -s tests -v
& $python -B -m model.staffing_v4.data build --config config/synthetic.toml --output $data
& $python -B -m model.staffing_v4.data verify --dataset $data
& $python -B -m model.staffing_v4.experiment --mode quick --dataset $data --output "$run-quick"
& $python -B -m model.staffing_v4.experiment --verify "$run-quick"
& $python -B -m model.staffing_v4.experiment --mode full --dataset $data --workers 4 --output $run
& $python -B -m model.staffing_v4.experiment --verify $run
& $python -B -m unittest discover -s tests -v
git diff --check
git status --short --branch
```

Build all splits, including smoke, normal, overload and confirmation, in the versioned dataset bundle. The full command must write a frozen protocol and validation selection before scoring evaluation worlds. Keep confirmation labels out of model development. Use a separate smoke namespace (for example seeds 16001, 16002 and 16003 for train, validation and test) and a 960-transition smoke budget per learner and condition. Skip the smoke data when computing any research metric. Run `--verify` in a fresh process from the saved run's dataset reference and hashes. Fail clearly on missing inputs, altered data, missing models, incompatible contracts, invalid actions, mismatched traces or an incomplete drain. Execute the notebooks against saved runs using an isolated kernel and outputs. Check untracked file hygiene separately because `git diff --check` does not cover new files.

### Definition of done

- [x] Restore proof, archive inventory, dependency map and retained test coverage are recorded. No operational database was reset or replaced.
- [x] The updated V4 package, notebooks, manager workflow and guides run without V0–V3 code or another user's temporary dependency paths.
- [x] SQLite and CSV datasets reconcile. Both forecast targets pass timing and leakage tests. All policies use matched input digests.
- [x] Both staffing decisions, all cost examples, attendance, reserve limits, cross-day work and terminal accounting pass the verification matrix.
- [x] The full study produces 20 candidate checkpoints, four validation-selected winners, seven-policy comparisons, sensitivity and stress evidence, a complete week and independent fresh-process replay. No unresolved hard violations.
- [x] Update the root and model READMEs, `plans/README.md` and guides 01–07, including the child-friendly game and research decision log. Label all synthetic assumptions and keep the original V4 evidence distinct.
- [x] Hand back a concise report with exact paths, commands, counts, failures, skipped checks and reasons, archive and recovery instructions, model limitations and final synthetic comparisons. Report a baseline win if the evidence favours it.

**Stop at V4.** The project can pass engineering verification without demonstrating a real-world improvement. Before operational use, confirm cycle times, attendance and reserve rates, actual staffing costs, collection delays, lorry waiting costs and the 48-hour calendar interpretation with PrideLogix. The three-bay study remains a separate decision.
