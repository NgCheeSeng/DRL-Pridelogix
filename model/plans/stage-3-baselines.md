# Stage 3 — A* and Random Baselines

**Goal:** Compare a bounded A* planner and a feasible random policy on identical synthetic event streams before any new training run.

**Architecture:** `model_training/experiment.py` runs both policies through `WarehouseEnv`. A* plans within each information wave using the shared scheduler; random samples an available action. Both accumulate the same operational metrics.

**Tech stack:** Python 3.12, standard-library `Random`, shared scheduler and stream environment.

**Spec:** User's staged request and benchmark requirements in `model_training/README.md`.

## Constraints

- A* is capped at 128 state expansions per information wave for the reported multi-year benchmark.
- Baselines receive the same seeded requests, ETA alerts, peak days, and resource outages.
- Report cost, scheduled/missed/late work, waiting, urgent work served, and decision time.
- Do not start PPO or DQN training in this stage.

## Files

- `model_training/experiment.py` — `run_stream`, A* wave planning, seeded random choices, and benchmark aggregation.
- `model_training/settings.py` — fixed benchmark seeds and search limit.
- `model_training/results/multiyear/` — matched-stream CSV evidence.
- `tests/test_stream.py` — shared-input baseline regression check.

## Test first and acceptance

- [x] Verify A* and random receive matching counts of bookings, urgent requests, ETA alerts, peak days, and operating days for each seed.
- [x] Verify each run accounts for every received booking as scheduled or missed.
- [x] Run `.venv/bin/python -m unittest discover -s tests -p test_stream.py -v` — 5 tests passed.
- [x] Run `.venv/bin/python -m unittest discover -s tests -p test_baselines.py -v` — 1 test passed.
- [x] Run five matched three-year A* and random baselines; record the invocation and means in `model/plans/README.md` and raw rows in `model_training/results/multiyear/stage3-baselines.csv`.
- [x] Record output and commit this stage before Stage 4.

## Review focus

- Baseline randomness must be seeded independently from demand generation.
- A* must stop at its configured expansion limit and report whether search completed.
- Cost and service metrics must be aggregated over the same held-out seeds for both policies.
- A bounded-search result must not be labeled optimal when the frontier still has a better lower bound.
