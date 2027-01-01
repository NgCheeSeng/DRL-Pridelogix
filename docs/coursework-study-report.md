# PrideLogix Inbound Staffing — Verified Expanded Coursework Study Report

This document records the original benchmark. See the [clean-clone evaluation](pridelogix-evaluation-replication-f4154ad88a2644ffa35e9e8e7d88725f.md) for the reproduced study and the [Quickstart](../README.md#3-quickstart--one-command-reproducible-evaluation) for the current verification command.

**Team:** `DRL-Pridelogix` · **Contract:** `v4.two-phase.1` (43 causal features, `0..limit` legal mask, $\gamma = 1.0$) · **Training Cost Scale:** $K = 300{,}265.34$

## 1. Study Provenance & Verification

- **Disjoint World Splits** (`config/coursework.toml`, 38 synthetic worlds, `bundle_sha256 = 42077b0d49d8...`):
  - **Training (10 worlds = 20 warehouse-years):** 8 normal (`24101–24108`) + 2 delay-enriched (`24109–24110`: $1.15\times$ volume, $20\%$ customs delays, $+30\text{–}180\text{ min}$ late gates, $15\%$ disruption).
  - **Validation (3 worlds):** 2 normal (`24201–24202`) + 1 delay-enriched (`24203`).
  - **Unseen Held-Out Evaluation & Stress (25 worlds = 5 per regime):** Normal (`24301–24305`), Delay Storm (`24401–24405`: $28\%$ customs delays + $+60\text{–}240\text{ min}$ late gates), Overload $1.6\times$ (`24501–24505`), Severe Surge $2.0\times$ (`24601–24605`), Compound Perfect Storm (`24701–24705`: $1.6\times$ + $25\%$ customs delays + late gates + $25\%$ absences + 4h pickup lag).
- **Library-First DRL Training:** `sb3-contrib` `MaskablePPO` and SB3-backed `MaskableDoubleDQN`, trained for **144,000 transitions × 5 seeds (`11–15`) × 4 configs = 20 checkpoints** (`21m 30s` across 8 CPU workers).
- **Independent Verification (`python evaluate.py`):** **61/61 SHA-256 digests verified**, **40/40 fresh-load deterministic held-out Normal + Delay-Storm rollouts reproduced bit-for-bit**, **`0` hard constraint violations**, **12/12 importable `pridelogix.history.1` `.sqlite` operations logs validated**, and **114/114 unit/integration tests passing** (including live hot-plugging of `ppo-on-15.zip` and `dqn-on-14.zip`).
- **Selected Validation Checkpoints:** `ppo-off-11`, `ppo-on-15`, `dqn-off-15`, `dqn-on-14` (alongside frozen `Pridelogix-App` reference `ppo-on-13.zip`, SHA-256 `c1cbe43a...`).

## 2. All-5-Seeds Held-Out Summary (Mean ± SD Across 5 Independent Seeds)

| Cohort | Algorithm | Forecast | 48h Breaches | Compliance (%) | Weighted Staff-Hours | Mean `C6` Cost | Hard Violations |
| :--- | :--- | :---: | ---: | ---: | ---: | ---: | ---: |
| Normal | MaskablePPO | Off | 5.80 ± 0.58 | 97.95 ± 0.20 | 20,410.2 ± 2,533.3 | 192,255.6 ± 16,189.1 | 0 |
| Normal | MaskableDoubleDQN | Off | 6.32 ± 0.52 | 97.77 ± 0.20 | 16,814.5 ± 1,106.6 | 178,097.2 ± 4,472.7 | 0 |
| Normal | MaskablePPO | On | 6.48 ± 1.06 | 97.74 ± 0.35 | 20,547.8 ± 2,123.5 | 189,383.8 ± 11,624.0 | 0 |
| Normal | MaskableDoubleDQN | On | 7.00 ± 1.08 | 97.52 ± 0.39 | 16,598.5 ± 2,123.9 | 182,323.0 ± 10,824.1 | 0 |
| Delay Storm | MaskablePPO | Off | 5.80 ± 1.21 | 98.16 ± 0.39 | 21,881.5 ± 1,600.6 | 258,517.0 ± 4,923.6 | 0 |
| Delay Storm | MaskableDoubleDQN | Off | 6.00 ± 0.62 | 98.09 ± 0.19 | 18,886.7 ± 769.2 | 251,752.5 ± 3,515.5 | 0 |
| Delay Storm | MaskableDoubleDQN | On | 6.04 ± 0.38 | 98.08 ± 0.13 | 19,098.1 ± 788.4 | 252,265.2 ± 4,114.8 | 0 |
| Delay Storm | MaskablePPO | On | 6.88 ± 1.12 | 97.82 ± 0.36 | 21,755.5 ± 1,253.6 | 257,060.3 ± 5,107.0 | 0 |

## 3. Held-Out Normal Paired Comparison (5 Unseen Worlds: `24301–24305`)

| Policy | 48h Breaches | Compliance (%) | Weighted Staff-Hours | Lorry Turnaround (m) | Same-Day (%) | Mean `C6` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| Maximum | **4.80 ± 2.17** | **98.31 ± 0.63** | 24,028.6 ± 185.7 | **239.5 ± 61.5** | **77.7** | 197,299.4 |
| App-V4 PPO+ (Transferred) | 5.20 ± 1.64 | 98.15 ± 0.44 | 21,909.6 ± 162.4 | 253.9 ± 69.0 | 75.8 | 187,901.0 |
| MaskablePPO (No-Forecast) | 5.20 ± 2.59 | 98.18 ± 0.77 | 23,772.6 ± 121.1 | 242.6 ± 64.3 | 76.8 | 196,414.4 |
| MaskableDoubleDQN (No-Forecast) | 5.80 ± 2.86 | 97.95 ± 0.93 | 17,046.4 ± 380.8 | 335.7 ± 76.4 | 66.8 | 176,695.0 |
| MaskableDoubleDQN (Forecast) | 6.00 ± 3.24 | 97.91 ± 0.99 | 16,533.0 ± 469.2 | 313.6 ± 77.0 | 69.8 | 168,578.9 |
| Forecast Heuristic | 6.20 ± 1.64 | 97.79 ± 0.42 | 12,207.4 ± 515.9 | 366.8 ± 81.3 | 66.5 | **154,532.8** |
| MaskablePPO (Forecast) / +CP-SAT | 6.20 ± 1.30 | 97.79 ± 0.23 | 17,351.6 ± 1,059.9 | 311.1 ± 50.1 | 74.1 | 172,707.1 |
| Booking Heuristic | 11.60 ± 1.95 | 95.80 ± 0.68 | **9,217.3 ± 1,019.5** | 462.3 ± 55.7 | 61.8 | 156,683.3 |
| Fixed-4 | 43.00 ± 16.87 | 84.77 ± 4.22 | 11,948.2 ± 59.6 | 723.2 ± 195.7 | 50.8 | 233,288.7 |
| Random | 80.20 ± 38.57 | 71.52 ± 11.14 | 13,459.6 ± 419.0 | 1,268.5 ± 533.5 | 43.0 | 368,953.9 |

## 4. Stress Regimes, Sensitivity, Dispatch & Forecasting Summary

- **Delay Storm (`28%` customs + late gates):** `Fixed-4` jumps to `75.8` breaches (`76.0%`), `Booking` to `13.8` (`95.6%`), `Forecast` to `7.8` (`97.5%`), whereas `MaskableDoubleDQN (Forecast)` holds `5.8` (`98.1%`) and `MaskablePPO (No-Forecast)` holds `5.0` (`98.4%`).
- **Overload & Compound Shocks:** At `1.6×` overload `Fixed-4` collapses (`206.4`, `52.3%`) while `MaskablePPO (Forecast)` maintains `21.2` (`95.5%`). At `2.0×`, single-bay capacity binds even for `Maximum` (`79.2`, `85.9%`), vs. `Fixed-4` at `411.6` (`22.1%`). Under `Compound Shock`, layering the OR-Tools **CP-SAT Commitment Safeguard** onto `MaskablePPO (Forecast)` further lowers breaches from `28.2 → 27.2` (`94.3%`) vs. `Fixed-4`'s `237.2` (`45.7%`).
- **Single-Factor Ablations:** Under daily 3-worker `absences`, `MaskablePPO (Forecast)` (`23.4` breaches) beats `Forecast` (`27.0`), `DoubleDQN+` (`33.8`), `Booking` (`40.4`), and `Fixed-4` (`149.2`).
- **Dispatch Control:** Priority dispatch reduces `MaskablePPO (Forecast)` lorry turnaround from `329.0 → 311.1 min` (`-17.9 min/lorry`) and cuts `C6` by `3,801`.
- **Forecasting Backtest:** On normal worlds, CatBoost achieves the lowest RMSE (`31.32h` vs. Mean `38.09h`, Seasonal `33.35h`) and highest P90 coverage (`83.3%`). Under severe OOD surges (`1.6×–2.0×`), static tree models under-predict shift amplitude (`RMSE = 79–122h`), explaining why forecast-ablated PPO stays resilient on OOD volume shocks while forecast-enabled PPO/DQN save `27–31%` staff-hours on normal operations.
- Full figures: `results/coursework-study/figures/fig1..fig6.png` and `submission/DRL-Pridelogix/`.
