# Stage 1 — Synthetic Stream Simulator

**Goal:** Generate reproducible, chronological synthetic warehouse demand as operating days, release waves, bookings, ETA amendments, and resource outages.

**Architecture:** `model_training/stream.py` generates seeded operating days and release waves. The Gymnasium environment and dispatch decisions are added in Stage 2 so the simulator's event source can be checked independently first.

**Tech stack:** Python 3.12, NumPy, Gymnasium, existing PrideLogix domain and scheduler.

**Spec:** User's staged request and `model_training/README.md`.

## Constraints

- Synthetic assumptions only; default horizon is January 2026 through December 2028.
- Operating days are Monday to Friday; the MYT shift is 08:00–17:00.
- Release waves are 07:45, 09:45, 12:00, and 14:00.
- Demand growth, seasonal demand, sustained peaks, urgent bookings, ETA amendments, crew outages, and two-day carry-over use the values in `model_training/README.md`.
- Keep event generation independent of policy decisions; do not train a model in this stage.

## Files

- `model_training/stream.py` — demand configuration, deterministic event generation, monthly profile.
- `pridelogix/domain.py` — synthetic bookings and resource outage inputs.
- `tests/test_simulator_stream.py` — seeded profile and generated day/wave contract.

## Test first and acceptance

- [x] Verify the seeded profile spans 36 months and repeats exactly for the same seed.
- [x] Verify the stream emits only weekdays with the configured ordered release times and unique booking IDs.
- [x] Run `.venv/bin/python -m unittest discover -s tests -p test_simulator_stream.py -v` — 2 tests passed.
- [x] Record output and commit this stage before Stage 2.

## Review focus

- A reset with the same stream seed must reproduce the same first observation and generated profile.
- Each generated booking must belong to the operating day and release wave that created it.
- A fixed seed must reproduce demand and event updates without sharing mutable random state across runs.
