# Deep Reinforcement Learning for Two-Phase Warehouse Inbound Staffing Under Arrival & Delay Uncertainty

**Coursework Report (`XMUM.OAA - 100/2/8-V3.0`) · Team: `DRL-Pridelogix` · Industry Partner: PrideLogix (Malaysia) · Contact: Jentsch Wong**

---

## 1. Introduction & Business Case

Inbound receiving at Malaysian third-party logistics (3PL) warehouses is a critical operational bottleneck. Our industry partner, **PrideLogix** (Malaysia; industry contact: **Jentsch Wong**), operates a **single-bay inbound receiving dock** with **3 internal container parking slots** (overflow queues wait outside the yard), up to **10 multi-skilled workers**, and an operating calendar spanning Monday–Friday (08:00–18:00 MYT, 10h) and Saturday (08:00–16:00 MYT, 8h), closed Sunday. Arriving 20 ft/40 ft/40 ft HC containers (loose cartons or palletised) must clear setup, unloading, checking, and put-away to reach **stock visibility within 48 elapsed hours** of gate arrival; rigid lorry drivers wait on-site until unloading completes.

The decision-maker is the **warehouse operations manager**, who commits shift headcount across **two coupled sequential phases per operating day** under arrival, customs-clearance delay, and attendance uncertainty:
1. **Previous Close (`COMMIT`, Phase 0):** Commit regular shift headcount $n_t^{\text{reg}} \in [0, \text{cap}_t]$ before overnight absenteeism, port/customs holds, or next-day unbooked arrivals are revealed.
2. **Shift Opening at 08:00 MYT (`REVISE`, Phase 1):** Observe realized absences $b_t$ and offered reserve pool $o_t$, and call $n_t^{\text{res}} \in [0, \min(o_t, \text{cap}_t - (n_t^{\text{reg}} - b_t))]$ reserve workers at a $1.25\times$ wage premium.

**Why DRL is required:** Static rules (`Fixed-4`) or myopic volume forecasts fail because today's staffing decision directly alters tomorrow's carried backlog, yard congestion, container deadline slack, and downstream breach cascades—especially when Port Klang customs delays cause delayed containers to bunch onto subsequent days' booked schedules. PrideLogix evaluates performance via **(i) 48-hour container SLA compliance** (primary KPI), **(ii) lorry driver turnaround minutes**, and **(iii) reserve-weighted paid staff-hours**, combined into secondary cost `C6` $= \text{DriverMinutes} + 6 \cdot \text{WeightedStaffHours}$.

---

## 2. Sequential MDP Formulation, Exact Telescoping Reward & Reward-Hacking Analysis

We formulate inbound staffing as a finite-horizon, undiscounted ($\gamma = 1.0$) two-phase Markov Decision Process $(\mathcal{S}, \mathcal{A}, P, R, \mathcal{M})$ over one full operating year ($\approx 313$ open shifts $= 626$ decision steps per episode, followed by a mandatory paid Fixed-4 drain tail):

- **State Space ($\mathcal{S} \subset \mathbb{R}^{43}$, contract `v4.two-phase.1`):** Strictly causal observation vector normalized by fixed physical scales (`SCALES`):
  - *Workforce & Phase (11):* `phase` ($0=\text{COMMIT}, 1=\text{REVISE}$), daily roster `cap`, legal action `limit`, shift `hours`, `weekday`, `month`, `committed`, `disclosed`, `attending`, `absent`, `offered`.
  - *Disclosed Bookings & Queue Backlog (24):* confirmed container/lorry counts & reference hours for today, next 2 open days, and delayed bookings; public remaining `backlog_fixed`/`backlog_work`; `yard` parked & `outside` overflow counts; deadline buckets (`due24`, `due48`, `overdue`); `oldest_lorry` wait; active bay progress (`active`, `setup_done`, `work_done`); today's `est_fixed`/`est_work`; `oldest_slack`; normalized cumulative secondary cost `accrued` $= C_t / (C_t + K)$.
  - *Monthly Arrival Forecast Context (8, ablated On/Off):* CatBoost `monthly_containers`, `monthly_lorries`, `monthly_p50`, `monthly_p90`, `month_to_date` realized hours, `remaining_days`, and `busy`/`quiet` quartile indicators.
