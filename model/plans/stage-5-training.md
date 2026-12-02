# Stage 5 — PPO and DQN Training

**Goal:** Train PPO and DQN on the synthetic multi-year dispatch stream, select checkpoints on a separate validation stream, and compare them with the Stage 3 baselines.

**Architecture:** `model_training/experiment.py` constructs Stable-Baselines3 PPO and DQN with the shared `WarehouseEnv`. Training uses CPU and seeds 11–15. Evaluation uses one independent validation stream for ranking and five matched held-out test streams for reporting.

**Tech stack:** Python 3.12, Gymnasium, Stable-Baselines3, PyTorch, shared scheduler.

**Spec:** User's staged request and the learning and benchmark settings in `model_training/README.md`.

## Constraints

- This is the first and only stage in which PPO/DQN training may be started.
- Default training budget is 100,352 decisions per algorithm and seed; training seeds are 11–15.
- Both policies use a 64 × 64 network, CPU, learning rate 0.0005, and gamma 0.99.
- Keep existing one-day checkpoints and prior user artifacts intact; write the new run to an isolated output directory.
- Record training progress, validation ranking, and held-out benchmark results.

## Files

- `model_training/settings.py` — exact algorithm parameters, seeds, and default budget.
- `model_training/experiment.py` — PPO/DQN training, progress logging, validation and held-out evaluation.
- `model_training/describe.py` and `description.json` — exported training and benchmark metadata.
- `tests/test_learning.py` — Gymnasium contract and deterministic reset checks.
- `model_training/models/stage5/` — trained checkpoint copies, kept separately from the existing default models.
- `model_training/results/multiyear/stage5-*.csv` — benchmark, training progress, and validation CSVs.
- `model_training/description.json` — updated dashboard study summary.

## Test first and acceptance

- [x] Run `.venv/bin/python -m unittest discover -s tests -p test_learning.py -v` before training — 1 test passed.
- [x] Train all five PPO seeds and all five DQN seeds at 100,352 decisions in `model_training/results/training/stage5/`.
- [x] Evaluate all trained checkpoints on the independent validation stream and five matched held-out three-year streams against A* and random.
- [x] Verify no request is omitted from benchmark totals; record cost, service, urgency, wait and decision-time means in `model/plans/README.md`.
- [x] Copy the ten trained checkpoints into `model_training/models/stage5/` and preserve the four result CSVs under distinct `stage5-` names.
- [x] Refresh the exported description from the accepted results and run `.venv/bin/python -m unittest discover -s tests -v` — 21 tests passed.
- [x] Record commands, outputs, benchmark values, and commit this stage.

## Review focus

- Validation and held-out test seeds must be independent of training seeds.
- The simulator observation must not leak future bookings or the hidden demand regime.
- A checkpoint manifest must identify its feature version, algorithm, seed, and training budget.
- A failed training or evaluation run must not overwrite the existing dashboard checkpoints or accepted benchmark artifacts.
