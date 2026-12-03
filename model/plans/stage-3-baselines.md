# Stage 3 — A* and feasible random

**Scope.** Compare rolling A* and random on the dispatch interface with identical fixed booking inputs.

- Bound A* at 128 expansions per decision. Use current ready jobs and conservative release estimates. Draw random choices from feasible actions with a separate seed.
- Freeze the five held-out scenario seeds and retain per-stream metrics and the search-budget counter.

**Check.** Compare paired bookings, urgent jobs, operating days, and peak days. Check zero violations, complete outcome accounting, and deterministic results apart from execution timing.
