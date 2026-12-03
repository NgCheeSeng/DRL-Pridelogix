# Stage 4 — Booking recommendations and review

**Scope.** Add within-default admission, alternate dates, exception review, and waitlist to the simulator. Use fixed booking decisions to produce comparable A* and random results before training.

- Keep three containers and five lorries per date as defaults. Simulate approval, decline, and timeout at 70%, 20%, and 10%. Review confirmed customer-facing changes and recheck capacity before applying approval.
- Allow one approved excess booking across both pools. Publish an accepted current-week booking and log a later-week booking in its draft.

**Check.** Exercise fourth-container and sixth-lorry review candidates, competing approvals, declines, timeouts, alternate dates, and draft publication. Re-run both baselines across the same five input streams.
