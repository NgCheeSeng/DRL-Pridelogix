# 5 · V4 training, comparison and verification

**Maximum available staffing had the fewest missed deadlines in both normal-demand cohorts.** On the five fresh worlds it averaged 5.2 breaches, 98.19% compliance and 23,917.6 paid staff-hours. PPO without the forecast came closest on breaches at 6.0. The forecast rule averaged 8.2 breaches with 11,947.2 hours, about half the maximum policy's hours. It had the lowest secondary cost at weight six. That trade-off needs a manager's judgement.

This is an offline, synthetic experiment. A staffing recommendation has no authority to alter the live roster. The original V4 experiment used a different information set and decision clock. Its scores are historical evidence only.

## What was frozen

The full run is `results/inbound-staffing-v4/full-a`, based on `data/synthetic/v4-a`. Train on 14101–14103 and select on 14201–14202. The five evaluation worlds 14301–14305 were familiar from earlier work. Open 15301–15305 as the separate confirmation cohort after selection. Never use smoke seeds 16001–16003 for scoring.

Each learner and forecast condition ran five optimiser seeds, 11–15. Each candidate took 96,000 transitions, exactly 48,000 operating shifts, plus automatic drain. Total training was 1,920,000 transitions. Two 64-unit layers, CPU inference, undiscounted returns and a training-only median fixed-four cost of 263,750.820270 were common to all candidates. See [staffing and costs](04-drl-manpower-scheduling.md) and `protocol.json` for the full contracts.

Rank by hard violations, newly charged breaches across both validation worlds, C6, actual hours and lower optimiser seed. Variability across training seeds appears below. The later tables describe world-to-world variation for the selected checkpoints.

| Learner | Arrival context | Validation breaches for seeds 11–15 | Selected seed | Selected C6, two worlds |
|---|---|---|---|---|
| MaskableDoubleDQN | off | 11, 15, 13, 10, 12 | 14 | 364,788.6 |
| MaskableDoubleDQN | on | 10, 12, 8, 10, 11 | 13 | 347,826.0 |
| MaskablePPO | off | 8, 11, 11, 11, 11 | 11 | 382,066.3 |
| MaskablePPO | on | 10, 9, 9, 10, 12 | 13 | 359,076.2 |

## Normal demand

Mean +/- sample standard deviation across five paired worlds per table. Each world pools vehicles before calculating rates and percentiles. Compliance uses new containers only. Breaches include newly charged carry-in, excluding previously charged misses. Driver minutes measure gate to unloading finish per new lorry. Hours include paid drain and idle time. C6 is driver minutes plus six times reserve-weighted staff-hours, in experimental units. The forecast-independent controls are shown once. The forecast rule without the forecast matches the booking rule.

### Fresh confirmation

Five worlds contain 1,404 containers and 1,139 lorries, eight carry-in jobs and three pending bookings.

