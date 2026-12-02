import csv
import json
from collections import defaultdict
from pathlib import Path
from random import Random
from statistics import mean, stdev
from time import perf_counter

import gymnasium as gym
import numpy as np
import torch
from stable_baselines3 import DQN, PPO
from stable_baselines3.common.callbacks import EvalCallback
from stable_baselines3.common.monitor import Monitor

from pridelogix.domain import minute
from pridelogix.policy import load_policy
from pridelogix.scheduler import (DEFER_COST, FEATURES_PER_ACTION, LEGACY_OBSERVATION_SIZE, MAX_ACTIONS,
                                  SchedulingProblem, plan_day)

from .legacy_scenarios import synthetic_day


FEATURE_VERSION = 1
OBSERVATION_SIZE = LEGACY_OBSERVATION_SIZE


SEEDS = (11, 12, 13, 14, 15)
ALGORITHMS = {"ppo": PPO, "dqn": DQN}
VALIDATION = range(400_000, 400_015)


class SchedulingEnv(gym.Env):
    def __init__(self, validation: bool = False):
        self.observation_space = gym.spaces.Box(0.0, 4.0, shape=(OBSERVATION_SIZE,), dtype=np.float32)
        self.action_space = gym.spaces.Discrete(MAX_ACTIONS)
        self.validation = validation
        self.eval_index = 0

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        if self.validation:
            scenario_seed = VALIDATION[self.eval_index % len(VALIDATION)]
            self.eval_index += 1
        else:
            scenario_seed = int(self.np_random.integers(0, 300_000))
        bookings, site = synthetic_day(scenario_seed, stress=scenario_seed % 5 == 0)
        self.problem = SchedulingProblem(bookings, site)
        self.state = self.problem.initial
        self.actions = self.problem.actions(self.state)
        return self.observe(), {}

    def observe(self):
        return np.asarray(self.problem.observation(self.state, self.actions, FEATURE_VERSION), dtype=np.float32)

    def step(self, action):
        valid = 0 <= action < len(self.actions)
        selected = self.actions[action if valid else 0]
        self.state = self.problem.advance(self.state, selected)
        self.actions = self.problem.actions(self.state)
        reward = -selected.cost / DEFER_COST - (0 if valid else 0.1)
        return self.observe(), reward, not self.state.pending, False, {"cost": self.state.cost}


class RandomFeasible:
    name = "random"

    def __init__(self, seed: int):
        self.rng = Random(seed)

    def choose(self, observation: list[float]) -> int:
        valid = [index for index in range(MAX_ACTIONS) if observation[5 + index * FEATURES_PER_ACTION]]
        return self.rng.choice(valid)


