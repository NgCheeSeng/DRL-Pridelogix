# Pridelogix Warehouse Scheduler

A local dashboard for buffered dock and crew scheduling. The **Schedule** and **Model training** views share one panel.

| Directory | Purpose |
| --- | --- |
| [model_training](model_training/) | Multi-year simulator, PPO and DQN training, A* comparison, checkpoints, and benchmark results |
| [website_deployment](website_deployment/) | FastAPI booking and calendar service, SQLite storage, dashboard, and Dockerfile |
| [pridelogix](pridelogix/) | Shared booking schema, scheduling engine, checkpoint loader, and CLI |

## Run the dashboard

```sh
docker compose up --build --wait
docker compose exec warehouse python -m pridelogix seed-demo
```

Open the [dashboard](http://localhost:8000) or jump to [Model training](http://localhost:8000/#training). The Docker image contains the web app and exported training description. It reads checkpoints from a separate mount and writes SQLite to a named volume.

## Train or run locally

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pridelogix serve
```

In a second shell, run `.venv/bin/python -m pridelogix seed-demo`. The [API explorer](http://localhost:8000/docs) accepts JSON bookings and warehouse updates.

See the [training plan](model_training/README.md) for the simulator, state and action definitions, training commands, and comparison with A*.
