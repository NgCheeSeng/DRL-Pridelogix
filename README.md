# PrideLogix Warehouse Scheduler

This repository has an offline inbound scheduling study and an independent A* calendar demonstration.

| Directory | Purpose |
| --- | --- |
| [model](model/) | Seeded simulator, booking recommendations, dispatch, baselines, and PPO and DQN training |
| [website_deployment](website_deployment/) | FastAPI, SQLite, and the daily and weekly A* calendar |

## Run the offline study

Use Python 3.12.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m model.experiment simulate
.venv/bin/python -m model.experiment baseline
.venv/bin/python -m model.experiment train --jobs 4
.venv/bin/python -m model.experiment evaluate --jobs 4
.venv/bin/python -m unittest discover -s tests -v
```

See the [model guide](model/README.md) and the [five stage checks](model/plans/README.md). Evaluation exports offline policy archives and their manifests under `model/models/inbound/`. Benchmark results are under `model/results/`.

## Run the A* calendar demonstration

```sh
docker compose up --build --wait
docker compose exec warehouse python -m pridelogix seed-demo
```

Open the [calendar](http://localhost:8000). For a native run, start `.venv/bin/python -m pridelogix serve` and seed it from a second shell. The web image contains the calendar code and SQLite configuration. Offline policies are stored separately for future testing.
