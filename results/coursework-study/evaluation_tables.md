# DRL-Pridelogix Verified Evaluation Tables

- **Contract**: `v4.two-phase.1` (43 causal features, `0..limit` legal mask, `gamma = 1.0`, `K = 300,265.34`)
- **Training Data**: 10 disjoint worlds (8 normal + 2 delay-enriched), `144,000` transitions × 5 seeds (`[11, 12, 13, 14, 15]`) × 4 configs = 20 checkpoints
- **Selected Checkpoints**: `{'dqn-0': 'dqn-off-15', 'dqn-1': 'dqn-on-14', 'ppo-0': 'ppo-off-11', 'ppo-1': 'ppo-on-15'}`

## 1. All-5-Seeds Held-Out Summary (Mean ± SD Across 5 Independent Training Seeds)

| Cohort | Algorithm | Forecast | 48h Breaches | Compliance (%) | Weighted Staff-Hours | Mean C6 Cost | Hard Violations |
| --- | --- | :---: | ---: | ---: | ---: | ---: | ---: |
| delay_storm | MaskableDoubleDQN | Off | 6.00 ± 0.62 | 98.09 ± 0.19 | 18,886.7 ± 769.2 | 251,752.5 ± 3,515.5 | 0 |
| delay_storm | MaskableDoubleDQN | On | 6.04 ± 0.38 | 98.08 ± 0.13 | 19,098.1 ± 788.4 | 252,265.2 ± 4,114.8 | 0 |
| delay_storm | MaskablePPO | Off | 5.80 ± 1.21 | 98.16 ± 0.39 | 21,881.5 ± 1,600.6 | 258,517.0 ± 4,923.6 | 0 |
| delay_storm | MaskablePPO | On | 6.88 ± 1.12 | 97.82 ± 0.36 | 21,755.5 ± 1,253.6 | 257,060.3 ± 5,107.0 | 0 |
| normal | MaskableDoubleDQN | Off | 6.32 ± 0.52 | 97.77 ± 0.20 | 16,814.5 ± 1,106.6 | 178,097.2 ± 4,472.7 | 0 |
| normal | MaskableDoubleDQN | On | 7.00 ± 1.08 | 97.52 ± 0.39 | 16,598.5 ± 2,123.9 | 182,323.0 ± 10,824.1 | 0 |
| normal | MaskablePPO | Off | 5.80 ± 0.58 | 97.95 ± 0.20 | 20,410.2 ± 2,533.3 | 192,255.6 ± 16,189.1 | 0 |
| normal | MaskablePPO | On | 6.48 ± 1.06 | 97.74 ± 0.35 | 20,547.8 ± 2,123.5 | 189,383.8 ± 11,624.0 | 0 |

## 2. Held-Out Normal Evaluation (5 Unseen Worlds: 24301–24305, Mean ± SD)

