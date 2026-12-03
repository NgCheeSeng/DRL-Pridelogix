import argparse
import json
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from datetime import datetime, time
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from statistics import mean, stdev
from zoneinfo import ZoneInfo

import torch
from stable_baselines3 import DQN, PPO
from stable_baselines3.common.callbacks import BaseCallback

from .baseline import TEST_SEEDS, baseline_rows, fixed_booking, play, write_rows
from .booking import BookingStudy
from .learning import ACTIONS, FEATURE_VERSION, OBSERVATIONS, WarehouseEnv, encode
from .simulator import MYT, Config, calendar_day, day_stream, week


ALGORITHMS = {"ppo": PPO, "dqn": DQN}
PHASES = ("dispatch", "joint")
TRAINING_SEEDS = tuple(range(11, 16))
VALIDATION_SEEDS = (400_000_001, 400_000_002, 400_000_003)
STEPS = 100_352
MAX_STEPS = 200_704
EXTENSION = 25_088
COMMON = {"learning_rate": 0.0005, "gamma": 0.99, "device": "cpu", "network": [64, 64]}
PARAMS = {
    "ppo": {"n_steps": 256, "batch_size": 64, "n_epochs": 5, "clip_range": 0.2,
            "gae_lambda": 0.95, "ent_coef": 0.01, "vf_coef": 0.5},
    "dqn": {"buffer_size": 40_000, "learning_starts": 1_024, "batch_size": 64, "target_update_interval": 768,
            "train_freq": 4, "gradient_steps": 1, "exploration_fraction": 0.40, "exploration_initial_eps": 1.0,
            "exploration_final_eps": 0.06, "tau": 1.0},
}
RESULTS = Path("model/results")
RUNS = RESULTS / "training/inbound"
MODELS = Path("model/models/inbound")
SCORES = ("p90_wait", "mean_wait", "vehicle_wait_minutes", "completion_rate", "urgent_completion_rate",
          "completed", "missed", "peak_outside", "outside_preference", "review_approved",
          "review_declined", "review_timeout", "waitlisted", "review_capacity_lost",
          "fallbacks", "cost", "violations", "policy_ms_per_decision")


def named(phase, algorithm, seed):
    return f"{phase}-{algorithm}-s{seed}"


def write_json(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, indent=2, default=str) + "\n")


class Progress(BaseCallback):
    def __init__(self, name):
        super().__init__()
        self.checkpoint = name
        self.rows = []
        self.rewards = []
        self.streams = 0

    def _on_step(self):
        self.rewards.extend(float(reward) for reward in self.locals["rewards"])
        self.streams += int(self.locals["dones"].sum())
        if len(self.rewards) >= 2048:
            self.record()
        return True

    def record(self):
        if self.rewards:
            self.rows.append({"checkpoint": self.checkpoint, "decisions": self.num_timesteps,
                              "mean_reward": round(mean(self.rewards), 6), "completed_streams": self.streams})
            self.rewards.clear()


def train_one(job):
    phase, algorithm, seed, config, steps, minimum_streams, directory = job
    torch.set_num_threads(1)
    name = named(phase, algorithm, seed)
    env = WarehouseEnv(phase, config)
    learner = ALGORITHMS[algorithm](
        "MlpPolicy", env, seed=seed, gamma=COMMON["gamma"], device=COMMON["device"],
        learning_rate=COMMON["learning_rate"], policy_kwargs={"net_arch": COMMON["network"]},
        **PARAMS[algorithm],
    )
    progress = Progress(name)
    learner.learn(total_timesteps=steps, callback=progress)
    while progress.streams < minimum_streams and learner.num_timesteps < MAX_STEPS:
        learner.learn(total_timesteps=min(EXTENSION, MAX_STEPS - learner.num_timesteps),
                      callback=progress, reset_num_timesteps=False)
    progress.record()
    complete = progress.streams >= minimum_streams
    if not complete:
        raise RuntimeError(f"{name} did not complete {minimum_streams} simulation streams")
    archive = directory / f"{name}.zip"
    learner.save(archive)
    manifest = {
        "algorithm": algorithm, "phase": phase, "feature_version": FEATURE_VERSION,
        "observation_size": OBSERVATIONS, "actions": ACTIONS, "training_seed": seed,
        "decisions": learner.num_timesteps, "completed_streams": progress.streams, "simulation": asdict(config),
        "parameters": COMMON | PARAMS[algorithm], "sha256": sha256(archive.read_bytes()).hexdigest(),
        "offline_only": True,
    }
    write_json(directory / f"{name}.json", manifest)
    env.close()
    print(f"Saved {name}: {learner.num_timesteps} decisions and {progress.streams} complete streams", flush=True)
    return progress.rows


def pool_map(function, jobs, workers):
    if workers == 1:
        return list(map(function, jobs))
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(function, jobs))


def train(config, seeds, steps, minimum_streams, runs, results, workers):
    runs.mkdir(parents=True, exist_ok=True)
    rows = []
    for phase in PHASES:
        jobs = [(phase, algo, seed, config, steps, minimum_streams, runs)
                for algo in ALGORITHMS for seed in seeds]
        for progress in pool_map(train_one, jobs, workers):
            rows.extend(progress)
        write_rows(results / "training-progress.csv", rows)
    plot_progress(rows, results / "learning-curves.png")


