# PrideLogix research and application integration

DRL-Pridelogix contains the synthetic warehouse simulation, forecasting backtests, and staffing policy training. [Pridelogix-App](https://github.com/NgCheeSeng/Pridelogix-App) owns the Windows workspace, live scheduling, and operational data.

## Data and results

| Path | Purpose |
| --- | --- |
| `data/synthetic/coursework-v4/` | Seeded simulator worlds for training, validation, and held-out replay. The full study uses 38 worlds. |
| `data/importable_sqlite/` | Twelve validated operations histories for the Windows demo and the rolling conformal forecast backtests. |
| `results/<run>/` | Run checkpoints, protocol, CSV evidence, figures, and a copy of the report. |
| `docs/pridelogix-evaluation-<run>.md` | Verification results, selected checkpoints, held-out and stress comparisons, dispatch, and forecast tables. |

The policy uses direct CatBoost forecasts and chooses `COMMIT` and `REVISE` headcounts. The simulator applies the dispatch rule separately. The rolling conformal backtests use chronological SQLite histories to measure forecast coverage.

## Export a verified policy

Set `$py`, `$run`, `$worlds`, and `$histories` as shown in the [research Quickstart](../README.md#3-quickstart--one-command-reproducible-evaluation), then run this command against a complete full study.

```powershell
$bundle = Join-Path $run 'pridelogix-coursework-models.zip'
& $py -B evaluate.py --run $run --dataset $worlds --importable $histories --export $bundle
```

The export uses a new ZIP path. It includes the four validation-selected checkpoints, `manifest.json`, their SHA-256 digests, and the matching `protocol.json`. The coursework model uses the 43-feature `v4.two-phase.1` contract and the direct count mask `0..limit`. The protocol carries the matching reward scale and feature definitions.

To try the export, open **Operations Settings → DRL Staffing Model** in the [demo workspace](pridelogix-inbound-console.md) and upload the bundle. Live staff availability and manager overrides can affect app decisions.