| Policy | 48h Breaches | Compliance (%) | Weighted Staff-Hours | Mean Lorry Turnaround (m) | Same-Day (%) | Mean C6 | Hard Viol. |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Maximum | 4.80 ± 2.17 | 98.31 ± 0.63 | 24,028.6 ± 185.7 | 239.5 ± 61.5 | 77.7 | 197,299.4 | 0 |
| App-V4 PPO+ (Transferred) | 5.20 ± 1.64 | 98.15 ± 0.44 | 21,909.6 ± 162.4 | 253.9 ± 69.0 | 75.8 | 187,901.0 | 0 |
| MaskablePPO (No-Forecast) | 5.20 ± 2.59 | 98.18 ± 0.77 | 23,772.6 ± 121.1 | 242.6 ± 64.3 | 76.8 | 196,414.4 | 0 |
| MaskableDoubleDQN (No-Forecast) | 5.80 ± 2.86 | 97.95 ± 0.93 | 17,046.4 ± 380.8 | 335.7 ± 76.4 | 66.8 | 176,695.0 | 0 |
| MaskableDoubleDQN (Forecast) | 6.00 ± 3.24 | 97.91 ± 0.99 | 16,533.0 ± 469.2 | 313.6 ± 77.0 | 69.8 | 168,578.9 | 0 |
| Forecast | 6.20 ± 1.64 | 97.79 ± 0.42 | 12,207.4 ± 515.9 | 366.8 ± 81.3 | 66.5 | 154,532.8 | 0 |
| MaskablePPO (Forecast) | 6.20 ± 1.30 | 97.79 ± 0.23 | 17,351.6 ± 1,059.9 | 311.1 ± 50.1 | 74.1 | 172,707.1 | 0 |
| MaskablePPO (Forecast) + CP-SAT | 6.20 ± 1.30 | 97.79 ± 0.23 | 17,351.6 ± 1,059.9 | 311.1 ± 50.1 | 74.1 | 172,707.1 | 0 |
| Booking | 11.60 ± 1.95 | 95.80 ± 0.68 | 9,217.3 ± 1,019.5 | 462.3 ± 55.7 | 61.8 | 156,683.3 | 0 |
| Fixed-4 | 43.00 ± 16.87 | 84.77 ± 4.22 | 11,948.2 ± 59.6 | 723.2 ± 195.7 | 50.8 | 233,288.7 | 0 |
| Random | 80.20 ± 38.57 | 71.52 ± 11.14 | 13,459.6 ± 419.0 | 1268.5 ± 533.5 | 43.0 | 368,953.9 | 0 |

## 3. Escalating Delay & Demand Stress Regimes (Mean 48h Breaches / Compliance %)

| Policy | Normal | Delay Storm (28% customs + late gates) | Overload 1.6× | Overload 2.0× | Compound Shock (1.6× + delays + absences) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Maximum | 4.8 (98.3%) | 4.6 (98.5%) | 19.4 (95.9%) | 79.2 (85.9%) | 24.4 (94.9%) |
| MaskablePPO (Forecast) + CP-SAT | 6.2 (97.8%) | 6.6 (97.9%) | — | — | 27.2 (94.3%) |
| MaskablePPO (Forecast) | 6.2 (97.8%) | 6.6 (97.9%) | 21.2 (95.5%) | 86.6 (84.6%) | 28.2 (94.0%) |
| MaskablePPO (No-Forecast) | 5.2 (98.2%) | 5.0 (98.4%) | 20.2 (95.7%) | 84.6 (84.9%) | 26.2 (94.5%) |
| App-V4 PPO+ (Transferred) | 5.2 (98.2%) | 5.2 (98.4%) | 21.4 (95.4%) | 83.6 (85.1%) | 26.6 (94.4%) |
| MaskableDoubleDQN (Forecast) | 6.0 (97.9%) | 5.8 (98.1%) | 21.4 (95.4%) | 87.0 (84.5%) | 28.2 (94.0%) |
| MaskableDoubleDQN (No-Forecast) | 5.8 (97.9%) | 5.6 (98.2%) | 23.4 (95.0%) | 97.8 (82.4%) | 28.2 (94.0%) |
| Forecast | 6.2 (97.8%) | 7.8 (97.5%) | 23.8 (94.9%) | 83.6 (85.1%) | 31.0 (93.4%) |
| Booking | 11.6 (95.8%) | 13.8 (95.6%) | 25.2 (94.5%) | 84.2 (85.0%) | 33.2 (92.8%) |
| Fixed-4 | 43.0 (84.8%) | 75.8 (76.0%) | 206.4 (52.3%) | 411.6 (22.1%) | 237.2 (45.7%) |
| Random | 80.2 (71.5%) | 96.4 (69.5%) | 225.8 (47.7%) | 436.4 (17.1%) | 277.4 (36.3%) |

## 4. Controlled Single-Factor Sensitivity (Mean 48h Breaches Across 5 Worlds)