def plot_progress(rows, target):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    samples = defaultdict(list)
    for row in rows:
        phase, algorithm, _ = row["checkpoint"].split("-")
        samples[phase, algorithm, int(row["decisions"])].append(float(row["mean_reward"]))
    figure, axes = plt.subplots(1, 2, figsize=(10, 4.4), sharey=True, layout="constrained")
    for phase, axis in zip(PHASES, axes, strict=True):
        for algorithm, color in (("ppo", "#2855a2"), ("dqn", "#167853")):
            series = sorted((step, values) for (kind, learner, step), values in samples.items()
                            if kind == phase and learner == algorithm)
            steps, values = zip(*series, strict=True)
            average = [mean(group) for group in values]
            spread = [stdev(group) if len(group) > 1 else 0 for group in values]
            axis.plot(steps, average, color=color, label=algorithm.upper())
            axis.fill_between(steps, [a - s for a, s in zip(average, spread, strict=True)],
                              [a + s for a, s in zip(average, spread, strict=True)], color=color, alpha=0.15)
        axis.set_title("Dispatch only" if phase == "dispatch" else "Joint booking and dispatch")
        axis.set_xlabel("Learning decisions")
        axis.grid(axis="y", alpha=0.2)
        axis.legend()
    axes[0].set_ylabel("Mean training reward per decision")
    seed_count = len({row["checkpoint"].rsplit("-", 1)[-1] for row in rows})
    figure.suptitle(f"PrideLogix inbound training across {seed_count} training seeds")
    figure.savefig(target, dpi=150)
    plt.close(figure)


def score_one(job):
    name, phase, algorithm, seed, config, runs = job
    torch.set_num_threads(1)
    engine = BookingStudy(seed, config)
    if algorithm in ALGORITHMS:
        policy = ALGORITHMS[algorithm].load(runs / f"{name}.zip", device="cpu")
        if policy.observation_space.shape != (OBSERVATIONS,) or policy.action_space.n != ACTIONS:
            raise ValueError(f"Incompatible action or observation contract for {name}")

        def choose(sim):
            if phase == "dispatch" and sim.phase == "booking":
                return fixed_booking(sim)
            selected, _ = policy.predict(encode(sim), deterministic=True)
            return int(selected.item())
    else:
        choose = None
    report = play(engine, algorithm, choose)
    if report["received"] != report["completed"] + report["missed"]:
        raise RuntimeError(f"Lost booking outcomes for {name} and seed {seed}")
    if report["violations"] or report["peak_yard"] > 4:
        raise RuntimeError(f"Physical constraint violation for {name} and seed {seed}")
    return {"policy": name, "phase": phase, "algorithm": algorithm, "stream_seed": seed, **report}


def aggregate(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["policy"]].append(row)
    return [
        {"policy": name, "phase": group[0]["phase"], "algorithm": group[0]["algorithm"], "streams": len(group),
         **{f"{key}_{label}": round(stat(row.get(key, 0) for row in group), 8)
            if label == "mean" or len(group) > 1 else 0
            for key in SCORES for label, stat in (("mean", mean), ("sd", stdev))}}
        for name, group in groups.items()
    ]


def coverage_gap(row, baseline):
    return min(row["completion_rate_mean"] - baseline["completion_rate_mean"],
               row["urgent_completion_rate_mean"] - baseline["urgent_completion_rate_mean"])


def nominate(rows, reference):
    def key(row):
        gap = coverage_gap(row, reference)
        covered = gap >= -1e-12
        return (not covered, 0 if covered else -gap, row["p90_wait_mean"], row["cost_mean"], row["policy"])
    return min(rows, key=key)