- **Action Space & Hard Legal Masking ($\mathcal{A} = \{0, 1, \dots, 10\}$):** Discrete action $a_t$ selects regular headcount at `COMMIT` ($\text{limit}_t = \text{cap}_t$) or reserves called at `REVISE` ($\text{limit}_t = \min(o_t, \text{cap}_t - \text{attending}_t)$). Hard masking $\mathcal{M}(s_t) = \mathbb{I}[a \le \text{limit}_t]$ guarantees **0 illegal recommendations**.
- **Transition Physics ($P$):** Deterministic event-driven single-bay simulator (`Warehouse`) with fixed 4-worker setup time, sublinear crew pace $(n/4)^{\alpha}$ ($\alpha = 0.65$) for unloading/checking/put-away, priority dispatch (wait + 60m lorry bonus + 120m at-risk / 240m overdue bonus), and FIFO outside-yard admission after 1–4h empty-container pickup lag.
- **Telescoping SLA-First Reward:** Let $B_t$ denote cumulative 48h container breaches and $C_t = \text{DriverMinutes}_t + 6 \cdot \text{WeightedStaffHours}_t$ denote cumulative `C6` cost. Define cumulative loss:
  $$L(B_t, C_t) = B_t + \frac{C_t}{C_t + K}, \qquad R_t = L(B_{t-1}, C_{t-1}) - L(B_t, C_t)$$
  where $K = 300{,}265.34$ is the training-only median `Fixed-4` annual `C6` cost. With $\gamma = 1.0$, rewards telescope exactly to $\sum_t R_t = -L(B_T, C_T)$ (reconciled within $10^{-6}$). Since $C/(C+K) \in [0, 1)$, preventing **1 SLA breach ($\Delta L = 1$) strictly dominates any secondary wage saving**, while preserving a smooth cost gradient to minimize driver wait and excess payroll.
- **Reward-Hacking Analysis (3 Failure Modes Structurally Eliminated):**
  1. *End-of-Horizon Truncation Gaming:* Without terminal settlement, an agent assigns 0 staff in late December to pocket wage savings and dump backlog past Dec 31. **Countermeasure:** Mandatory **paid Fixed-4 drain tail** (`env.drain()`) settles all residual breaches, driver minutes, and staff-hours into the terminal reward.
  2. *Linear Cost-Weight Collapse:* Under naive additive rewards $-(\lambda B + C)$, agents deliberately breach containers whenever overtime exceeds $\lambda$, or permanently over-staff if $\lambda \gg C$. **Countermeasure:** Bounded rational scaling $C/(C+K) < 1$ enforces a strict SLA-first hierarchy while retaining marginal labor sensitivity.
  3. *Illegal Roster Exploitation:* Soft negative penalties cannot guarantee zero feasibility breaches at deployment. **Countermeasure:** Hard action masking (`0..limit`) in policy logits (`MaskablePPO`) and greedy/target $Q$-values (`MaskableDoubleDQN`), backed by an optional **OR-Tools CP-SAT Commitment Safeguard**.

---

## 3. Gymnasium Environment, Causality, 38-World Disjoint Protocol & PDPA 2010

`InboundStaffingEnv` (`model/staffing/env.py`) implements the standard Gymnasium API (`reset()`, `step()`, `observation_space`, `action_space`, `valid_action_mask()`) and passes `gymnasium.utils.env_checker.check_env`. Every observation and forecast feature enforces strict disclosure causality (`recorded_at <= as_of`), proven by automated future-mutation invariance tests (`tests/test_staffing_forecast.py`, `tests/test_history_exchange.py`) where mutating future arrivals, cancellations, or stage durations leaves earlier states and forecasts bit-for-bit identical.

