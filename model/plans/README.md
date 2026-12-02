# PrideLogix Inbound Model Study

These plans implement the staged scope requested for the synthetic inbound study. Work proceeds in order, with an acceptance check and a local Git commit at the end of each stage. PPO and DQN training starts in Stage 5 only.

## Design decisions

- Keep the study synthetic and separate its training code from the calendar service.
- Reuse the shared PrideLogix scheduling engine for simulator decisions so training and deployment use the same dock, crew, ETA, and buffer rules.
- Preserve the current dashboard and existing one-day checkpoints while adding multi-year stream simulation and training artifacts.
- Use chronological booking releases, urgent requests, ETA updates, peaks, crew outages, and carry-over as described in [model_training/README.md](../../model_training/README.md).
- Stage 2 is the shared online dispatch behavior. Stage 4 is Phase 2 booking and dashboard integration. The supplied brief names these phases but gives no additional phase-specific acceptance text; this split follows the current training description and app structure.

## Stage plans

1. [Stage 1 — Synthetic stream simulator](stage-1-simulator.md)
2. [Stage 2 — Phase 1 dispatch](stage-2-phase-1-dispatch.md)
3. [Stage 3 — A* and random baselines](stage-3-baselines.md)
4. [Stage 4 — Phase 2 booking](stage-4-phase-2-booking.md)
5. [Stage 5 — PPO and DQN training](stage-5-training.md)

## Preparation checkpoint

- Branch: `feat/inbound-model-stages`
- Repository directory renamed from `DLR-Pridelogix` to `DRL-Pridelogix`.
- Baseline environment: Python 3.12 virtual environment from `requirements-dev.txt`.
- Baseline app and suite check: `.venv/bin/python -m unittest discover -s tests -v` — **18 tests passed**. This covers the dashboard, booking API, scheduling behavior, training metadata endpoint, simulator contract, and legacy/new checkpoint loading.
- The first system-Python attempt used Python 3.14 and failed at test import because dependencies were absent. The repository README specifies Python 3.12; installing the pinned development requirements into `.venv` resolved the environment issue. No product files were changed to address it.
- Preparation commit `efb3b32` records this index and all five stage plans. The pre-existing local implementation and other dirty files remain outside that checkpoint.

## Acceptance evidence

Update this table after each stage with the exact command, result, and commit hash. Do not start Stage 5 training before Stages 1–4 are accepted and committed.

| Stage | Acceptance command and evidence | Commit |
| --- | --- | --- |
| Preparation | `.venv/bin/python -m unittest discover -s tests -v` — 18 passed | accepted | `efb3b32` |
| 1. Simulator | `.venv/bin/python -m unittest discover -s tests -p test_simulator_stream.py -v` — 2 passed | accepted | `be51199` |
| 2. Phase 1 dispatch | `... -p test_stage1.py -v` — 12 passed; `... -p test_stream.py -v` — 5 passed | accepted | pending |
| 3. Baselines | pending | pending |
| 4. Phase 2 booking | pending | pending |
| 5. Training | pending | pending |