def evaluate(config, seeds, runs, results, models, workers):
    packages = [(named(phase, algorithm, seed), phase, algorithm)
                for phase in PHASES for algorithm in ALGORITHMS for seed in seeds]
    references = [("astar", "reference", "astar"), ("random", "reference", "random")]
    evaluation = lambda entries, suite: [(name, phase, algorithm, seed, config, runs)
                                          for name, phase, algorithm in entries for seed in suite]
    validation = pool_map(score_one, evaluation(references[:1] + packages, VALIDATION_SEEDS), workers)
    reference, *scores = aggregate(validation)
    selection = []
    for phase in PHASES:
        for algorithm in ALGORITHMS:
            compatible = [row for row in scores if row["phase"] == phase and row["algorithm"] == algorithm]
            selection.append(nominate(compatible, reference))
    write_rows(results / "validation-streams.csv", validation)
    write_rows(results / "validation-selection.csv", selection)
    print("Validation candidates:", ", ".join(row["policy"] for row in selection), flush=True)
    selected = [(row["policy"], row["phase"], row["algorithm"]) for row in selection]
    heldout = pool_map(score_one, evaluation(references + selected, TEST_SEEDS), workers)
    benchmark = aggregate(heldout)
    rows = {row["policy"]: row for row in benchmark}
    for row in benchmark:
        row["qualifies_for_promotion"] = (
            row["phase"] != "reference"
            and row["p90_wait_mean"] < rows["astar"]["p90_wait_mean"]
            and coverage_gap(row, rows["astar"]) >= -1e-12
            and row["violations_mean"] == 0
        )
    write_rows(results / "heldout-streams.csv", heldout)
    write_rows(results / "benchmark-summary.csv", benchmark)
    for name, phase, algorithm in selected:
        if phase != "joint":
            continue
        source = runs / f"{name}.zip"
        metadata = json.loads((runs / f"{name}.json").read_text())
        if sha256(source.read_bytes()).hexdigest() != metadata["sha256"]:
            raise ValueError(f"Checkpoint checksum mismatch for {name}")
        models.mkdir(parents=True, exist_ok=True)
        copyfile(source, models / f"{algorithm}.zip")
        write_json(models / f"{algorithm}.json", metadata | {
            "selected_checkpoint": name, "validation_seeds": VALIDATION_SEEDS, "heldout_seeds": TEST_SEEDS,
            "qualifies_for_promotion": rows[name]["qualifies_for_promotion"],
            "heldout_mean_p90_wait": rows[name]["p90_wait_mean"],
            "heldout_completion_rate": rows[name]["completion_rate_mean"],
            "heldout_urgent_completion_rate": rows[name]["urgent_completion_rate_mean"],
        })
    write_json(results / "training-summary.json", {"years": config.years, "offline_only": True,
               "observation_size": OBSERVATIONS, "validation_seeds": VALIDATION_SEEDS, "test_seeds": TEST_SEEDS,
               "benchmark": benchmark})
    print(f"Evaluated {len(heldout)} held-out replays and saved offline PPO and DQN policies under {models}", flush=True)


def simulate(config, seed, results):
    scenario = list(day_stream(seed, config))
    by_month = defaultdict(lambda: defaultdict(int))
    for day in scenario:
        row = by_month[day.date.strftime("%Y-%m")]
        row["operating_days"] += 1
        row["bookings"] += len(day.requests)
        row["urgent"] += sum(job.urgent for job in day.requests)
        row["peak_days"] += day.peak
        row["worker_days"] += day.workers
    months = [{"month": month, **row} for month, row in by_month.items()]
    engine = BookingStudy(seed, config, scenario, trace=True)
    outcome = play(engine, "astar")
    if outcome["received"] != outcome["completed"] + outcome["missed"] or outcome["violations"]:
        raise RuntimeError("Representative simulation failed accounting or feasibility")
    write_rows(results / "simulation-monthly.csv", months)
    # Keep an inspectable beginning of the trace. Aggregate metrics cover every operating day.
    def timestamp(at):
        return datetime.combine(calendar_day(at), time(at % 1440 // 60, at % 60), ZoneInfo(MYT)).isoformat()

    calendar = []
    for entry in engine.ledger.log[:300]:
        row = asdict(entry)
        row.pop("at")
        score = row.pop("score") or {}
        calendar.append({"time_myt": timestamp(entry.at), "target_week": week(entry.day), **row,
                         "priority": entry.score.total if entry.score else None, **score})
    write_rows(results / "calendar-audit.csv", calendar)
    write_rows(results / "dispatch-trace.csv", [
        row | {"start": timestamp(row["start"]), "actual_stop": timestamp(row["actual_stop"]),
               "buffer_until": timestamp(row["buffer_until"])} for row in engine.trace[:100]
    ])
    write_json(results / "simulation-summary.json", {"seed": seed, "config": asdict(config), "metrics": outcome})
    print(f"Replayed {config.years} years, {outcome['operating_days']} operating days, {outcome['received']} requests", flush=True)


def main():
    parser = argparse.ArgumentParser(description="PrideLogix offline inbound simulator and policy study")
    parser.add_argument("command", choices=("simulate", "baseline", "train", "evaluate"))
    parser.add_argument("--years", type=int, default=3)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--seeds", type=int, nargs="+", default=TRAINING_SEEDS)
    parser.add_argument("--steps", type=int, default=STEPS)
    parser.add_argument("--min-streams", type=int, default=2)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--results", type=Path, default=RESULTS)
    parser.add_argument("--runs", type=Path, default=RUNS)
    parser.add_argument("--models", type=Path, default=MODELS)
    args = parser.parse_args()
    config = Config(years=args.years)
    if args.command == "simulate":
        simulate(config, args.seed, args.results)
    elif args.command == "baseline":
        write_rows(args.results / "stage3-baselines.csv", baseline_rows(config, TEST_SEEDS))
        write_rows(args.results / "stage4-booking-baselines.csv", baseline_rows(config, TEST_SEEDS, BookingStudy))
    elif args.command == "train":
        train(config, args.seeds, args.steps, args.min_streams, args.runs, args.results, args.jobs)
    else:
        evaluate(config, args.seeds, args.runs, args.results, args.models, args.jobs)


if __name__ == "__main__":
    main()