**Malaysia PDPA 2010 Privacy Compliance & 38-World Synthetic Protocol:** Because live manifests contain personal/commercial records governed by **Malaysia's Personal Data Protection Act (PDPA) 2010**, all study worlds (`config/coursework.toml`, `input_digest: 42077b0d...`) are 100% synthetic (`Synthetic Client C001..C028`), calibrated to PrideLogix's physical stage timings (`config/warehouse.toml`: 20ft/40ft/40ft HC loose & palletised triangular distributions, 24 base + 4 entrant clients, seasonal weights `0.76–1.38`), with automated PII guards rejecting emails, phone numbers, or real `OMS-` IDs. Each world spans 24 months (`2025-01`–`2026-12` + 8-month drain buffer; Year 1 = historical warm-up, Year 2 = sequential evaluation):
- **Training (10 worlds = 20 warehouse-years):** 8 Normal (`24101–24108`, `6%` customs delay, `-45 to +121m` gate jitter) + **2 Delay-Enriched** (`24109–24110`, `1.15×` volume, `20%` 2–5d customs delays, `+30 to +180m` late gates, `15%` disruption).
- **Validation (3 worlds):** 2 Normal (`24201–24202`) + 1 Delay-Enriched (`24203`) for blind lexicographic checkpoint ranking (`[hard_violations, breaches, C6, staff_hours, seed]`).
- **Held-Out Test & Stress (25 unseen worlds, 5 per regime):** Normal (`24301–24305`), **Delay Storm** (`24401–24405`: `28%` customs delays + `+60 to +240m` late afternoon gates), **Overload 1.6×** (`24501–24505`), **Severe Surge 2.0×** (`24601–24605`), and **Compound Shock** (`24701–24705`: `1.6×` volume + `25%` customs delays + late gates + `25%` absences + `4h` pickup lag).
- **12 Importable Operations-Log SQLites:** All 10 training worlds + 2 stress demos (`demo_delay_storm_24401.sqlite`, `demo_compound_shock_24701.sqlite`) validate cleanly against `pridelogix.history.1` (`0` schema/chronology errors).

---

## 4. Library-First 3-Layer Architecture & Hyperparameter Justification

Following our library-first policy, we combine three specialized layers:
1. **Layer 1 — Causal Demand Forecaster (`CatBoost MultiQuantile` + `Causal Conformal P90`):** Fits `P10/P50/P90` monthly arrival quantiles strictly on training histories (`depth=4, iterations=45`), feeding 8 context features into the DRL state and driving 24-month advance planning.
2. **Layer 2 — Two-Phase Masked DRL Policy (`MaskablePPO` & `MaskableDoubleDQN`):** Benchmarks `sb3-contrib` `MaskablePPO` (on-policy clipped surrogate + `ActionMasker` + GAE) against `MaskableDoubleDQN` (subclassed from `stable-baselines3` `DQN` with masked $\epsilon$-greedy exploration and masked Double-DQN Bellman targets $y_t = r_t + \gamma(1-d_t)Q_{\bar{\phi}}(s_{t+1}, \arg\max_{a \in \mathcal{M}(s_{t+1})} Q_\phi(s_{t+1}, a))$), each ablated with Forecast **On** vs. **Off**.
3. **Layer 3 — OR-Tools CP-SAT Commitment Safeguard (`crew_scheduler.py`):** Verifies single-bay + parallel post-unload schedule feasibility (`time_budget_s=0.15`) and applies the smallest feasible crew bump only when a confirmed deadline is at risk, while respecting manual manager overrides.

| Hyperparameter | `MaskablePPO` (`sb3-contrib`) | `MaskableDoubleDQN` (`SB3`) | Domain Justification for PrideLogix 2-Phase MDP |
| :--- | :--- | :--- | :--- |
| Discount $\gamma$ | `1.0` | `1.0` | Exact telescoping alignment with annual loss $L(B_T, C_T)$ + paid drain tail |
| MLP Network | `pi=[64,64], vf=[64,64]` | `q_net=[64,64]` | Compact capacity for 43 scaled features without memorizing 10 training worlds |
| Learning Rate | `3e-4` → 15% linear | `4e-4` → 15% linear | Smooth convergence over 144,000 steps; final decay stabilizes policy variance |
| Rollout / Buffer | `n_steps=480, batch=48, ep=10` | `buffer=50,000, batch=64, freq=4` | ~0.77 annual episodes per PPO update; ~80 episodes retained in DQN replay |
| Credit / Explor. | `gae_lambda=0.98, clip=0.2, ent=0.005` | `eps: 1.0→0.02 (25%), target=400` | High $\lambda=0.98$ bridges 48h breach lag to prior-day `COMMIT`; 25% $\epsilon$-decay explores high crews |
| Budget & Seeds | `144,000` steps × 5 seeds (`11–15`) | `144,000` steps × 5 seeds (`11–15`) | ~230 warehouse-years/seed (`20` checkpoints total; selected: `ppo-on-15`, `dqn-on-14`, `ppo-off-11`, `dqn-off-15`) |

