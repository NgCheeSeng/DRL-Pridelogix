# PrideLogix V4.2 source handoff

This package is for a single-computer demonstration and coursework review. Start with the [Windows instructions](../README.md#start-the-source-demo-on-windows). Run all commands from the extracted folder containing `README.md`. Use fictional details and a separate demo profile.

## What the team can show

1. Open **Manager workspace** and **New booking** in two tabs. The calendar reflects the default roster, date overrides, closures, existing commitments and the selected load. A successful submission confirms locally. A full date cannot be selected.
2. On **Shift work**, choose the same date. Check the reference, expected arrival and **Roster estimate** for each stage. The estimate uses the roster capacity available to the scheduling solver. A separate staffing decision can still be pending. Actual attendance and completed milestones have their own records.
3. Change an open future date to zero workers in **Edit roster & staffing**. The booking tab should mark it full. An at-risk order stays on its original date until a manager confirms a move. The policy cannot cancel it.
4. Record a gate arrival and unloading on a container. Mark stock visible after checking and put-away. A lorry finishes at unloading. An actual driver departure remains a separate fact.
5. Open **Advance planning & system** for seven days of staffing estimates, the next month summary, customer matching, model and solver status, history import and backup. Leave the model check time to finish on the first visit.

**Example from the browser check.** On 21 December 2026 at 09:00 MYT, a customer submitted `OMS-E2E-101` for 22 December, a loose 20 ft container with 1,200 estimated cartons. The manager saw the new reference without refreshing. Under the seven-worker roster the verified schedule estimated unloading from 08:00 to 10:01 and checking and put-away from 10:01 to 10:42 MYT. The staffing decision still showed as pending. A different order, `E2E-GATE-21`, was used for the arrival and completion steps.

## Where changes belong

| Responsibility | Source | Boundary |
|---|---|---|
| Coursework | `model/forecasting/`, `model/staffing/` and `notebooks/` | Reproducible forecasts, simulations, training and comparisons. The frozen V4 baseline stays separate. |
| Booking and staffing | `pridelogix/backend/` | `contracts.py` validates inputs. `operations.py` handles admission and existing waitlists. `capacity.py` and `working_day.py` use one shared set of disclosed jobs and roster limits. `crew_scheduler.py` is the OR-Tools implementation. |
| Operational events | `clock_engine.py`, `shifts.py`, `completion.py`, `reschedule.py` and `roster.py` under the backend | An 08:00 opening check and closing commitment serve different decisions. Viewing a date does not run a new staffing decision. |
| Local history | `pridelogix/backend/history/`, `pridelogix/backend/migrations/` and `pridelogix/data/` | The exchange file is read-only input. The launcher creates one writable `schedule.db` in the selected profile. The schema and import rules are documented in the [data guide](../pridelogix/data/README.md). |
| Browser | `pridelogix/frontend/src/` | Separate booking calendar, shift, order dialog, roster, outlook, matching and system panels. TanStack Query and browser notifications refresh the views. |
| Compatibility | `website_deployment/` | The app still imports its FastAPI factory, persistence and manager services. Keep this directory with the source. |

### What changed in this review

- Cut the combined operations file from 1,725 to 277 lines and the manager page from 1,641 to 196 lines. The extracted modules now own individual business operations. A manager dialog retains the revision the user actually reviewed.
- A validated history snapshot feeds the importer once. Records, journal and change notification commit together. Repeated imports keep the same change version. A forced notification failure rolled back the records. Forecasts and shifts exclude undisclosed rosters and future confirmations.
- Missing required contact fields fail validation. Retrying a saved booking after its service date returns the original result. Zero availability remains binding. The read-only workspace suppresses both API writes and automatic refresh jobs.
- Calendar capacity queries stop at a verified feasible placement. The manager estimate still uses the scheduling objective. The status panel checks model readiness when opened and exposes loading, errors and retry.
- The release builder stages output privately, audits the assembled files and refuses an existing destination. It creates a fresh blank history template. Generated database files, dependency directories, browser reports and compiled frontend output stay out of this source ZIP.

## Replay a fixed day

Use this on a PC whose current date is outside the sample, or to compare runs without changing the computer clock. These commands use the project environment created in the README.

```powershell
$python = '.\.venv\Scripts\python.exe'
$qa = Join-Path $env:TEMP ("PrideLogix-QA-" + [guid]::NewGuid().ToString("N"))
$sample = Join-Path $qa 'sample.sqlite'
& $python -B -m pridelogix.backend.history template --out "$qa\blank.sqlite"
& $python -B -m pridelogix.backend.history fixture --out $sample --seed 4201 --months 25
& $python -B -m pridelogix.backend.history validate --source $sample --report "$qa\validation.json"
& $python -B -m pridelogix.backend.verify replay --source $sample --out "$qa\replay"
Get-Content "$qa\replay\replay_trace.json"
& $python -B -m pridelogix.backend.demo_future_prediction --as-of "2026-12-20T16:00:00+08:00" --days 7 --json-out "$qa\outlook.json"
```

The 25-month fixture includes worked cases, 317 requests, 316 inbound rows and one deliberately flagged outbound row. It is a compact synthetic example for testing. The separate teammate history and physical warehouse timings still require validation. Use a fresh output path for each run. Do not rename a working `schedule.db` as an exchange file.

## Verification record

Checked on Windows with Python 3.12.6, Node 24.14.0 and npm 11.19.1. The extracted candidate used the existing Python environment and a local copy of the installed frontend dependencies. The ZIP excludes both. A fresh network installation on a different computer remains untested.

| Check | Observed result |
|---|---|
| Original checkout | 119 Python tests passed in 187.549 seconds. |
| Focused regression | 22 history, operations and route tests passed in 15.580 seconds after the read-only, import and replay changes. |
| Extracted source | All 127 Python tests passed in 176.515 seconds. Includes Gymnasium checks, a small PPO/DQN study and checkpoint reload, calendar, history, migrations, rollback, restore and packaging tests. The frozen V4 checker warned about infinite box bounds. |
| Browser source | TypeScript passed, three Vitest tests passed and Vite built the same production files in the checkout and the extracted copy. |
| Chromium | One two-tab scenario passed in 35.8 seconds on the final extracted frontend. It exercised a new booking, date rollover, shortage, arrival, both container milestones, customer approval and the 390 px layout. The network guard flagged no external requests, console errors or failed local assets. |
| Startup and restart | The source launcher imported the fixture into a fresh profile, served both pages and the shift API on loopback, stopped, and reopened the same profile. Both runs returned three orders for 22 December. SQLite integrity and foreign keys passed, one import journal entry remained and the port was released both times. |
| Model and solver | The known-input check selected seven workers. CP-SAT found a feasible schedule and the independent check passed. The transferred checkpoint and protocol matched the approved hashes. All 28 active V4 source and configuration files matched the final research inventory. |
| Static review | `pip check` and `git diff --check` passed. Pyflakes reported no issues in 67 changed or new Python files. Across the wider tree it still reported unused imports and other warnings in unchanged historical modules and tests. |

**Failures and corrections.** The first refactor runs exposed missing imports, a test roster recorded after its simulated cutoff, and two TypeScript errors. These were fixed and rerun. The sandbox could not find its Chromium cache, so the test used the installed browser outside that sandbox. A clean run then exceeded the five-second UI assertion while the model loaded. The test now checks the actual system response and solver status before verifying the panel. The final click-to-manager measurement was 1.197 seconds, compared with 3.082 seconds before the changes. The readings describe individual local runs. They do not establish a guaranteed response time.

### Repeat the checks

```powershell
$python = '.\.venv\Scripts\python.exe'
& $python -m pip check
npm.cmd --prefix .\pridelogix\frontend run typecheck
npm.cmd --prefix .\pridelogix\frontend run test
npm.cmd --prefix .\pridelogix\frontend run build
& $python -B -m unittest discover -s tests -p 'test_*.py' -v
& $python -B -m pridelogix.backend.packaging.launcher --check-inference
npm.cmd --prefix .\pridelogix\frontend run test:e2e
```

Playwright requires a local Chromium installation. Its test harness uses its own temporary SQLite database and a fixed clock. The default screenshot directory is `results/ui-verification/`. The test that can additionally open a separate V4.1 scenario bundle takes that branch only when the local bundle exists. The original working tree exercised that branch. The ZIP excludes all scenario databases.

## Distribution boundary

The ZIP contains the working source, tests, plans and documentation, the three inference files under `results/inbound-staffing-v4/full-a/` and four summary files under `results/inbound-staffing/full-run/`. The internal `SHA256SUMS.txt` covers every other file. Keep the checkpoint and research manifests local. The protocol retains the original training location for provenance. A clean Git clone alone omits these ignored assets.

The [original experiment report](coursework-study-report.md) and [earlier executable verification](verification.md) refer to previous runs. This review did not repeat full training or rebuild the executable. The local policy loader uses the transferred V4 PPO+ checkpoint. Without a current formal monthly forecast or a usable checkpoint, the clock chooses a booking-based estimate. The coursework model comparison and the operational policy are separate. The [historical V4 verification](v4-verification.md) explains why the training-time source inventory differs from the final research inventory.

The source demo has one unloading bay. The current container service rule uses the closing time of the second following operating day. The original V4 study tracked 48 elapsed hours separately. Three-bay V5 work remains deferred. There is no live OMS integration, official portal synchronization or real email delivery.

### Optional Windows release build

Use the commands below only when preparing a new executable. The release tests in this source review use a stub for the compiler to verify atomic publication and protection of previous output. A real PyInstaller build, packaged verification and a clean Windows rehearsal are still needed before distributing a new executable.

```powershell
$python = '.\.venv\Scripts\python.exe'
$release = Join-Path $env:TEMP ("PrideLogix-Build-" + [guid]::NewGuid().ToString("N"))
& $python -m pip install -r pridelogix\backend\packaging\requirements-build.txt
& $python -B -m pridelogix.backend.packaging.build --out $release
& $python -B -m pridelogix.backend.history fixture --out "$release\qa.sqlite" --seed 4201
& $python -B -m pridelogix.backend.packaging.verify --exe "$release\PrideLogix-Windows-x64\PrideLogix.exe" --fixture "$release\qa.sqlite" --out "$release\checks"
```

The original Docker launch files and volume were left intact in the repository. This Windows source handoff omits those three launch files. Older planning documents may link to repository-only paths and previous results.