def train(models: Path, results: Path, steps: int, seeds=SEEDS):
    torch.set_num_threads(1)
    models.mkdir(parents=True, exist_ok=True)
    runs = results / "training"
    runs.mkdir(parents=True, exist_ok=True)
    for algo, constructor in ALGORITHMS.items():
        for seed in seeds:
            name = f"{algo}-s{seed}"
            run = runs / name
            run.mkdir(exist_ok=True)
            environment = Monitor(SchedulingEnv())
            eval_env = Monitor(SchedulingEnv(validation=True))
            batch = {"n_steps": 256, "batch_size": 64, "n_epochs": 5} if algo == "ppo" else {
                "buffer_size": 30_000, "learning_starts": 512, "batch_size": 64, "target_update_interval": 700,
                "exploration_fraction": 0.45, "exploration_final_eps": 0.08,
            }
            learner = constructor("MlpPolicy", environment, seed=seed, gamma=0.99, device="cpu",
                                  learning_rate=0.0005, policy_kwargs={"net_arch": [64, 64]}, **batch)
            callback = EvalCallback(eval_env, best_model_save_path=str(run), log_path=str(run),
                                    eval_freq=max(100, steps // 10), n_eval_episodes=len(VALIDATION), verbose=0)
            learner.learn(total_timesteps=steps, callback=callback)
            best = run / "best_model.zip"
            if best.is_file():
                (models / f"{name}.zip").write_bytes(best.read_bytes())
            else:
                learner.save(models / f"{name}.zip")
            manifest = {"algorithm": algo, "feature_version": FEATURE_VERSION, "seed": seed, "training_steps": steps}
            (models / f"{name}.json").write_text(json.dumps(manifest, indent=2) + "\n")
            environment.close()
            eval_env.close()
            print(f"Saved {name}", flush=True)
    export_curves(results)


def export_curves(results: Path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rows = []
    figure, axis = plt.subplots(figsize=(8, 4.6), layout="constrained")
    colors = {"ppo": "#2c5bab", "dqn": "#167452"}
    curves = defaultdict(list)
    for archive in sorted((results / "training").glob("*/evaluations.npz")):
        name = archive.parent.name
        algorithm = name.split("-")[0]
        with np.load(archive) as data:
            for steps, returns in zip(data["timesteps"], data["results"], strict=True):
                reward = float(np.mean(returns))
                rows.append({"checkpoint": name, "steps": int(steps), "validation_mean_return": reward})
                curves[algorithm, int(steps)].append(reward)
    write_csv(results / "learning-curves.csv", rows)
    for algo, color in colors.items():
        points = sorted((step, values) for (name, step), values in curves.items() if name == algo)
        if points:
            x, ys = zip(*points)
            average = [mean(values) for values in ys]
            errors = [stdev(values) if len(values) > 1 else 0 for values in ys]
            axis.plot(x, average, label=algo.upper(), color=color)
            axis.fill_between(x, [a - e for a, e in zip(average, errors)],
                              [a + e for a, e in zip(average, errors)], color=color, alpha=0.15)
    if curves:
        axis.legend()
    axis.set(xlabel="Training decisions", ylabel="Validation return", title="Warehouse scheduling learning curves")
    axis.grid(alpha=0.2)
    figure.savefig(results / "learning-curves.png", dpi=150)
    plt.close(figure)


def write_csv(path: Path, rows: list[dict]):
    if rows:
        with path.open("w", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def evaluate(models: Path, results: Path, seeds=SEEDS, days_per_seed=20):
    torch.set_num_threads(1)
    results.mkdir(parents=True, exist_ok=True)
    rows = []
    ratings = []
    for seed in seeds:
        policies = {algo: load_policy(models, f"{algo}-s{seed}") for algo in ALGORITHMS}
        for algo, policy in policies.items():
            scores = [plan_day(*synthetic_day(s, stress=s % 5 == 0), policy=policy).score for s in VALIDATION]
            ratings.append({"checkpoint": f"{algo}-s{seed}", "validation_mean_cost": mean(scores)})
        for stress in (False, True):
            for day in range(days_per_seed):
                paired_seed = 600_000 + seed * 1000 + day
                jobs, site = synthetic_day(paired_seed, stress=stress)
                booking_by_id = {booking.id: booking for booking in jobs}
                for algo, policy in {"astar": None, "random": RandomFeasible(paired_seed), **policies}.items():
                    start = perf_counter()
                    plan = plan_day(jobs, site, policy)
                    elapsed = (perf_counter() - start) * 1000
                    waits = [max(0, item.start - minute(site.arrivals.get(item.booking_id, booking_by_id[item.booking_id].eta)))
                             for item in plan.assignments]
                    rows.append({"seed": seed, "scenario": "stress" if stress else "normal", "day": day,
                                 "policy": algo, "cost": plan.score, "scheduled": len(plan.assignments),
                                 "deferred": len(plan.deferred), "late": sum(item.late for item in plan.assignments),
                                 "vehicle_wait_minutes": sum(waits), "fallbacks": plan.fallbacks,
                                 "astar_search_complete": plan.search_complete, "elapsed_ms": round(elapsed, 4)})
    write_csv(results / "benchmark-days.csv", rows)
    grouped = defaultdict(list)
    metrics = ("cost", "scheduled", "deferred", "late", "vehicle_wait_minutes", "fallbacks", "elapsed_ms")
    for row in rows:
        grouped[row["policy"], row["scenario"], row["seed"]].append(row)
    per_seed = [{"policy": algo, "scenario": scenario, "seed": seed,
                 **{metric: mean(row[metric] for row in group) for metric in metrics}}
                for (algo, scenario, seed), group in sorted(grouped.items())]
    write_csv(results / "benchmark-seeds.csv", per_seed)
    summary = []
    for algo, scenario in sorted({(row["policy"], row["scenario"]) for row in per_seed}):
        group = [row for row in per_seed if row["policy"] == algo and row["scenario"] == scenario]
        summary.append({"policy": algo, "scenario": scenario, **{
            f"{metric}_{stat}": round((mean if stat == "mean" else stdev)(row[metric] for row in group), 4)
            if stat == "mean" or len(group) > 1 else 0 for metric in metrics for stat in ("mean", "sd")}})
    write_csv(results / "benchmark-summary.csv", summary)
    ranking = sorted(ratings, key=lambda item: (item["validation_mean_cost"], item["checkpoint"]))
    write_csv(results / "validation-ranking.csv", ranking)
    print(f"Saved {len(rows)} evaluation rows. Selected {ranking[0]['checkpoint']} on validation scenarios.", flush=True)