---

## 5. Experimental Results, Multi-Seed Reliability & Stress Robustness

Verification via `python evaluate.py` confirmed **`61/61` SHA-256 digests**, reproduced **`40/40` fresh-load held-out rollouts bit-for-bit**, passed **`114/114` unit & integration tests**, and recorded **`0` hard constraint violations** across every policy, seed, and stress cohort.

### 5.1 Multi-Seed Training Convergence & Held-Out Reliability

![Figure 1: 5-Seed Learning Curves](figures/fig1_learning_curves.png)

*Figure 1:* Across 5 independent seeds (`11–15`), both `MaskablePPO` and `MaskableDoubleDQN` converge smoothly within `60k–90k` steps: training breaches drop from `59.5–72.7/yr` to `7.54–7.90/yr` (returns improve from `-73.3..-60.0` to `-8.30..-7.94`) with tight inter-seed SD (`±0.48` on `ppo-on`).

| All-5-Seeds Held-Out Summary (5 Seeds × 5 Unseen Worlds) | Normal Breaches | Normal SLA (%) | Normal Wtd. Hours | Delay-Storm Breaches | Delay-Storm SLA (%) | Hard Viol. |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `MaskablePPO` (Forecast Off) | **5.80 ± 0.58** | **97.95 ± 0.20** | 20,410.2 ± 2,533.3 | **5.80 ± 1.21** | **98.16 ± 0.39** | 0 |
| `MaskableDoubleDQN` (Forecast Off) | 6.32 ± 0.52 | 97.77 ± 0.20 | 16,814.5 ± 1,106.6 | 6.00 ± 0.62 | 98.09 ± 0.19 | 0 |
| `MaskablePPO` (Forecast On) | 6.48 ± 1.06 | 97.74 ± 0.35 | 20,547.8 ± 2,123.5 | 6.88 ± 1.12 | 97.82 ± 0.36 | 0 |
| `MaskableDoubleDQN` (Forecast On) | 7.00 ± 1.08 | 97.52 ± 0.39 | **16,598.5 ± 2,123.9** | 6.04 ± 0.38 | 98.08 ± 0.13 | 0 |

### 5.2 Cost vs. SLA Pareto Frontier on Unseen Normal Worlds (`24301–24305`)

| Policy (5 Unseen Normal Worlds) | 48h Breaches | 48h SLA (%) | Weighted Hours | Lorry Turn. (m) | Same-Day (%) | Mean `C6` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Random** (feasible masked) | 80.20 ± 38.57 | 71.52 ± 11.14 | 13,459.6 ± 419.0 | 1,268.5 ± 533.5 | 43.0 | 368,953.9 |
| **Fixed-4** (static company rule) | 43.00 ± 16.87 | 84.77 ± 4.22 | 11,948.2 ± 59.6 | 723.2 ± 195.7 | 50.8 | 233,288.7 |
| **Booking** (reactive today-only) | 11.60 ± 1.95 | 95.80 ± 0.68 | **9,217.3 ± 1,019.5** | 462.3 ± 55.7 | 61.8 | 156,683.3 |
| **Forecast** (workload heuristic) | 6.20 ± 1.64 | 97.79 ± 0.42 | 12,207.4 ± 515.9 | 366.8 ± 81.3 | 66.5 | **154,532.8** |
| **MaskableDoubleDQN (Forecast)** `[dqn-on-14]` | 6.00 ± 3.24 | 97.91 ± 0.99 | 16,533.0 ± 469.2 | 313.6 ± 77.0 | 69.8 | 168,578.9 |
| **MaskableDoubleDQN (No-Forecast)** `[dqn-off-15]` | 5.80 ± 2.86 | 97.95 ± 0.93 | 17,046.4 ± 380.8 | 335.7 ± 76.4 | 66.8 | 176,695.0 |
| **MaskablePPO (Forecast)** / `+CP-SAT` `[ppo-on-15]` | 6.20 ± 1.30 | 97.79 ± 0.23 | 17,351.6 ± 1,059.9 | **311.1 ± 50.1** | 74.1 | 172,707.1 |
| **App-V4 PPO+ (Transferred)** `[ppo-on-13]` | 5.20 ± 1.64 | 98.15 ± 0.44 | 21,909.6 ± 162.4 | 253.9 ± 69.0 | 75.8 | 187,901.0 |
| **MaskablePPO (No-Forecast)** `[ppo-off-11]` | 5.20 ± 2.59 | 98.18 ± 0.77 | 23,772.6 ± 121.1 | 242.6 ± 64.3 | 76.8 | 196,414.4 |
| **Maximum** (physical upper bound) | **4.80 ± 2.17** | **98.31 ± 0.63** | 24,028.6 ± 185.7 | 239.5 ± 61.5 | **77.7** | 197,299.4 |

