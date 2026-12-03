# PrideLogix staged inbound study

[Simulator settings and policy interface](../README.md)

Each stage was checked before the next one started. The commands below run from the repository root using Python 3.12.

| Stage | Verification and evidence |
| --- | --- |
| [1. Simulator](stage-1-simulator.md) | `.venv/bin/python -m unittest discover -s tests -p test_inbound_simulator.py -v` — calendar boundaries, draft routing, staffing and duration, priority, and seeded stream. |
| [2. Dispatch](stage-2-phase-1-dispatch.md) | `.venv/bin/python -m unittest discover -s tests -p test_inbound_dispatch.py -v` — worker contention, completion and buffer, yard queue, and Saturday cutoff. |
| [3. Baselines](stage-3-baselines.md) | `.venv/bin/python -m unittest discover -s tests -p test_inbound_baselines.py -v`, followed by five matched three-year runs per policy. [Dispatch baseline evidence](../results/stage3-baselines.csv) |
| [4. Booking](stage-4-phase-2-booking.md) | `.venv/bin/python -m unittest discover -s tests -p test_inbound_booking.py -v`, followed by matched replays with fixed booking recommendations. [Booking baseline evidence](../results/stage4-booking-baselines.csv) |
| [5. Training](stage-5-training.md) | `.venv/bin/python -m unittest discover -s tests -p test_inbound_learning.py -v`, then `.venv/bin/python -m model.experiment train --jobs 4` and `.venv/bin/python -m model.experiment evaluate --jobs 4`. |

The representative replay is `.venv/bin/python -m model.experiment simulate --seed 42`. See the [simulation summary](../results/simulation-summary.json), [monthly demand](../results/simulation-monthly.csv), [calendar audit excerpt](../results/calendar-audit.csv), and [dispatch trace excerpt](../results/dispatch-trace.csv). To reproduce both baseline reports, run `.venv/bin/python -m model.experiment baseline`.

The calendar demonstration is a separate A* application. The policy export is kept offline for future testing.

## Verified study results

- The representative replay covered 939 operating days and 8,148 inbound requests. It recorded 3,449 completions, 4,699 missed requests, and zero physical violations.
- The first joint PPO attempt exceeded the training decision cap because an unchanged waitlist entry returned at every booking wave. A regression test confirmed that future waitlists now return at their requested date's opening. Dependent baseline and simulation checks were repeated before retraining.
- All 20 final training runs reached 100,352 decisions and completed at least two full three-year streams. The validation run produced 63 rows. The final held-out run produced 30 rows across five matched streams and six comparators.
- Regressions from the final code review verify blocked urgent jobs in A*, opening revalidation of active bookings, staff shortages during active work, and rebuilding schedules cached by legacy policies. The full suite passed 29 tests. The calendar was also verified in Chrome with synthetic bookings and the A* baseline.

| Policy | Mean per-stream P90 wait | Overall completion | Urgent completion |
| --- | ---: | ---: | ---: |
| A* | 60 min | 40.76% | 16.56% |
| Joint PPO, seed 14 | 198 min | 22.69% | 12.04% |
| Joint DQN, seed 12 | 51 min | 34.41% | 17.04% |

Neither joint checkpoint met the promotion criteria. The [held-out benchmark](../results/benchmark-summary.csv) and [learning curves](../results/learning-curves.png) include both trained phases. The local offline copies are [PPO](../models/inbound/ppo.zip) and [DQN](../models/inbound/dqn.zip), with JSON manifests and verified checksums.
