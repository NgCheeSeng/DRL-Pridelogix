# Stage 2 — Dispatch confirmed inbound jobs

**Scope.** Schedule observed arrivals against the fixed booking decision, daily worker pool, dock eligibility, and staged container capacity.

- Offer up to two assignments per feasible job for the four highest-priority jobs, plus hold. Use the latest known inputs and P90 plus buffer to check the shift.
- Hold the dock and assigned workers through actual service and buffer. Update the outside queue when a holding place clears. Keep actual service times outside the policy input.
- Verify with a scripted priority-first driver before adding A* or random.

**Check.** Run confirmed-job fixtures for worker contention, a fifth container, real release timing, and a late Saturday arrival. Preserve the observed assignment trace.