![Figure 2: Cost vs Compliance Pareto Frontier](figures/fig2_pareto_frontier.png)

*Figure 2:* Selected DRL policies cut normal breaches by **85.6–87.9% vs. `Fixed-4`** and **46.6–55.2% vs. `Booking`**, cut lorry turnaround by **57%** (`311.1m` vs. `723.2m`), and save **27.8–31.2% weighted staff-hours vs. `Maximum`** (`20.8–24.5%` leaner than the older 3-world `App-V4 PPO+`). Honestly, on calm normal worlds, the `Forecast` heuristic remains a competitive low-payroll option (`12.2k h`, `C6 = 154.5k`), whereas DRL's protective buffer pays off in **15% faster lorry turnaround** (`311m` vs. `367m`), higher same-day clearance (`74.1%` vs. `66.5%`), and superior disruption resilience below.

### 5.3 Escalating Delay-Cascade & Peak-Demand Stress Robustness

| Policy (Mean 48h Breaches / SLA %) | Normal | Delay Storm (28% customs + late gates) | Overload 1.6× | Overload 2.0× | Compound Shock (1.6× + delays + absences) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **Fixed-4** (static baseline) | 43.0 (84.8%) | **75.8 (76.0%)** | **206.4 (52.3%)** | **411.6 (22.1%)** | **237.2 (45.7%)** |
| **Booking** (reactive today-only) | 11.6 (95.8%) | 13.8 (95.6%) | 25.2 (94.5%) | 84.2 (85.0%) | 33.2 (92.8%) |
| **Forecast** (workload heuristic) | 6.2 (97.8%) | 7.8 (97.5%) | 23.8 (94.9%) | 83.6 (85.1%) | 31.0 (93.4%) |
| **MaskableDoubleDQN (Forecast)** | 6.0 (97.9%) | **5.8 (98.1%)** | 21.4 (95.4%) | 87.0 (84.5%) | 28.2 (94.0%) |
| **MaskablePPO (Forecast)** | 6.2 (97.8%) | 6.6 (97.9%) | **21.2 (95.5%)** | 86.6 (84.6%) | 28.2 (94.0%) |
| **MaskablePPO (Forecast) + CP-SAT** | 6.2 (97.8%) | 6.6 (97.9%) | — | — | **27.2 (94.3%)** |
| **MaskablePPO (No-Forecast)** | 5.2 (98.2%) | 5.0 (98.4%) | 20.2 (95.7%) | 84.6 (84.9%) | 26.2 (94.5%) |
| **Maximum** (physical bay ceiling) | 4.8 (98.3%) | 4.6 (98.5%) | 19.4 (95.9%) | 79.2 (85.9%) | 24.4 (94.9%) |

![Figure 3: Delay Cascade and Stress Robustness](figures/fig3_delay_and_stress_robustness.png)

*Figure 3:* Under `Delay Storm` (28% 2–5d customs delays + late afternoon gate arrivals), convoy bunching spikes `Fixed-4` breaches **+76%** (`43.0 → 75.8`, `76.0%` SLA) and degrades `Booking` (`13.8`) and `Forecast` (`7.8`), whereas DRL holds **97.9–98.4% SLA** (`5.0–6.6` breaches; `DoubleDQN+` cuts breaches `-92.3%` vs. `Fixed-4` and `-25.6%` vs. `Forecast`). Under `Compound Shock`, **OR-Tools CP-SAT** intervenes only `3.0 ± 1.0` times/yr (`+3.6 ± 0.89` workers total), trimming `PPO+` breaches from `28.2 → 27.2` (`94.3%` SLA vs. `45.7%` `Fixed-4`). At `2.0×` Severe Surge, even `Maximum` hits `79.2` breaches (`85.9%` SLA), proving that the **single unloading bay**—not labor—becomes the binding physical bottleneck beyond ~1.8× volume.

