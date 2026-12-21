# Offline research

[Run the V4 study](../README.md) · [Evidence guide](../plans/05-training-and-verification.md) · [Notebook views](../notebooks/)

`staffing_v4.data` freezes scenarios before decisions. Its ledger reconstructs what is known at a cutoff. `forecasting` produces monthly issues. `simulation` owns the one-bay clock. `env.py` exposes the two phases and legal masks. `agents.py` adapts the existing SB3 learners and `baselines.py` defines controls. `evaluation` selects on validation worlds, scores paired comparisons and audits saved traces.

The initial V4 study remains in the ignored historical results folder. Use its matching external source snapshot for historical verification. [Recovery details](../docs/v4-verification.md).
