# PrideLogix — Offline Inbound Operations & AI Staffing Guide

## 1. Starting the Application (No Python or Coding Required)

1. Keep the entire `PrideLogix-Windows-x64` folder together (do not move `PrideLogix.exe` out of its folder; it needs the `_internal` folder beside it).
2. Double-click **`PrideLogix.exe`**. No internet connection, Python installation, or cloud account is required.
3. Wait a few seconds while PrideLogix initializes `database\schedule.db` and verifies the bundled **PPO+** staffing model and **OR-Tools CP-SAT** crew solver. Your default web browser will open automatically to **`http://127.0.0.1:8000/`**.

## 2. Main Navigation

- **Workspace**:
  - **Shift Work** — Weekly Mon–Sat completeness calendar and selected-day order actions (`Arrived`, `Completed`, `Reschedule`, `Cancelled`).
  - **Roster & Staffing** — Set fixed Mon–Fri / Saturday headcounts + weekly reserve pool for next week, and record daily attendance using headcount numbers only.
  - **Advance Planning** — This week remaining + full next week **PPO+** staffing plan (highlighting policy differences vs. roster cap & CP-SAT minimum) and a concise **24-month Next Month Workload Advisory**.
- **Client Analysis**:
  - **Client Analysis** — Per-client workload share, next-month forecasts, and stated-vs-observed arrival window flags.
  - **Client Lookup** — Searchable client directory, direct local database profile/preference editing, approved alias management, duplicate client merge/cleanup, and full order history.
  - **Identity Review** — Grouped unmatched incoming company names resolved atomically without creating duplicate IDs.
- **Operations Settings** — Import warehouse operations logs (`.sqlite`), download the blank exchange template, hot-plug verified DRL staffing models (`.zip` checkpoints or bundles), refresh DRL forecasts, create local backups, verify model/solver/DB health, and safely exit PrideLogix.
- **`+ Manual Booking`** (top right) — Manually enter an inbound booking or test booking-to-shift capacity updates.

## 3. System Database Layout

All operational data is stored inside the `database\` subfolder right next to `PrideLogix.exe` (or `%LOCALAPPDATA%\PrideLogix\database\` if the app folder is read-only):

- Active database: `database\schedule.db`
- Local backups: `database\backups\`
- Archived imported operations logs: `database\imports\`
- Hot-plugged DRL models: `database\models\`
- Blank operations log template: `database\templates\PrideLogix-operations-log-template.sqlite`
- Runtime log (free of customer PII): `database\logs\pridelogix.log`

## 4. Importing Warehouse Operations Logs & Backing Up

- **Blank log template**: Open **Operations Settings** → click **Download blank template (.sqlite)** (or copy `handoff\PrideLogix-history-template.sqlite`) and populate it following `handoff\README.md`.
- **Import an operations log**: Open **Operations Settings** → drop or select your `.sqlite` file in **Import operations log (.sqlite)**. PrideLogix validates every table and constraint atomically, archives a copy in `database\imports\`, publishes causal monthly forecasts, and activates live **PPO+** staffing predictions immediately.
- **Create a backup**: Click **Create local backup** in **Operations Settings → Database backups & restore**.
- **Restore a backup**: Open **Operations Settings → Database backups & restore** and click **Restore** on any saved local backup (or upload a backup `.sqlite` file from your PC/USB). PrideLogix validates the backup, automatically saves a `pre-restore` safety backup first, and restores `database\schedule.db` live without requiring a restart.

## 5. Closing Safely

- Use **Operations Settings → Exit PrideLogix** (or press `Ctrl+C` in the PrideLogix console window) so SQLite WAL checkpoints flush cleanly.
- Double-clicking `PrideLogix.exe` while it is already running safely reopens your browser to the active session instead of starting a conflicting server.
