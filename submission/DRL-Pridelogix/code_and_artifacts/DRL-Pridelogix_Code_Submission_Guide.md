# DRL-Pridelogix · Code Submission, Reproducibility & Live Demo Guide

**Rubric Reference:** `XMUM.OAA - 100/2/8-V3.0` — Code Deliverable · **Team:** `DRL-Pridelogix`

## 1. Included Artifacts in `code_and_artifacts/`

| Artifact | Description |
| :--- | :--- |
| `checkpoints/ppo-off-11.zip`, `ppo-on-15.zip`, `dqn-off-15.zip`, `dqn-on-14.zip` | Validation-selected SB3 / `sb3-contrib` checkpoints (10 training worlds, 144,000 steps, `v4.two-phase.1` 43-feature contract) — **directly hot-pluggable** via Operations Settings in both this workspace and standalone `Pridelogix-App`. Also mirrored in `model/artifacts/coursework-models/`. |
| `ppo-plus/` (`manifest.json`, `protocol.json`, `checkpoints/ppo-on-13.zip`) | Verified drop-in reference bundle matching `Pridelogix-App\model\artifacts\ppo-plus\` byte-for-byte (`SHA-256: c1cbe43a6a1758a7...`). |
| `manifest.json`, `protocol.json`, `SHA256SUMS.txt` | Frozen hyperparameters, library versions, `K = 300,265.34`, split seeds, and cryptographic checksums (`61/61` sealed files). |
| `evaluation_tables.md`, `paired_aggregate.csv`, `multiseed_summary.csv` | Complete held-out normal, 5-seed, stress, single-factor, dispatch, and forecasting metrics. |
| `demo_sqlite/*.sqlite` | 4 validated `pridelogix.history.1` operations-log databases ready for one-click import into PrideLogix / `Pridelogix-App` (`train_01_normal_24101.sqlite`, `train_09_delay_enriched_24109.sqlite`, `demo_delay_storm_24401.sqlite`, `demo_compound_shock_24701.sqlite`). All 12 exported SQLites live in `data/importable_sqlite/`. |

## 2. Reproduce Held-Out Verification & Charts (1 Command)

From the root of `D:\Projects\DRL-Pridelogix`:

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -B evaluate.py
```

This single command:
1. Checks all `61` SHA-256 digests in `results/coursework-study/SHA256SUMS.txt`.
2. Reloads the 4 validation-selected checkpoints fresh on CPU and deterministically replays all 5 unseen Normal worlds (`24301–24305`) and 5 unseen Delay-Storm worlds (`24401–24405`) — verifying `40/40` bit-for-bit matches and `0` hard constraint violations.
3. Confirms integrity of the frozen `Pridelogix-App` drop-in bundle (`ppo-on-13.zip`).
4. Validates all `12` PrideLogix importable `.sqlite` files under `data/importable_sqlite/` (`0` schema, FK, bay-overlap, or chronology errors).
5. Regenerates all 6 publication figures (`fig1`–`fig6`) and `evaluation_tables.md`.

## 3. Live Visual Workspace Demonstration (For Presentation & Partner Pitch)

Launch the interactive PrideLogix Visual Manager Workspace with either a normal or severe delay-storm synthetic operations log:

```powershell
$py = '.\.venv\Scripts\python.exe'
$profile = Join-Path $env:LOCALAPPDATA ("PrideLogix-Demo-" + [guid]::NewGuid().ToString("N"))

# Demo Option A: Severe Delay Storm (47 customs-delay bunching events)
& $py -B -m pridelogix.backend.packaging.launcher --data-dir $profile --import-history data\importable_sqlite\demo_delay_storm_24401.sqlite

# Demo Option B: Normal Training World 01
& $py -B -m pridelogix.backend.packaging.launcher --data-dir $profile --import-history data\importable_sqlite\train_01_normal_24101.sqlite
```

Inside the browser UI, navigate to **Advance Planning** and **Operations Settings** to demonstrate:
- Past historical operations imported cleanly with zero PII (`Synthetic Client C001..C028`).
- Live **Hot-Plug DRL model switching** (upload `ppo-on-15.zip`, `dqn-on-14.zip`, `ppo-off-11.zip`, or `dqn-off-15.zip` directly in **Operations Settings → DRL staffing model (Hot-Plug)** with zero restart—identical to standalone `Pridelogix-App`), driving 2-week `PPO+` / `DQN+` staffing commitments + what-if `REVISE` reserve call-ins guarded by OR-Tools CP-SAT.
- One-click **Online Database Backup & Restore** (with automatic `pre-restore-*.sqlite` safety snapshots and cross-format HTTP `422` guardrails), 24-month historical volume trend, next-month warehouse volume (`P10/P50/P90`, `quiet/normal/busy` regime), and 3-tab Client Analysis summaries.

## 4. Automated Core DRL & Governance Verification Suite (45 Passing Tests across 8 Modules)

`DRL-Pridelogix` focuses its test suite on core DRL modeling, Gymnasium contracts, single-bay physics, causal forecasting, OR-Tools CP-SAT safeguards, history exchange, hot-plug model verification, future-arrival archival, and online database backup/restore (standalone desktop UI tests live in `Pridelogix-App`):

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```
