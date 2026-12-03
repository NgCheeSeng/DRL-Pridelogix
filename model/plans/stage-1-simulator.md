# Stage 1 — Synthetic inbound simulator

**Scope.** Establish the MYT operating calendar, six-to-ten-worker roster, synthetic demand, duration estimates, and explainable priority score before dispatch is introduced.

- Use the 08:00 openings, 18:00 weekday closes, 16:00 Saturday close, Sunday closure, and Monday draft publication.
- Store P10/P50/P90 dock estimates by vehicle, size, cargo, handling, and assigned workers. Keep the dock-work buffer separate.
- Sample three years of ordinary and urgent arrivals, sudden peaks, and future-week requests. Keep random generation independent of policy decisions.

**Check.** Run the simulator fixture tests. Verify deterministic replay, Saturday and Sunday boundaries, roster bounds, draft publication, duration changes with staffing and load, and priority ties.
