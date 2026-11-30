# Pridelogix Warehouse Scheduler

A local demo that turns JSON bookings and warehouse updates into buffered dock and crew schedules. The dashboard shows daily and weekly views and lets you switch between A*, PPO, and DQN without restarting the app.

## Run with Docker

```sh
docker compose up --build --wait
docker compose exec warehouse python -m pridelogix seed-demo
```

Open the [dashboard](http://localhost:8000) or [API explorer](http://localhost:8000/docs). The demo uses synthetic bookings and defaults to a 30-minute buffer. Docker stores SQLite in a named volume and mounts the checkpoints from `models/`.

## Run locally

Use Python 3.12.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pridelogix serve
```

In a second shell, run `.venv/bin/python -m pridelogix seed-demo`.

## Train and evaluate

```sh
python -m pridelogix train
python -m pridelogix evaluate
python -m unittest discover -s tests -v
```

On the synthetic benchmark, A* produced lower-cost schedules and DQN planned faster. See the [benchmark summary](results/benchmark-summary.csv) and [learning curves](results/learning-curves.png).

Stage 1 covers buffered scheduling. Adaptive booking limits and a Pridelogix staging integration are planned for Stages 2 and 3.
