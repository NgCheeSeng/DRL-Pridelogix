# PrideLogix Models & DRL Architecture

Unified domain-bounded layout matching `Pridelogix-App` (`84f15e8`) for both **offline DRL research/training** and **live hot-pluggable runtime inference**:

```text
model/
├── artifacts/
│   ├── ppo-plus/                   # Built-in drop-in parity bundle matching Pridelogix-App (ppo-on-13.zip)
│   └── coursework-models/          # Ready-to-hot-plug 10-world checkpoints (ppo-on-15, dqn-on-14, off)
├── forecasting/
│   ├── outlook.py                  # Live causal 2-week & next-month outlook (synced with Pridelogix-App)
│   ├── panel.py                    # Causal SQLite monthly panel builder
│   └── models.py                   # CatBoost MultiQuantile + Causal Conformal P90 backtest
└── staffing/
    ├── config.py                   # Warehouse TOML config, contract constants & MYT calendar
    ├── features.py                 # 43-feature (v4.two-phase.1) & 45-feature (two-phase.2) schemas
    ├── policy.py                   # Manifest-driven hot-plug loader (MaskablePPO & DQN, SHA-256 verified)
    ├── env.py                      # Gymnasium InboundStaffingEnv (two-phase COMMIT/REVISE + drain tail)
    ├── agents.py                   # Library-first sb3-contrib MaskablePPO & SB3 MaskableDoubleDQN
    ├── baselines.py                # Random, Fixed-4, Maximum, Booking & Forecast heuristics
    ├── data/                       # Immutable exogenous synthetic world generator & causal Ledger
    ├── simulation/                 # Fast forkable single-bay discrete-event warehouse simulator
    ├── evaluation/                 # Multi-seed protocol, auditing & paired comparison records
    ├── forecasting/                # Multi-world synthetic panel & CatBoost forecaster
    └── coursework/                 # 38-world delay/overload study runner & PrideLogix SQLite exporter
```

All exported checkpoints (`model/artifacts/coursework-models/checkpoints/*.zip`) hot-plug directly into both this repository's Visual Manager Workspace and standalone `Pridelogix-App` via **Operations Settings → DRL staffing model (Hot-Plug)**.
