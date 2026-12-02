import csv
import json
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from random import Random
from statistics import mean, stdev
from time import perf_counter

import torch
from stable_baselines3 import DQN, PPO
from stable_baselines3.common.callbacks import BaseCallback

from pridelogix.policy import load_policy
from pridelogix.scheduler import FEATURE_VERSION, astar

from .environment import WarehouseEnv
from .settings import (BENCHMARK_ASTAR_LIMIT, GAMMA, HYPERPARAMETERS, LEARNING_RATE,
                       NETWORK, SEEDS, TEST_SEED_OFFSET, VALIDATION_SEED)
from .stream import DemandConfig


ALGORITHMS = {"ppo": PPO, "dqn": DQN}


def write_csv(target: Path, rows: list[dict]):
    if rows:
        with target.open("w", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


class TrainingProgress(BaseCallback):
    def __init__(self, name):
        super().__init__()
        self.name = name
        self.rows = []
        self.rewards = []
        self.completed_year_streams = 0

    def _on_step(self):
        self.rewards.extend(float(reward) for reward in self.locals["rewards"])
        self.completed_year_streams += int(self.locals["dones"].sum())
        if len(self.rewards) == 2_048:
            self.record()
        return True

    def record(self):
        if self.rewards:
            self.rows.append({"checkpoint": self.name, "decisions": self.num_timesteps,
                              "mean_training_reward": round(mean(self.rewards), 6),
                              "completed_streams": self.completed_year_streams})
            self.rewards.clear()


def train(models: Path, results: Path, steps: int, config: DemandConfig, seeds=SEEDS):
    torch.set_num_threads(1)
    models.mkdir(parents=True, exist_ok=True)
    results.mkdir(parents=True, exist_ok=True)
    progress = []
    for algo, constructor in ALGORITHMS.items():
        for seed in seeds:
            name = f"{algo}-stream-s{seed}"
            environment = WarehouseEnv(config)
            parameters = HYPERPARAMETERS[algo]
            model = constructor("MlpPolicy", environment, seed=seed, gamma=GAMMA, device="cpu",
                                learning_rate=LEARNING_RATE, policy_kwargs={"net_arch": list(NETWORK)}, **parameters)
            callback = TrainingProgress(name)
            model.learn(total_timesteps=steps, callback=callback)
            callback.record()
            progress.extend(callback.rows)
            model.save(models / f"{name}.zip")
            manifest = {"algorithm": algo, "feature_version": FEATURE_VERSION, "seed": seed,
                        "training_steps": model.num_timesteps, "completed_streams": callback.completed_year_streams,
                        "simulation": asdict(config), "learning_rate": LEARNING_RATE, "gamma": GAMMA,
                        "network": NETWORK, "hyperparameters": parameters}
            (models / f"{name}.json").write_text(json.dumps(manifest, indent=2, default=str) + "\n")
            environment.close()
            print(f"Saved {name} after {model.num_timesteps} decisions and {callback.completed_year_streams} full streams", flush=True)
    write_csv(results / "training-progress.csv", progress)


def run_stream(config: DemandConfig, seed: int, kind: str, policy=None):
    environment = WarehouseEnv(config)
    rng = Random(seed)
    observation, _ = environment.reset(options={"stream_seed": seed})
    planned_problem = None
    choices = iter(())
    policy_seconds = 0.0
    decisions = 0
    astar_windows = 0
    astar_completed = 0
    while not environment.terminated:
        begin = perf_counter()
        if kind == "astar":
            if planned_problem is not environment.problem:
                best, complete, _ = astar(environment.problem, limit=BENCHMARK_ASTAR_LIMIT)
                choices = iter(best.choices)
                planned_problem = environment.problem
                astar_windows += 1
                astar_completed += complete
            action = environment.actions.index(next(choices))
        elif kind == "random":
            action = rng.randrange(len(environment.actions))
        else:
            action = policy.choose(observation)
        policy_seconds += perf_counter() - begin
        decisions += 1
        observation, _, _, _, metrics = environment.step(action)
    metrics.pop("date")
    metrics.pop("clock")
    metrics.pop("visible_pending")
    return {**metrics, "decisions": decisions, "astar_windows": astar_windows, "astar_completed": astar_completed,
            "policy_ms_per_decision": round(1_000 * policy_seconds / decisions, 5)}


def evaluate(models: Path, results: Path, config: DemandConfig, seeds=SEEDS):
    torch.set_num_threads(1)
    results.mkdir(parents=True, exist_ok=True)
    rows, validation = [], []
    for seed in seeds:
        test_seed = TEST_SEED_OFFSET + seed
        for algo in ("astar", "random", *ALGORITHMS):
            policy = None
            if algo in ALGORITHMS:
                name = f"{algo}-stream-s{seed}"
                policy = load_policy(models, name)
                result = run_stream(config, VALIDATION_SEED, algo, policy)
                validation.append({"checkpoint": name, "cost": result["cost"], "received": result["received"]})
            metrics = run_stream(config, test_seed, algo, policy)
            rows.append({"policy": algo, "training_seed": seed, "stream_seed": test_seed,
                         "years": config.years, **metrics})
            print(f"Evaluated {algo} on seed {test_seed}: {metrics['scheduled']}/{metrics['received']} scheduled", flush=True)
    write_csv(results / "benchmark-streams.csv", rows)
    groups = defaultdict(list)
    for row in rows:
        groups[row["policy"]].append(row)
    metrics = ("cost", "scheduled", "missed", "late", "wait_minutes", "urgent_scheduled", "policy_ms_per_decision")
    summary = []
    for algo, group in sorted(groups.items()):
        summary.append({"policy": algo, "years": config.years, "seeds": len(group), **{
            f"{metric}_{label}": round(stat(row[metric] for row in group), 5)
            if label == "mean" or len(group) > 1 else 0
            for metric in metrics for label, stat in (("mean", mean), ("sd", stdev))}})
    write_csv(results / "benchmark-summary.csv", summary)
    selection = sorted(validation, key=lambda row: (row["cost"], row["checkpoint"]))
    write_csv(results / "validation-ranking.csv", selection)
    if selection:
        print(f"Selected {selection[0]['checkpoint']} by validation cost", flush=True)