| Policy | 48 h, % | Breaches | C6 | Staff-hours | Driver min | Same day, % | Mean P90 driver min |
|---|---|---|---|---|---|---|---|
| Maximum | 98.19 +/- 1.12 | 5.2 +/- 3.4 | 197,437 +/- 6,371 | 23,917.6 +/- 165.6 | 232.4 +/- 26.8 | 78.2 | 587.7 |
| PPO off | 97.91 +/- 1.09 | 6.0 +/- 3.4 | 200,556 +/- 9,785 | 23,288.8 +/- 196.7 | 255.6 +/- 46.8 | 76.7 | 799.9 |
| PPO on | 97.68 +/- 1.08 | 6.6 +/- 3.3 | 189,298 +/- 8,999 | 21,723.2 +/- 224.7 | 250.3 +/- 41.1 | 76.3 | 658.5 |
| DoubleDQN off | 97.61 +/- 1.04 | 6.8 +/- 3.2 | 197,277 +/- 10,885 | 16,279.6 +/- 160.0 | 427.2 +/- 34.2 | 65.5 | 1,351.8 |
| DoubleDQN on | 97.47 +/- 0.98 | 7.2 +/- 3.0 | 188,200 +/- 12,197 | 17,622.8 +/- 619.5 | 351.2 +/- 62.9 | 69.0 | 1,260.6 |
| Forecast | 97.11 +/- 0.91 | 8.2 +/- 2.9 | 157,781 +/- 9,192 | 11,947.2 +/- 169.2 | 373.0 +/- 23.8 | 65.8 | 1,244.6 |
| Booking | 95.82 +/- 1.12 | 11.8 +/- 3.4 | 161,575 +/- 13,134 | 9,382.4 +/- 569.6 | 458.1 +/- 46.6 | 61.4 | 1,321.7 |
| Fixed-4 | 86.20 +/- 7.15 | 40.2 +/- 23.7 | 241,342 +/- 46,982 | 11,889.6 +/- 54.8 | 735.6 +/- 176.2 | 50.2 | 2,269.9 |
| Random | 77.96 +/- 7.89 | 63.6 +/- 27.0 | 349,022 +/- 102,278 | 13,356.0 +/- 747.3 | 1,152.1 +/- 406.3 | 45.8 | 3,602.1 |

### Continuity evaluation

Five worlds contain 1,440 containers and 1,124 lorries, eight carry-in jobs and two pending bookings.

| Policy | 48 h, % | Breaches | C6 | Staff-hours | Driver min | Same day, % | Mean P90 driver min |
|---|---|---|---|---|---|---|---|
| Maximum | 98.64 +/- 1.17 | 4.0 +/- 3.5 | 188,668 +/- 11,496 | 23,817.2 +/- 249.5 | 198.8 +/- 32.2 | 79.6 | 352.6 |
| PPO on | 98.37 +/- 1.18 | 4.8 +/- 3.6 | 179,497 +/- 11,990 | 21,549.6 +/- 254.7 | 213.9 +/- 30.3 | 77.8 | 372.2 |
| DoubleDQN on | 98.32 +/- 1.32 | 5.0 +/- 4.1 | 176,287 +/- 15,162 | 17,900.8 +/- 233.5 | 293.1 +/- 47.3 | 72.0 | 1,045.3 |
| PPO off | 98.29 +/- 1.15 | 5.0 +/- 3.5 | 190,269 +/- 12,302 | 23,294.4 +/- 222.6 | 211.8 +/- 35.7 | 78.3 | 466.5 |
| DoubleDQN off | 98.14 +/- 1.38 | 5.4 +/- 4.2 | 180,414 +/- 19,978 | 16,379.2 +/- 827.7 | 353.3 +/- 57.0 | 67.6 | 1,255.4 |
| Forecast | 97.95 +/- 0.99 | 6.0 +/- 3.2 | 147,928 +/- 16,909 | 12,327.6 +/- 457.4 | 323.2 +/- 34.8 | 66.7 | 1,177.0 |
| Booking | 96.22 +/- 1.04 | 11.0 +/- 3.7 | 148,328 +/- 17,514 | 9,400.8 +/- 762.5 | 404.6 +/- 30.5 | 62.5 | 1,277.2 |
| Fixed-4 | 88.80 +/- 3.89 | 33.0 +/- 11.5 | 219,822 +/- 47,418 | 11,920.8 +/- 86.6 | 647.9 +/- 159.3 | 53.9 | 1,931.5 |
| Random | 80.10 +/- 8.92 | 58.4 +/- 27.5 | 389,901 +/- 233,492 | 13,552.0 +/- 694.9 | 1,328.9 +/- 907.3 | 48.7 | 4,392.3 |

## What the forecast changed

Paired mean changes with the forecast enabled minus disabled, holding world inputs fixed. Each learner has separately trained and selected checkpoints. The heuristic compares forecast with bookings alone. Negative changes reduce the corresponding burden.