| Scenario | Fixed-4 | Booking | Forecast | DoubleDQN+ | PPO+ | Maximum |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| absences | 149.2 | 40.4 | 27.0 | 33.8 | 23.4 | 14.8 |
| closures | 44.8 | 14.0 | 8.6 | 8.4 | 8.6 | 7.2 |
| no_reserves | 49.0 | 15.8 | 7.2 | 8.8 | 8.8 | 5.0 |
| yard_pressure | 43.0 | 11.6 | 6.2 | 6.0 | 6.0 | 4.8 |
| alpha50 | 42.0 | 12.8 | 9.6 | 9.4 | 9.4 | 8.6 |
| alpha80 | 43.6 | 10.2 | 5.0 | 4.2 | 4.4 | 2.8 |

## 5. Dispatch Control: Priority vs. FCFS (5 Held-Out Normal Worlds)

| Staffing Policy | Dispatch Rule | Mean 48h Breaches | Mean Lorry Turnaround (min) | Same-Day (%) | Mean C6 |
| --- | --- | ---: | ---: | ---: | ---: |
| Fixed-4 | fcfs | 42.40 | 725.7 | 50.1 | 234,034.9 |
| Fixed-4 | priority | 43.00 | 723.2 | 50.8 | 233,288.7 |
| MaskablePPO (Forecast) | fcfs | 6.40 | 329.0 | 73.9 | 176,507.9 |
| MaskablePPO (Forecast) | priority | 6.20 | 311.1 | 74.1 | 172,707.1 |

## 6. Monthly Demand Forecasting Backtest (Warehouse Arrival Target)

| Split | Model | RMSE (hours) | P10 Loss | P50 Loss | P90 Loss | P90 Coverage (%) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| compound_shock | catboost | 78.59 | 9.33 | 35.34 | 37.88 | 16.7 |
| compound_shock | mean | 45.81 | 8.54 | 18.52 | 9.98 | 68.3 |
| compound_shock | seasonal | 39.54 | 9.89 | 16.60 | 23.31 | 33.3 |
| delay_storm | catboost | 39.11 | 6.29 | 16.52 | 9.27 | 63.3 |
| delay_storm | mean | 41.19 | 7.34 | 16.31 | 10.22 | 65.0 |
| delay_storm | seasonal | 41.61 | 10.21 | 17.32 | 24.43 | 30.0 |
| normal | catboost | 31.32 | 4.40 | 11.87 | 6.63 | 83.3 |
| normal | mean | 38.09 | 5.15 | 16.14 | 8.58 | 75.0 |
| normal | seasonal | 33.35 | 7.54 | 13.10 | 18.66 | 33.3 |
| overload_16 | catboost | 79.40 | 9.11 | 34.64 | 37.32 | 20.0 |
| overload_16 | mean | 50.26 | 9.13 | 20.24 | 10.62 | 75.0 |
| overload_16 | seasonal | 43.02 | 15.83 | 17.83 | 19.83 | 43.3 |
| overload_20 | catboost | 122.14 | 13.49 | 55.70 | 73.52 | 3.3 |
| overload_20 | mean | 55.70 | 8.73 | 21.93 | 13.60 | 70.0 |
| overload_20 | seasonal | 45.50 | 9.58 | 18.23 | 26.88 | 25.0 |

### Causal Conformal P90 Calibration Backtest (24-Month Importable SQLite)

| Model | RMSE (hours) | P90 Coverage (%) | Interval Width (h) | Missed Peaks | False Alarms |
| --- | ---: | ---: | ---: | ---: | ---: |
| bookings_plus_backlog | 112.18 | 0.0 | 0.0 | 3 | 0 |
| catboost | 48.15 | 66.7 | 56.3 | 1 | 2 |
| historical_mean | 50.61 | 58.3 | 72.2 | 3 | 0 |
| seasonal | 44.26 | 16.7 | 0.0 | 3 | 0 |
