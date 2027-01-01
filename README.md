# DRL-Pridelogix · Deep Reinforcement Learning for Warehouse Inbound Staffing

**XMUM Deep Reinforcement Learning Coursework Submission (`XMUM.OAA - 100/2/8-V3.0`) · Team: `DRL-Pridelogix`**

A reproducible Deep Reinforcement Learning (DRL) study of two-phase inbound manpower scheduling at PrideLogix’s single-bay warehouse in Malaysia. The [separate Windows app](https://github.com/NgCheeSeng/Pridelogix-App) provides the manager workspace.

- [Full clean-clone evaluation](docs/pridelogix-evaluation-replication-f4154ad88a2644ffa35e9e8e7d88725f.md)
- **Verified Evaluation Tables:** [`results/coursework-study/evaluation_tables.md`](results/coursework-study/evaluation_tables.md)
- **Internal Team Technical Discussion:** [`docs/`](docs/coursework-study-report.md) (includes archived iteration plans in [`docs/archived/plans/`](docs/archived/plans/README.md))

---

## 1. Business Problem & Three-Layer Decision Architecture

At PrideLogix's single-bay inbound receiving dock (3 internal yard slots, 1–10 workers, power-law crew pace $(n/4)^{0.65}$), the warehouse manager makes **two coupled sequential staffing decisions per operating shift** under arrival, customs-delay, and attendance uncertainty:

1. **Phase 0 — `COMMIT` (prior operating close):** Commit regular shift headcount $a_t^{\text{commit}} \in [0, \text{cap}_t]$ before overnight attendance is known.
2. **Phase 1 — `REVISE` (08:00 MYT opening):** After actual absences $b_t$ and offered reserve pool $o_t$ are disclosed, call $a_t^{\text{revise}} \in [0, \min(o_t, \text{cap}_t - (a_t^{\text{commit}} - b_t))]$ reserve workers at a $1.25\times$ wage premium.

The system integrates three complementary, library-first layers:

```text
Causal History (SQLite, recorded_at <= as_of)
  ├──► 1. Monthly Demand Forecaster (CatBoost MultiQuantile + Causal Conformal P90)
  ├──► 2. Two-Phase DRL Staffing Policy (sb3-contrib MaskablePPO & SB3 MaskableDoubleDQN)
  │         • 43 strictly causal features (v4.two-phase.1), exact legal action masking (0..limit)
  │         • Telescoping SLA-first reward: R_t = L_{t-1} - L_t,  L = B + C / (C + K),  γ = 1.0
  └──► 3. OR-Tools CP-SAT Commitment Safeguard (crew_scheduler.py)
            • Verifies single-bay + parallel post-unload feasibility; minimally increases crew if needed
```

---

## 2. Verified Key Results (10 Training Worlds · 144k Steps · 5 Seeds)

Trained on **10 disjoint synthetic worlds** (**8 normal + 2 delay-enriched**, 20 warehouse-years) for `144,000` transitions across **5 independent seeds (`11–15`) × 4 DRL configurations = 20 checkpoints** (`61/61` SHA-256 digests verified, `40/40` fresh-load deterministic rollouts reproduced bit-for-bit, **`0` hard constraint violations** across every policy and regime):

### Held-Out Normal (5 Unseen Worlds `24301–24305`) & All-5-Seed Reliability

| Policy | 48h Breaches / Yr | 48h SLA (%) | Weighted Staff-Hours | Lorry Turnaround (min) | Mean `C6` Cost |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **Random** (feasible masked) | 80.20 ± 38.57 | 71.52 ± 11.14 | 13,459.6 ± 419.0 | 1,268.5 | 368,953.9 |
| **Fixed-4** (static company rule) | 43.00 ± 16.87 | 84.77 ± 4.22 | 11,948.2 ± 59.6 | 723.2 | 233,288.7 |
| **Booking** (reactive today-only) | 11.60 ± 1.95 | 95.80 ± 0.68 | **9,217.3 ± 1,019.5** | 462.3 | 156,683.3 |
| **Forecast** (workload heuristic) | 6.20 ± 1.64 | 97.79 ± 0.42 | 12,207.4 ± 515.9 | 366.8 | **154,532.8** |
| **MaskableDoubleDQN (Forecast)** *(selected)* | 6.00 ± 3.24 | 97.91 ± 0.99 | 16,533.0 ± 469.2 | 313.6 | 168,578.9 |
| **MaskablePPO (Forecast)** *(selected / +CP-SAT)* | 6.20 ± 1.30 | 97.79 ± 0.23 | 17,351.6 ± 1,059.9 | **311.1** | 172,707.1 |
| **MaskablePPO (No-Forecast)** *(selected)* | 5.20 ± 2.59 | 98.18 ± 0.77 | 23,772.6 ± 121.1 | 242.6 | 196,414.4 |
| **Maximum** (upper compliance bound) | **4.80 ± 2.17** | **98.31 ± 0.63** | 24,028.6 ± 185.7 | 239.5 | 197,299.4 |

*All-5-Seeds Held-Out Mean ± SD (25 world-seed evaluations per config):* `MaskablePPO (No-Forecast)` = `5.80 ± 0.58` breaches (`97.95 ± 0.20%`); `MaskableDoubleDQN (No-Forecast)` = `6.32 ± 0.52` (`97.77 ± 0.20%`); `MaskablePPO (Forecast)` = `6.48 ± 1.06` (`97.74 ± 0.35%`); `MaskableDoubleDQN (Forecast)` = `7.00 ± 1.08` (`97.52 ± 0.39%`).

### Escalating Delay Cascade & Peak-Demand Stress (5 Unseen Worlds per Regime)

| Policy | Normal | Delay Storm (28% customs + late gates) | Overload 1.6× | Overload 2.0× | Compound Shock (1.6× + delays + absences) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **Fixed-4** | 43.0 (84.8%) | **75.8 (76.0%)** | **206.4 (52.3%)** | **411.6 (22.1%)** | **237.2 (45.7%)** |
| **Booking** | 11.6 (95.8%) | 13.8 (95.6%) | 25.2 (94.5%) | 84.2 (85.0%) | 33.2 (92.8%) |
| **Forecast** | 6.2 (97.8%) | 7.8 (97.5%) | 23.8 (94.9%) | 83.6 (85.1%) | 31.0 (93.4%) |
| **MaskableDoubleDQN (Forecast)** | 6.0 (97.9%) | **5.8 (98.1%)** | 21.4 (95.4%) | 87.0 (84.5%) | 28.2 (94.0%) |
| **MaskablePPO (Forecast)** | 6.2 (97.8%) | 6.6 (97.9%) | **21.2 (95.5%)** | 86.6 (84.6%) | 28.2 (94.0%) |
| **MaskablePPO (Forecast) + CP-SAT** | 6.2 (97.8%) | 6.6 (97.9%) | — | — | **27.2 (94.3%)** |
| **Maximum** | 4.8 (98.3%) | 4.6 (98.5%) | 19.4 (95.9%) | 79.2 (85.9%) | 24.4 (94.9%) |

- **What delays cause:** Under a 28% customs-delay storm with late afternoon gate arrivals, static `Fixed-4` breaches jump **+76%** (`43.0 → 75.8`, compliance falls to `76.0%`). Delay-aware `MaskableDoubleDQN+` cuts breaches by **92.3%** vs. `Fixed-4` and **25.6%** vs. `Forecast` (`5.8` vs. `7.8`).
- **Physical bay ceiling:** At `2.0×` demand, even `Maximum` staffing hits `79.2` breaches (`85.9%`), quantifying where the single unloading bay—not labor—becomes the binding constraint.

---

## 3. Quickstart & One-Command Reproducible Evaluation

Use Windows PowerShell with Python 3.12 from the project root. A fresh Git clone needs to generate the 38 synthetic worlds and 12 SQLite histories. The preparation block reuses existing data directories.

### Prepare the inputs

```powershell
py -3.12 -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -r requirements-dev.txt
& $py -m pip check

$worlds = 'data\synthetic\coursework-v4'
$histories = 'data\importable_sqlite'

if (-not (Test-Path -LiteralPath $worlds)) {
    & $py -B -m model.staffing.coursework.worlds --out $worlds
}
if (-not (Test-Path -LiteralPath "$worlds\bundle.json" -PathType Leaf)) {
    throw "Missing $worlds\bundle.json"
}
if (-not (Test-Path -LiteralPath $histories)) {
    & $py -B -m model.staffing.coursework.sqlite_export --dataset $worlds --out $histories
}
if (-not (Test-Path -LiteralPath "$histories\manifest.json" -PathType Leaf)) {
    throw "Missing $histories\manifest.json"
}
```

If you already installed the dependencies and generated the inputs, set `$py`, `$worlds`, and `$histories` as shown above and continue with training.

### Reproduce full training from scratch

The trainer requires a new output directory for every run. The checkout already contains the published tables in `results/coursework-study`. The command below chooses a unique run path for the 20 fits.

```powershell
$env:OMP_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$run = Join-Path 'results' ('replication-' + [guid]::NewGuid().ToString('N'))
& $py -B -u -m model.staffing.coursework.study --dataset $worlds --out $run --importable $histories --workers 8
if ($LASTEXITCODE -ne 0) { throw "Training failed for $run" }
```

### Verify the completed run

Pass the same `$run` to the evaluator. To verify an archived run, set `$run` to the extracted run directory containing the checkpoints and checksums. A full run checks 40 held-out replays. The evaluator prints the report path after writing the detailed checks and tables to `docs/pridelogix-evaluation-<run-name>.md`. The run directory keeps its figures and a copy of the Markdown report.

```powershell
& $py -B evaluate.py --run $run --dataset $worlds --importable $histories
if ($LASTEXITCODE -ne 0) { throw "Evaluation failed for $run" }
& $py -B -m unittest discover -s tests -v
```

---

## 4. Windows application and demo

Use the [inbound console guide](docs/pridelogix-inbound-console.md) to run the standalone Windows app with synthetic histories. The [integration guide](docs/pridelogix-integration.md) explains SQLite import and policy export. The [manager backend guide](docs/pridelogix-manager-backend.md) points to the application’s operating instructions.

---

## 5. Repository Structure

```text
DRL-Pridelogix/
├── evaluate.py                        # One-command verifier, held-out replay & 300-DPI chart generator
├── config/
│   ├── coursework.toml                # Expanded 38-world split, delay/stress regimes & 144k training budget
│   ├── warehouse.toml                 # Single-bay physics, crew pace α=0.65, 4-worker reference durations
│   └── {synthetic,training,forecasting}.toml
├── model/
│   ├── artifacts/
│   │   └── ppo-plus/                  # Frozen Pridelogix-App reference (ppo-on-13.zip)
│   ├── staffing/                      # Unified 43-feature DRL domain (env, agents, baselines, policy, data,
│   │   │                              # simulation, evaluation, forecasting, coursework)
│   └── forecasting/                   # Live causal outlook (synced with Pridelogix-App) + Conformal P90 backtest
├── pridelogix/                        # Research warehouse rules, crew solver, and offline history validation
├── database/templates/                # Blank PrideLogix operations-log template (.sqlite)
├── data/
│   ├── synthetic/coursework-v4/       # 38 immutable SQLite+CSV worlds (gitignored; regenerated via worlds.py)
│   └── importable_sqlite/             # 12 validated pridelogix.history.1 .sqlite logs (10 training + 2 stress)
├── results/coursework-study/          # Published benchmark tables and figures
├── docs/                              # Evaluation reports, application guides, discussion deck, and archived plans
└── tests/                             # Research, simulation, forecasting, and history validation tests
```

## 6. Data Privacy & Limitations (Malaysia PDPA 2010)

All training, validation, evaluation, and importable SQLite datasets are **100% synthetic** (`Synthetic Client C001..C028`), containing zero real customer names, contact details, or proprietary OMS identifiers (enforced programmatically in `model/forecasting/models.py` and `tests/test_forecasting_outlook.py`). Results validate algorithmic behavior under calibrated physical assumptions; real-world wage calibration, empirical stage timing, and live shadow testing with PrideLogix management are required prior to autonomous operational deployment.
