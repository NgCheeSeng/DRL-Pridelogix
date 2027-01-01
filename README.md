# DRL-Pridelogix · Deep Reinforcement Learning for Warehouse Inbound Staffing

**XMUM Deep Reinforcement Learning Coursework Submission (`XMUM.OAA - 100/2/8-V3.0`) · Team: `DRL-Pridelogix`**

A reproducible, library-first Deep Reinforcement Learning (DRL) framework and interactive visual manager workspace for **two-phase sequential inbound manpower scheduling** at a single-bay logistics warehouse (**PrideLogix**, Malaysia).

- **Complete Rubric Submission Package:** [`submission/DRL-Pridelogix/`](submission/DRL-Pridelogix/README.md) (native Word `.docx` + print-verified PDF technical report + Appendices A & B, 5-page CVPR/NeurIPS visual poster, 300-DPI figures, verified checkpoints, and importable demo SQLite files)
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

Pass the same `$run` to the evaluator. To verify an archived run, set `$run` to the extracted run directory containing the checkpoints and checksums. A full run verifies 40 held-out replays. The evaluator validates the SQLite histories and writes the refreshed figures and tables into the run directory.

```powershell
& $py -B evaluate.py --run $run --dataset $worlds --importable $histories
if ($LASTEXITCODE -ne 0) { throw "Evaluation failed for $run" }
& $py -B -m unittest discover -s tests -v
```

---

## 4. Visual Manager Workspace & Hot-Plug DRL Demo

The full redesigned **PrideLogix Visual Manager Workspace** (synced with `Pridelogix-App` commits `84f15e8` & `4cef6d6`: weekly Shift Work calendar, compact Roster & Staffing, 2-week PPO+/DQN+ + 24-month Advance Planning, 3-tab Client Analysis, and Operations Settings with **Hot-Plug DRL Model Upload**, **Future-Arrival Archive Guard**, and **One-Click Online Database Backup & Restore**) runs directly from this repo:

```powershell
$py = '.\.venv\Scripts\python.exe'
# Verify built-in Pridelogix-App PPO+ parity & OR-Tools CP-SAT solver
& $py -B -m pridelogix.backend.packaging.launcher --check-inference

# Launch the interactive visual manager workspace with a normal or delay-storm operations log
$profile = Join-Path $env:LOCALAPPDATA ("PrideLogix-Demo-" + [guid]::NewGuid().ToString("N"))
& $py -B -m pridelogix.backend.packaging.launcher --data-dir $profile --import-history data\importable_sqlite\demo_delay_storm_24401.sqlite
```

Inside **Operations Settings → DRL staffing model (Hot-Plug)** (in either this workspace or standalone `Pridelogix-App`), you can drag-and-drop any verified checkpoint from `model/artifacts/coursework-models/checkpoints/` (`ppo-on-15.zip`, `dqn-on-14.zip`, `ppo-off-11.zip`, `dqn-off-15.zip`) to hot-swap between `PPO+` and `DQN+` live without restarting. *(All 12 `.sqlite` files in `data/importable_sqlite/` also import directly into standalone `Pridelogix-App`.)*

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
│   │   ├── ppo-plus/                  # Built-in drop-in reference matching Pridelogix-App (ppo-on-13.zip)
│   │   └── coursework-models/         # Ready-to-hot-plug 10-world checkpoints (ppo-on-15, dqn-on-14, off)
│   ├── staffing/                      # Unified 43-feature DRL domain (env, agents, baselines, policy, data,
│   │   │                              # simulation, evaluation, forecasting, coursework)
│   └── forecasting/                   # Live causal outlook (synced with Pridelogix-App) + Conformal P90 backtest
├── pridelogix/ & website_deployment/  # Synced Pridelogix-App backend, OR-Tools CP-SAT & redesigned React UI
├── database/templates/                # Blank PrideLogix operations-log template (.sqlite)
├── data/
│   ├── synthetic/coursework-v4/       # 38 immutable SQLite+CSV worlds (gitignored; regenerated via worlds.py)
│   └── importable_sqlite/             # 12 validated pridelogix.history.1 .sqlite logs (10 training + 2 stress)
├── results/coursework-study/          # 20 trained checkpoints, manifests, CSVs, SHA256SUMS.txt & 6 figures
├── submission/DRL-Pridelogix/         # Complete XMUM.OAA - 100/2/8-V3.0 rubric deliverables (.docx/.pdf report, 5-page poster, figures, artifacts)
├── docs/                              # Internal team technical notes, study report, discussion deck & archived plans (01–12)
└── tests/                             # 45 automated core DRL, causality, physics, CP-SAT, hot-plug & backup/restore tests (8 modules)
```

## 6. Data Privacy & Limitations (Malaysia PDPA 2010)

All training, validation, evaluation, and importable SQLite datasets are **100% synthetic** (`Synthetic Client C001..C028`), containing zero real customer names, contact details, or proprietary OMS identifiers (enforced programmatically in `model/forecasting/models.py` and `tests/test_forecasting_outlook.py`). Results validate algorithmic behavior under calibrated physical assumptions; real-world wage calibration, empirical stage timing, and live shadow testing with PrideLogix management are required prior to autonomous operational deployment.