### 5.4 Controlled Sensitivity, Dispatch Control & Forecasting Honesty

![Figure 4: Single-Factor Sensitivity & Dispatch Control](figures/fig4_sensitivity_and_dispatch.png)

![Figure 5: Monthly Demand Forecasting & Conformal P90 Backtest](figures/fig5_forecast_backtest.png)

- **Sensitivity & Dispatch (`Figure 4`):** Under severe daily 3-worker `absences`, `MaskablePPO+` (`23.4` breaches) beats `Forecast` (`27.0`), `DoubleDQN+` (`33.8`), `Booking` (`40.4`), and `Fixed-4` (`149.2`). Across 2-day `closures` (`8.4–8.6`), `no_reserves` (`8.8`), `yard_pressure` (`6.0`), and crew pace $\alpha \in \{0.50, 0.80\}$ (`9.4` and `4.2–4.4`), DRL stays within `1.2–3.8` breaches of `Maximum`. Pairing `PPO+` with **Priority dispatch** cuts mean lorry turnaround from `329.0 → 311.1 min` (`-17.9 min/lorry`) and `C6` from `176,508 → 172,707` vs. FCFS.
- **Forecasting & OOD Honesty (`Figure 5`):** On held-out normal worlds, CatBoost achieves the lowest monthly arrival RMSE (`31.32h` vs. Mean `38.09h`, Seasonal `33.35h`) and best P90 coverage (`83.3%` vs. `75.0%`, `33.3%`), and remains #1 under `Delay Storm` (`39.11h` vs. `41.19h`/`41.61h`). On the 24-month SQLite chronological backtest, causal `CatBoost + Conformal P90` cuts missed peak months from `3 → 1` (`66.7%` coverage, `48.15h` RMSE vs. `0%` coverage / `112.18h` RMSE for Bookings+Backlog). Under severe OOD `1.6×–2.0×` surges, tree models trained on `1.0×–1.15×` data under-extrapolate amplitude (`RMSE = 79.40h` and `122.14h`), explaining why forecast-ablated `PPO (No-Forecast)` edges `PPO (Forecast)` in raw OOD surge breaches (`20.2` vs. `21.2`) while `PPO (Forecast)` saves **6,421 weighted staff-hours/yr (`-27.0%`)** on normal operations.

---

## 6. Policy Explainability, Business Value, Governance & Hot-Plug Deployment

![Figure 6: Weekly Delay-Storm Policy Replay](figures/fig6_policy_explainability_replay.png)

- **Policy Explainability in Operational Language (`Figure 6`):** In the Delay-Storm World `24401` weekly replay (`2026-01-31` to `02-07`), as `1–2` customs-delayed containers accumulate mid-week (`02-03` to `02-06`), `Forecast` drops to `2` workers on low-booking shifts (creating a `206m = 3.4h` carried backlog spike on `02-06`) and `Fixed-4` stays rigid at `4`. Conversely, `MaskablePPO (Forecast)` proactively commits **5 regular workers + calls 1 reserve at 08:00 (`6` total)** across the delay cluster, clearing bunched containers with `0` carried backlog before 48h deadlines expire, while scaling down to `2` workers on quiet Saturday `01-31`.
- **Management Decision Menu & Capital Insight:** PrideLogix gains an explicit Pareto menu: deploy **`MaskablePPO+` + CP-SAT** (or cost-lean **`DoubleDQN+`**) for `-86%` normal breaches, `-91%` delay-storm breaches, and `-57%` lorry wait at `28–31%` lower labor than `Maximum`, or select the transparent **`Forecast` heuristic** (`12.2k h`) when minimum payroll outweighs turnaround speed. Moreover, our `2.0×` stress test proves a single bay caps SLA at `~85.9%` regardless of crew size—providing quantitative ROI evidence for second-bay capital expansion.
- **Sim-to-Real Gap & Ethical / PDPA 2010 Safeguards:** Synthetic stage timings, $\alpha=0.65$ crew scaling, reserve reliability, and `C6` wage weights exclude overtime and outbound cross-docking, requiring a **4-week non-binding floor shadow pilot** on PrideLogix logs before autonomous reliance. All workflows uphold **Malaysia PDPA 2010** (100% synthetic/anonymised IDs, automated PII rejection, offline `127.0.0.1` SQLite), **worker fairness** (aggregate shift headcount only—zero individual employee surveillance or scoring), and **human-in-the-loop authority** (pinned manager overrides, CP-SAT safety proofs, zero automatic order cancellations).
- **Live Hot-Plug Deployment (`Visual Manager Workspace` & `Pridelogix-App`):** Both this repository's Visual Manager Workspace and standalone `Pridelogix-App` ship with SHA-256-verified hot-plug DRL model upload under **Operations Settings → DRL Staffing Model (Hot-Plug)**, enabling managers to drag-and-drop `ppo-on-15.zip` (`PPO+`) or `dqn-on-14.zip` (`DQN+`) with zero restart to drive **2-week `COMMIT`/`REVISE` staffing schedules** and **24-month Next-Month Workload Advisories** directly from imported `.sqlite` operations logs.

