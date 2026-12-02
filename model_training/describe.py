import csv
import json
from dataclasses import asdict
from pathlib import Path

from pridelogix.domain import SLOT, Warehouse
from pridelogix.scheduler import DEFER_COST, FEATURE_VERSION, MAX_ACTIONS, OBSERVATION_SIZE

from .environment import INVALID_COST, OVERNIGHT_COST
from .settings import (BENCHMARK_ASTAR_LIMIT, GAMMA, HYPERPARAMETERS, LEARNING_RATE,
                       NETWORK, SEEDS, STEPS)
from .stream import DemandConfig, clock, profile


def describe(output: Path, results: Path, config: DemandConfig, seed: int):
    site = Warehouse()
    benchmark_path = results / "benchmark-summary.csv"
    benchmark = []
    if benchmark_path.is_file():
        with benchmark_path.open(newline="") as source:
            benchmark = [row for row in csv.DictReader(source) if row["years"] == str(config.years)]
    progress = {}
    progress_path = results / "training-progress.csv"
    if progress_path.is_file():
        with progress_path.open(newline="") as source:
            for row in csv.DictReader(source):
                progress[row["checkpoint"]] = row
    data = {
        "recommendation": "Train on a multi-year stream of booking changes, then compare the learned policies with A* before deployment.",
        "pillars": [
            {"title": "Simulate demand as it arrives", "detail": "Reveal bookings, urgent requests, and ETA amendments in order. Generate seasonality, sustained demand peaks, and occasional crew shortages."},
            {"title": "Learn feasible scheduling choices", "detail": "PPO and DQN see the same observation and choose from the same buffered dock and crew assignments. Carry unfinished work to subsequent operating days."},
            {"title": "Validate before deployment", "detail": "Rank checkpoints on a separate chronological stream. Benchmark both algorithms, bounded A*, and feasible random choices on matched held-out streams, then hot-swap a checkpoint in the calendar."},
        ],
        "demand": asdict(config),
        "warehouse": {"shift": [site.shift_start, site.shift_end], "buffer_minutes": site.buffer_minutes, "slot_minutes": SLOT,
                      "docks": [dock.model_dump() for dock in site.docks], "crews": site.crews,
                      "release_times": [clock(value) for value in config.waves]},
        "profile": profile(seed, config),
        "state": [
            {"name": "Clock and calendar", "detail": "Calendar date, operating day, current reveal time, shift boundaries, and episode horizon."},
            {"name": "Pending jobs", "detail": "Revealed booking IDs, vehicle and direction, urgent flag, expected arrival, latest reported ETA, arrival-window deadline, service estimate, preparation estimate, and carry-over age."},
            {"name": "Resources and commitments", "detail": "Dock vehicle compatibility, crew availability and blocks, buffered resource intervals, and assignments already committed in the shift."},
            {"name": "Demand generator and counters", "detail": "The simulator tracks growth, seasonality, hidden peak regime, seeded randomness, future input, and cumulative KPIs. Future requests and the hidden regime are excluded from the policy observation."},
        ],
        "observations": {
            "size": OBSERVATION_SIZE, "version": FEATURE_VERSION,
            "global": ["Pending job count", "Assigned and retained reservation count", "Dock count", "Crew count",
                       "Buffer minutes", "Current clock", "Day of week", "Urgent pending count", "Carry-over pending count"],
            "candidate": ["Valid-slot flag", "Assignment or deferral", "Container flag", "Outbound flag",
                          "Service duration", "Arrival-window deadline", "Proposed service start", "Dock index",
                          "Crew index", "Immediate cost", "Urgent flag", "Preparation duration", "Latest reported ETA",
                          "Carry-over age"],
        },
        "actions": {"size": MAX_ACTIONS, "items": [
            {"name": "Assign a job", "detail": "Select the candidate's job, dock, crew and start time. Up to two earliest feasible options are offered for each of up to four urgent-first pending jobs."},
            {"name": "Defer the first pending job", "detail": "Leave it in the queue for the next information wave or operating day. The deployment panel flags it for staff review."},
            {"name": "Padded index", "detail": "Unused slots are marked invalid. An invalid selection safely uses candidate zero and incurs a training penalty."},
        ]},
        "reward": {"defer": DEFER_COST, "urgent_defer": DEFER_COST + 360, "carry": OVERNIGHT_COST,
                   "invalid": INVALID_COST, "scale": DEFER_COST, "lateness_weight": 3, "urgent_lateness_weight": 6},
        "learning": {"network": NETWORK, "gamma": GAMMA, "learning_rate": LEARNING_RATE,
                     "default_decisions": STEPS, "training_seeds": SEEDS, "device": "CPU", "optimizer": "Adam",
                     "astar_max_expansions_per_wave": BENCHMARK_ASTAR_LIMIT,
                     "algorithms": {
                         "ppo": HYPERPARAMETERS["ppo"] | {"activation": "Tanh", "max_grad_norm": 0.5,
                                                          "normalize_advantage": True},
                         "dqn": HYPERPARAMETERS["dqn"] | {"activation": "ReLU", "max_grad_norm": 10},
                     }},
        "benchmark": benchmark,
        "training_runs": list(progress.values()),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(data, indent=2, default=str) + "\n")
