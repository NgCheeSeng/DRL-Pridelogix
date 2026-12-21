---
description: Library-First (Anti-Reinventing-the-Wheel) engineering policy and Build-vs-Adopt boundaries for DRL-Pridelogix.
---

# DRL-Pridelogix Engineering Rule: Library-First Policy

## Core Principle

Do not default to "demo-mode" from-scratch implementations for solved engineering problems. Before writing non-trivial infrastructure, RL training loops, combinatorial solvers, database migration/ORM plumbing, or stateful UI frameworks, **reuse existing repository dependencies or adopt a mature, permissive-licensed open-source library**.

## Mandatory Pre-Implementation Gate

Before authoring more than ~50 lines of non-domain infrastructure, algorithm, solver, data-layer, or frontend plumbing, complete these three checks in order:

1. **Reuse Existing Stack First**
   Inspect `requirements.txt`, `requirements-web.txt`, `requirements-dev.txt`, and shared modules (`pridelogix/`, `model/`, `website_deployment/`) before adding code or packages. Never bypass an already-installed library (such as `stable-baselines3`, `gymnasium`, `fastapi`, or `pydantic`) by hand-rolling a partial clone.
2. **Scout Mature Open-Source Alternatives**
   Identify 1–2 established libraries and verify:
   - **License**: Permissive commercial-safe license (`MIT`, `Apache-2.0`, `BSD-2/3`, `ISC`). Do **not** introduce copyleft (`GPL`/`AGPL`) or paid-gated plugins (e.g., FullCalendar Premium, Schedule-X Premium) without explicit user approval.
   - **Maintenance & Footprint**: Active upstream maintenance, clean compatibility with Python 3.12 / existing dependencies, and proportionate transitive dependency weight.
   - **Contract Fit**: Clean alignment with existing repo interfaces (`gym.Env`, FastAPI routers, Pydantic v2 models).
3. **Justify Any Custom Build Explicitly**
   Only write custom code when one of the **Legitimate Build Exceptions** below clearly applies, and briefly record why in the PR/plan or module docstring before implementing.

## Project Boundaries: Adopt vs. Build

### Default to Mature OSS (`Adopt`)

| Subsystem | Preferred Mature OSS | Avoid Hand-Rolling |
| --- | --- | --- |
| **RL Training & Action Masking** | `sb3-contrib` (`MaskablePPO`, MIT), `stable-baselines3` (MIT), `TorchRL` (MIT), `TensorBoard` | Raw PyTorch PPO/DQN training loops, custom replay buffers, duplicate trainers across study scripts |
| **Combinatorial Scheduling (Production & Oracle)** | `ortools` CP-SAT (`Apache-2.0`) | Bespoke A* search / multi-pass greedy heuristics for growing multi-constraint dock, break, skill, and crew rosters |
| **SQLite Schema Evolution & Persistence** | `alembic` (`render_as_batch=True`, MIT), `SQLAlchemy 2.0` or `SQLModel` (MIT) | Hand-written `PRAGMA user_version` ladders, `ALTER TABLE RENAME` + `SELECT *` table rebuilds, positional SQL tuple unpacking |
| **Stateful Web Workspace & Resource Calendar** | `@event-calendar/core` (MIT) or `vis-timeline` (MIT/Apache-2.0); `HTMX` + `Alpine.js` or `Preact`/`React` + `TanStack Query` + `Zod` | Growing imperative `document.createElement` DOM trees, manual `AbortController`/`setInterval` state sync, regex-parsed multiline textarea DSLs |
| **Utilities & Verification** | `numpy.random.default_rng`, `httpx`, `pytest`, `Lucide` icons | Custom statistical samplers (e.g., manual Knuth Poisson), ad-hoc `urllib` wrappers, inline hand-authored SVG icon tables |

### Legitimate Build Exceptions (`Build`)

Do **not** force heavy libraries onto code where custom ownership is genuinely superior:

- **Core Warehouse Domain Logic**: PrideLogix-specific rules, duration/P90 formulas, pause-charge integrals, MYT shift constraints, and API payload contracts (`pridelogix/domain.py`, `website_deployment/manager_dispatch.py`, `model/container_data.py`).
- **Fast, `fork()`-able RL Environments & Deterministic DES**: Pure-Python dataclass state machines (`model/container_env.py`, `model/dispatch.py`) where coroutine-based DES frameworks (e.g., `SimPy`) cannot be shallow-copied (`fork()`) for tree search and add step-loop overhead.
- **Controlled Academic Baselines**: Small deterministic baselines (e.g., bounded-budget forecast A* for matched RL evaluation) are acceptable **only as a single source of truth**—never duplicate search logic across evaluation and export scripts.
- **Zero-Build Offline Stakeholder Artifacts**: Self-contained single-file `file://` visuals (`container-replay/index.html`, bespoke warehouse SVG in `yard.js`) while they remain small and standalone.
- **Trivial Glue (<40 lines)**: Standard-library usage (`zoneinfo`, `argparse` for small CLIs, `sqlite3.Connection.backup`) that is already clear, tested, and stable.

## Hard Anti-Patterns

- **Never duplicate RL trainers or search algorithms** across scripts (e.g., diverging PPO/DQN implementations in `model/study_train.py` vs. `model/manpower_study.py`, or mirroring A* inside `container-replay/build.py`).
- **Never write `SELECT *` inside manual SQLite table-rebuild migrations** or add new raw-SQL positional tuple unpacking where a typed model layer belongs.
- **Never encode structured domain entities as regex-parsed multiline textareas** in UI forms.
- **Never replace a 20-line stdlib helper with a heavy framework**—library-first means lower total maintenance cost, not maximum dependency count.
