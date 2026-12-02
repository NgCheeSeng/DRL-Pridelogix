# Stage 1 — Synthetic Stream Simulator

**Goal:** Generate reproducible, chronological synthetic warehouse demand and expose only currently revealed information through a Gymnasium environment.

**Architecture:** `model_training/stream.py` generates seeded operating days and release waves. `model_training/environment.py` reveals jobs and ETA updates over time, delegates feasible choices to `SchedulingProblem`, and carries unscheduled work forward.

**Tech stack:** Python 3.12, NumPy, Gymnasium, existing PrideLogix domain and scheduler.

**Spec:** User's staged request and `model_training/README.md`.

## Constraints

- Synthetic assumptions only; default horizon is January 2026 through December 2028.
- Operating days are Monday to Friday; the MYT shift is 08:00–17:00.
- Release waves are 07:45, 09:45, 12:00, and 14:00.
- Demand growth, seasonal demand, sustained peaks, urgent bookings, ETA amendments, crew outages, and two-day carry-over use the values in `model_training/README.md`.
- The policy observation must exclude unrevealed bookings and hidden future demand state.
- Every received booking must end scheduled or missed; do not train a model in this stage.

## Files

- `model_training/stream.py` — demand configuration, deterministic event generation, monthly profile.
- `model_training/environment.py` — Gymnasium reset/step contract, reveal clock, state and episode metrics.
- `tests/test_stream.py` — determinism, no future leakage, conservation, carry-over, and environment behavior.

## Test first and acceptance

- [ ] Verify the seeded profile spans 36 months and repeats exactly for the same seed.
- [ ] Verify only bookings available by the current reveal time enter the observation.
- [ ] Verify a three-year episode terminates, conserves requests, records urgent/ETA/peak/carry metrics, and never emits a truncated step.
- [ ] Run `.venv/bin/python -m unittest discover -s tests -p test_stream.py -v`.
- [ ] Record output and commit this stage before Stage 2.

## Review focus

- A reset with the same stream seed must reproduce the same first observation and generated profile.
- A late-day booking must not appear in an earlier wave's state.
- Carry-over must age once per operating day and expire after the configured maximum.
- The final horizon must count all remaining bookings as missed rather than silently dropping them.
