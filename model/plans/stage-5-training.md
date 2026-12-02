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
- `model_training/results/multiyear/` — benchmark and validation CSVs.

## Test first and acceptance

- [ ] Run `.venv/bin/python -m unittest discover -s tests -p test_learning.py -v` before training.
- [ ] Train all five PPO seeds and all five DQN seeds using the default 100,352-decision budget in an isolated output path.
- [ ] Evaluate all trained checkpoints on the independent validation stream and five matched held-out three-year streams against A* and random.
- [ ] Verify no request is omitted from the benchmark totals and record mean cost, missed bookings, urgent jobs served, waiting, and policy decision time.
- [ ] Refresh the exported description from the accepted results and rerun the complete test suite.
- [ ] Record commands, output paths, benchmark values, and commit this stage.

## Review focus

- Validation and held-out test seeds must be independent of training seeds.
- The simulator observation must not leak future bookings or the hidden demand regime.
- A checkpoint manifest must identify its feature version, algorithm, seed, and training budget.
- A failed training or evaluation run must not overwrite the existing dashboard checkpoints or accepted benchmark artifacts.