---

## Appendix A · Partner Company Written Confirmation of Collaboration

*(Excluded from the 5-page report limit per `XMUM.OAA - 100/2/8-V3.0`, Page 6. Attach signed confirmation email/letter from PrideLogix contact person Jentsch Wong here prior to final PDF submission.)*

- **Partner Company:** PrideLogix (Malaysia) · **Contact Person:** Jentsch Wong
- **Scope Agreed:** Two-phase inbound warehouse receiving & manpower scheduling study using synthetic operational data calibrated to PrideLogix single-bay receiving rules; zero confidential client PII disclosed (PDPA 2010 compliant).

---

## Appendix B · Verbatim Coursework Marking Rubric (`XMUM.OAA - 100/2/8-V3.0`)

*(Included per rubric instruction: "Note to students: Please include the marking rubric when submitting your coursework.")*

### Component 1: Report and Code (30%)

| Criteria | Excellent (15–13) | Good (12–10) | Average (9–7) | Need Improvement (6–4) | Poor (3–0) | Weight (%) | Marks |
| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: |
| **Deep reinforcement learning knowledge and business problem formulation** | Students demonstrate excellent technical & practical understanding of deep reinforcement learning problems and methods, and of their application to the chosen business problem. | Students demonstrate a good practical understanding of deep reinforcement learning problems and methods, and of their application to the chosen business problem. | Students demonstrate an average understanding of deep reinforcement learning problems and methods, and of their application to the chosen business problem. | Students demonstrate an insufficient understanding of deep reinforcement learning problems and methods, and of their application to the chosen business problem. | Students fail to demonstrate an understanding of deep reinforcement learning problems and methods, and of their application to the chosen business problem. | **15** | |
| **The quality of Code & Report** | Excellent programming practice is followed with very detailed documentation. The report provides a concise summary of what is accomplished with very detailed explanations and discussion. | Good programming practice is followed by documentation. The report provides a concise summary of what is accomplished with detailed explanations and discussion. | Good programming practice is followed by simple documentation. The report provides a summary of what is accomplished with explanations and discussion. | Programming practice is followed by simple documentation. The report provides a summary of what is accomplished with little explanation and discussion. | Programming practice is not followed with documentation. The report provides an unclear summary of what is accomplished with little explanation and discussion. | **15** | |
| **TOTAL** | | | | | | **30** | |

### Component 2: Presentation (10%)

| Criteria | Excellent (10–9) | Good (8–7) | Average (6–5) | Need Improvement (4–3) | Poor (2–0) | Weight (%) | Marks |
| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: |
| **Presentation Delivery and Q&A** | Project content and business value were delivered clearly with strong findings. Students can answer all questions by the lecturer and students. | Project content and business value were delivered clearly with findings. Students can answer questions by the lecturer and students. | Project content and business value were delivered clearly with findings. Students can answer most questions by the lecturer and students. | Project content and business value were delivered clearly with inferior findings. Students can answer most questions by the lecturer and students. | Project content and business value were not delivered clearly with inferior findings. Students cannot answer most questions by the lecturer and students. | **10** | |
| **TOTAL** | | | | | | **10** | |
