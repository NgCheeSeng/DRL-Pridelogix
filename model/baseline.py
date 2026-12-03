import argparse
import csv
from collections.abc import Iterable
from heapq import heappop, heappush
from itertools import count
from pathlib import Path
from random import Random
from time import perf_counter

from .dispatch import HOLD, Dispatch, slots
from .simulator import BUFFER, TEAM_LIMITS, Config, shift, stamp


ASTAR_LIMIT = 128
TEST_SEEDS = tuple(600_000_000 + number for number in range(11, 16))


def projected_options(sim, item, busy, earliest, closing, staff):
    job = item.request
    minimum, maximum = TEAM_LIMITS[job.vehicle]
    eligible = []
    for workers in range(minimum, min(maximum, staff) + 1):
        length = sim.estimates(job, workers).p90 + BUFFER
        for dock, vehicles in sim.docks.items():
            if job.vehicle not in vehicles:
                continue
            for start in slots(earliest, closing - length + 1):
                end = start + length
                overlap = [(name, left, right, used) for name, left, right, used in busy
                           if start < right and left < end]
                if any(name == dock for name, *_ in overlap):
                    continue
                edges = [start, *(left for _, left, _, _ in overlap if left > start)]
                if any(sum(used for _, left, right, used in overlap if left <= edge < right) + workers > staff
                       for edge in edges):
                    continue
                eligible.append((end, workers, dock, start))
                break
    return sorted(eligible)[:2]


def service_cost(item, start):
    preference = item.request.preference
    outside_preference = preference and ((start % 1440 < 720) != (preference == "morning"))
    return max(0, start - item.arrival) + 15 * bool(outside_preference)


def astar(sim, limit=ASTAR_LIMIT):
    """Bounded search over known ready jobs and projected resource intervals."""
    assignments = [(index, option) for index, option in sim.actions.items() if option.kind == "assign"]
    if not assignments:
        return HOLD
    # A job blocked right now can still be served after a known reservation releases.
    ranked = sorted(sim.ready.values(), key=lambda record: (-sim.score(record).total,
                                                             record.arrival, record.request.id))
    ready = {record.request.id: record for record in ranked}
    pending = tuple(ready)
    staff = sim.rosters[sim.day] - sim.shortage
    closing = stamp(sim.day, shift(sim.day)[1])
    busy = tuple((dock, sim.now, max(sim.now + 15, block.estimated_release), block.workers)
                 for dock, block in sim.active.items())
    frontier, serial = [], count()

    def enqueue(first, remaining, holds, floor, cost):
        lower_bound = sum(min(max(0, floor - ready[job].arrival), 1080 if ready[job].request.urgent else 540)
                          for job in remaining)
        heappush(frontier, (cost + lower_bound, next(serial), cost, first, remaining, holds, floor))

    for index, option in assignments:
        holds = busy + ((option.dock, option.start, option.start + option.estimates.p90 + BUFFER, option.workers),)
        enqueue(index, tuple(job for job in pending if job != option.job_id), holds, sim.now,
                service_cost(ready[option.job_id], option.start))
    enqueue(HOLD, pending, busy, sim.now + 15, 0)

    best = assignments[0][0]
    for _ in range(limit):
        if not frontier:
            break
        _, _, cost, first, remaining, holds, floor = heappop(frontier)
        if not remaining:
            return first
        for identifier in remaining:
            rest = tuple(job for job in remaining if job != identifier)
            item = ready[identifier]
            for finish, workers, dock, start in projected_options(sim, item, holds, floor, closing, staff):
                enqueue(first, rest, holds + ((dock, start, finish, workers),), floor, cost + service_cost(item, start))
        identifier = remaining[0]
        item = ready[identifier]
        enqueue(first, remaining[1:], holds, floor, cost + (1080 if item.request.urgent else 540))
    if frontier:
        sim.metrics["astar_budget_hits"] += 1
        best = frontier[0][3]
    return best


def fixed_booking(sim):
    for slot in (0, 1, 2, 3):
        if slot in sim.actions:
            return slot
    raise RuntimeError("Booking decisions require a waitlist option")


def play(sim, policy, choose=None):
    rng = Random(sim.seed ^ 0xF1A9E)
    elapsed = 0.0
    while sim.seek():
        start = perf_counter()
        if choose:
            index = choose(sim)
        elif sim.phase == "booking":
            index = fixed_booking(sim)
        elif policy == "random":
            index = rng.choice(tuple(sim.actions))
        else:
            index = astar(sim)
        elapsed += perf_counter() - start
        if index not in sim.actions:
            sim.metrics["fallbacks"] += 1
            sim.cost += 72
            index = 3 if sim.phase == "booking" else HOLD
        sim.act(sim.actions[index])
    report = sim.report()
    report["policy_ms_per_decision"] = round(1000 * elapsed / max(1, report["decisions"]), 6)
    return report


def baseline_rows(config: Config, seeds: Iterable[int], environment=Dispatch):
    rows = []
    for seed in seeds:
        for name in ("astar", "random"):
            rows.append({"seed": seed, "policy": name, **play(environment(seed, config), name)})
    return rows


def write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Replay matched offline dispatch baselines")
    parser.add_argument("--years", type=int, default=3)
    parser.add_argument("--output", type=Path, default=Path("model/results/stage3-baselines.csv"))
    args = parser.parse_args()
    rows = baseline_rows(Config(years=args.years), TEST_SEEDS)
    write_rows(args.output, rows)
    print(f"Wrote {len(rows)} paired baseline rows to {args.output}")