| Cohort | Policy | Breaches | C6 | Staff-hours | Driver min |
|---|---|---|---|---|---|
| evaluation | Forecast | -5.0 | -400.7 | +2,926.8 | -81.4 |
| evaluation | MaskablePPO | -0.2 | -10,771.7 | -1,744.8 | +2.1 |
| evaluation | MaskableDoubleDQN | -0.4 | -4,126.6 | +1,521.6 | -60.1 |
| confirmation | Forecast | -3.6 | -3,794.1 | +2,564.8 | -85.1 |
| confirmation | MaskablePPO | +0.6 | -11,258.0 | -1,565.6 | -5.3 |
| confirmation | MaskableDoubleDQN | +0.4 | -9,077.0 | +1,343.2 | -76.0 |

The forecast rule reduced breaches on both cohorts. For both learners, the forecast condition had fewer breaches on continuity worlds and more on fresh worlds. The evidence does not establish a consistent learned advantage. Random, fixed four, maximum and booking controls matched exactly across forecast arms.

## Forecast accuracy on fresh worlds

Each warehouse target has 60 observations across five worlds and 12 months. Hours use public reference work. RMSE evaluates the expected hours. Coverage counts actual months at or below the estimated P90. The seasonal comparator uses the same point for all quantiles. It is a point baseline. Direct warehouse quantiles belong to CatBoost.

| Target | Method | RMSE, h | P10 loss | P50 loss | P90 loss | P90 coverage, % |
|---|---|---|---|---|---|---|
| arrival | catboost | 32.56 | 4.81 | 12.30 | 7.86 | 68.3 |
| arrival | mean | 38.09 | 5.81 | 14.71 | 8.36 | 73.3 |
| arrival | seasonal | 36.75 | 7.84 | 14.92 | 22.00 | 28.3 |
| request | catboost | 35.40 | 4.63 | 13.31 | 8.45 | 70.0 |
| request | mean | 41.45 | 6.24 | 16.59 | 9.49 | 68.3 |
| request | seasonal | 40.66 | 8.34 | 16.43 | 24.52 | 30.0 |

CatBoost had the lowest warehouse RMSE for both targets. Its arrival P90 covered only 41 of 60 months. The request P90 covered 42. A manager should not rely on either as a calibrated 90% capacity guarantee.

Customer occurrence and quantity errors for CatBoost follow. Calibration is the weighted absolute probability gap in five bins. Keep pallets and cartons separate. See `forecast_comparison.csv` for all three estimators and splits and `forecast_issues.csv` for individual months.

| Target | Segment | Rows | Brier | Calibration | Container MAE | Lorry MAE | Pallet MAE | Carton MAE |
|---|---|---|---|---|---|---|---|---|
| arrival | cold | 100 | 0.183 | 0.085 | 0.672 | 0.671 | 9.878 | 524.780 |
| arrival | established | 1551 | 0.167 | 0.035 | 0.783 | 0.759 | 12.211 | 654.354 |
| request | cold | 100 | 0.179 | 0.074 | 0.696 | 0.720 | 10.416 | 562.746 |
| request | established | 1551 | 0.165 | 0.028 | 0.830 | 0.778 | 12.699 | 695.855 |

## Dispatch and stress tests

With the same fixed-four staffing decisions, FCFS on the continuity worlds averaged 32.8 breaches and 88.86% compliance. Priority dispatch averaged 33.0 breaches and 88.80% compliance. Priority reduced mean driver turnaround from 682.2 to 647.9 minutes. Both averaged 11,920.8 staff-hours. The FCFS result concerns this particular single-bay control.

Each cell below is mean breaches over five worlds. Learner columns use the arrival forecast. Change one factor at a time with frozen policies. Overload uses separately generated histories at 1.6 times the offered demand. Closures affect 13–14 March, and yard pressure extends empty collection lag to four hours. The longest drain over all 635 runs was 22 operating days. Peak parking stayed at three, with as many as 36 containers outside in a stress run.

