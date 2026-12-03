# Stage 5 — PPO and DQN training and offline export

**Scope.** Train the two algorithms after the four environment checks. Run dispatch-only experiments before joint booking and dispatch. Preserve the 189-feature, nine-slot contract in the exported manifests.

- Use five training seeds per algorithm and phase. Start at 100,352 decisions and require at least two completed three-year streams.
- Nominate checkpoints on three independent validation streams. Replay five matched held-out streams with A*, feasible random, and both learned phases.
- Compare P90 gate-to-service waiting, overall and urgent completion, and hard constraints. Save one validation-selected joint checkpoint per algorithm for future testing.

**Check.** Run the Gymnasium checks, verify manifest checksums and inference, and confirm matched inputs and complete outcome accounting. The demo calendar uses its independent A* scheduler.
