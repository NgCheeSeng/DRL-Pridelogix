# Stage 2 — Phase 1 Dispatch

**Goal:** Turn the generated stream into a safe online dispatch simulation using the same resource and cost rules as the existing calendar.

**Architecture:** `SchedulingProblem` builds a bounded set of feasible assignments and a deferral choice. Assignments reserve both dock and crew through the buffer; urgent jobs sort first. The stream environment retains committed reservations across later waves in the same shift.

**Tech stack:** Python 3.12, Pydantic domain models, shared scheduler, Gymnasium actions.

**Spec:** User's staged request and the warehouse, action, reward, and urgency definitions in `model_training/README.md`.

## Constraints

- Preserve vehicle-to-dock compatibility, crew availability, service duration, outbound preparation, ETA windows, shift boundaries, and the configured dock/crew buffer.
- Candidate actions use the shared nine-slot shape; include a deferral for the first urgent-first pending booking.
- Invalid policy outputs must fall back safely and be counted.
- Keep this stage independent of PPO/DQN training.

## Files

- `pridelogix/domain.py` — urgent booking fields and shared scheduling inputs.
- `pridelogix/scheduler.py` — dispatch tasks, candidate generation, reservations, cost and observation features.
- `model_training/environment.py` — apply assignments to the current wave and retain them across subsequent releases.
- `tests/test_stage1.py` — buffer, preparation, deferral, compatibility, invalid-policy, booking and schedule integration checks.
- `tests/test_stream.py` — reveal timing, committed reservation retention, carry-over, and episode conservation.

## Test first and acceptance

- [x] Verify dock and crew remain unavailable through the full buffer.
- [x] Verify outbound preparation starts before service and later ETA updates leave same-shift committed assignments fixed.
- [x] Verify infeasible work is deferred and never overbooks a resource.
- [x] Verify incompatible docks are avoided and invalid policy choices use the safe fallback.
- [x] Run `.venv/bin/python -m unittest discover -s tests -p test_stage1.py -v` — 12 tests passed.
- [x] Run `.venv/bin/python -m unittest discover -s tests -p test_stream.py -v` — 5 tests passed.
- [x] Record output and commit this stage before Stage 3.

## Review focus

- Service plus buffer must fit wholly within the shift.
- Crew preparation can overlap neither a crew block nor a prior crew reservation.
- A later ETA amendment cannot move an assignment already committed in the shift.
- Urgent deferral and lateness costs must remain higher than their regular counterparts.