| Scenario | Fixed four | Maximum | Booking | Forecast | PPO | Double DQN |
|---|---|---|---|---|---|---|
| normal | 33.0 | 4.0 | 11.0 | 6.0 | 4.8 | 5.0 |
| alpha50 | 33.0 | 7.0 | 13.8 | 8.8 | 7.6 | 8.2 |
| alpha80 | 33.4 | 2.0 | 9.6 | 3.8 | 2.6 | 3.2 |
| absences | 135.6 | 14.4 | 38.0 | 28.0 | 18.6 | 22.8 |
| closures | 35.6 | 5.2 | 12.6 | 7.6 | 6.0 | 6.2 |
| no_reserves | 41.4 | 4.4 | 14.0 | 7.2 | 5.6 | 7.0 |
| yard_pressure | 33.0 | 4.0 | 11.0 | 6.0 | 4.8 | 5.0 |
| overload | 254.2 | 25.6 | 33.0 | 31.0 | 26.8 | 31.6 |

### Cost sensitivity on confirmation

Reprice the identical outcomes with three labour weights. Policies were trained at six. These weights represent assumptions about relative waiting and staffing costs. PrideLogix has supplied no wage calibration.

| Policy | C3 | C6 | C12 | Open jobs at cutoff | Paid drain hours | Zero-staff risk shifts |
|---|---|---|---|---|---|---|
| Booking | 133,152 | 161,575 | 218,419 | 0.6 | 24.0 | 5.8 |
| Fixed-4 | 205,424 | 241,342 | 313,178 | 1.2 | 24.0 | 0.0 |
| Forecast | 121,619 | 157,781 | 230,105 | 0.6 | 24.0 | 1.2 |
| DoubleDQN off | 147,563 | 197,277 | 296,705 | 0.2 | 8.0 | 9.0 |
| DoubleDQN on | 134,317 | 188,200 | 295,964 | 0.2 | 8.0 | 6.8 |
| PPO off | 129,609 | 200,556 | 342,450 | 0.2 | 8.0 | 0.0 |
| PPO on | 123,359 | 189,298 | 321,175 | 0.2 | 8.0 | 0.0 |
| Maximum | 125,436 | 197,437 | 341,441 | 0.2 | 8.0 | 0.0 |
| Random | 307,642 | 349,022 | 431,783 | 1.8 | 30.4 | 18.2 |

## Evidence and interpretation

- `validation.csv`, `manifest.json`, `checkpoints/`, `learning_curves.json` and `tensorboard/` record candidate scores, training and model selection.
- `per_world.csv`, `aggregate.csv`, `forecast_paired.csv`, `versus_fixed.csv` and `fcfs_vs_priority.csv` cover all conditions and denominators. No violations or missing arrived outcomes were observed. Pending vehicles retain their own ledger.
- `weekly_replay.json`, `week_decisions.csv` and `week_events.csv` cover the week of 2 February 2026 in world 14301 for all seven policies in both conditions. Read the preceding Saturday commitment before the Monday revision. Retrospective service facts stay out of the policy observation.
- `decision_log.csv`, `service_events.csv`, `vehicle_outcomes.csv`, `pending.csv` and `cost_ledger.csv` support the [independent audit](../model/staffing_v4/evaluation/audit.py). `audit.json` holds the replay signatures. `SHA256SUMS.txt` seals all other files in the run.

Five worlds per cohort and two validation worlds offer limited evidence of generalisation. The artificial generator, one-job dispatch, cap of ten, no lunch closure, full-shift billing, four-person speed reference, synthetic customer mix and pickup lag all affect these scores. Long lorry delays and residual breaches even at maximum staffing warrant review before field use. No site data was used for calibration or testing. See [research decisions](07-research-decisions.md), [commands and checks](../docs/v4-verification.md) and [the five notebook views](../notebooks/).
