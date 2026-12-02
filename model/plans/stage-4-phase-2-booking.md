# Stage 4 — Phase 2 Booking

**Goal:** Connect booking intake, warehouse updates, model selection, and the preserved calendar dashboard to the shared dispatch engine.

**Architecture:** `website_deployment` owns the FastAPI service, SQLite store, and dashboard assets. `pridelogix` continues to own domain validation, scheduling, and checkpoint loading. The dashboard adds a model-training view backed by exported synthetic-study metadata.

**Tech stack:** Python 3.12, FastAPI, SQLite, Pydantic, existing static dashboard.

**Spec:** User's preservation requirement and the booking/deployment behavior in `model_training/README.md`.

## Constraints

- Keep all training data synthetic and separate from customer booking storage.
- Preserve the current dashboard and legacy one-day PPO/DQN checkpoints.
- Booking intake remains idempotent; capacity conflicts return a conflict response.
- Warehouse edits trigger replanning without losing a valid prior schedule on policy-load failure.
- Policy hot-swap must load a compatible checkpoint and retain safe A* behavior on errors.

## Files

- `website_deployment/web.py`, `store.py`, and `static/` — API, persistence, calendar, and training view.
- `pridelogix/domain.py`, `policy.py`, and `scheduler.py` — shared request model, checkpoint compatibility, replanning.
- `tests/test_stage1.py` — API, dashboard, persistence, capacity, locked assignment, and policy-failure checks.
- `model_training/models/` — preserved legacy checkpoints plus stream checkpoints.

## Test first and acceptance

- [x] Verify duplicate booking submission is idempotent and the calendar preserves the scheduled result.
- [x] Verify booking limits are enforced under concurrent requests.
- [x] Verify warehouse updates replan safely and locked assignments remain fixed.
- [x] Verify the dashboard and model-training metadata are served by the same app.
- [x] Compare all 20 legacy checkpoint files against the original Git versions byte-for-byte.
- [x] Compare all 6 legacy result artifacts against the original Git versions byte-for-byte.
- [x] Verify all 14 original dashboard element IDs remain and `training-view` is present.
- [x] Run `.venv/bin/python -m unittest discover -s tests -p test_stage1.py -v` — 12 tests passed.
- [x] Run `.venv/bin/python -m unittest discover -s tests -p test_stream.py -v` — 5 tests passed.
- [x] Record output and commit this stage before Stage 5.

## Review focus

- A checkpoint with an unknown feature version must be rejected without breaking the current schedule.
- Two simultaneous bookings competing for the last capacity slot must not both be accepted.
- A locked assignment and its buffer must fit the calendar day and configured warehouse resources.
- Missing training metadata must produce a clear not-found response rather than breaking the calendar.
