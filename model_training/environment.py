from dataclasses import dataclass, replace

import gymnasium as gym
import numpy as np

from pridelogix.domain import Booking, Warehouse
from pridelogix.scheduler import DEFER_COST, MAX_ACTIONS, OBSERVATION_SIZE, SchedulingProblem

from .stream import DemandConfig, days


OVERNIGHT_COST = 180
INVALID_COST = 72


@dataclass(frozen=True)
class PendingBooking:
    booking: Booking
    age: int = 0
    current_eta: str | None = None


class WarehouseEnv(gym.Env):
    """A chronological stream of booking releases, decisions, and overnight carryovers."""

    def __init__(self, config: DemandConfig | None = None):
        self.config = config or DemandConfig()
        self.observation_space = gym.spaces.Box(0.0, 4.0, shape=(OBSERVATION_SIZE,), dtype=np.float32)
        self.action_space = gym.spaces.Discrete(MAX_ACTIONS)

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        stream_seed = (options or {}).get("stream_seed")
        if stream_seed is None:
            stream_seed = int(self.np_random.integers(0, 300_000_000))
        self.source = iter(days(stream_seed, self.config))
        self.pending = {}
        self.reservations = []
        self.operating_day = None
        self.waves = iter(())
        self.actions = []
        self.metrics = {key: 0 for key in (
            "received", "scheduled", "missed", "urgent_received", "urgent_scheduled", "late", "wait_minutes",
            "carried", "eta_updates", "reported_eta_updates", "peak_days", "operating_days", "cost", "fallbacks",
        )}
        self.terminated = False
        self.reveal_until_decision()
        return self.observe(), self.info()

    def info(self):
        return {**self.metrics, "date": self.date.isoformat(), "clock": self.clock,
                "visible_pending": len(self.pending)}

    def observe(self):
        if self.terminated:
            return np.zeros(OBSERVATION_SIZE, dtype=np.float32)
        return np.asarray(self.problem.observation(self.state, self.actions), dtype=np.float32)

    def reveal_until_decision(self) -> int:
        penalty = 0
        while True:
            wave = next(self.waves, None)
            if wave is None:
                upcoming = next(self.source, None)
                if upcoming is None:
                    missed = len(self.pending)
                    penalty += sum(DEFER_COST + (360 if row.booking.urgent else 0) for row in self.pending.values())
                    self.metrics["missed"] += missed
                    self.pending.clear()
                    self.terminated = True
                    self.actions = []
                    return penalty
                aged = {}
                for identifier, row in self.pending.items():
                    if row.age >= self.config.max_carry_days:
                        self.metrics["missed"] += 1
                        penalty += DEFER_COST + (360 if row.booking.urgent else 0)
                    else:
                        self.metrics["carried"] += 1
                        penalty += OVERNIGHT_COST
                        aged[identifier] = replace(row, age=row.age + 1, current_eta=None)
                self.pending = aged
                self.operating_day = upcoming
                self.date = upcoming.date
                self.metrics["operating_days"] += 1
                self.metrics["peak_days"] += upcoming.peak
                self.waves = iter(upcoming.waves)
                self.reservations = []
                continue

            self.clock = wave.clock
            for job in wave.jobs:
                self.pending[job.id] = PendingBooking(job)
                self.metrics["received"] += 1
                self.metrics["urgent_received"] += job.urgent
            for identifier, eta in wave.eta_updates:
                self.metrics["reported_eta_updates"] += 1
                if identifier in self.pending:
                    self.pending[identifier] = replace(self.pending[identifier], current_eta=eta)
                    self.metrics["eta_updates"] += 1
            if not self.pending:
                continue

            jobs = []
            arrivals, carried = {}, {}
            for identifier, row in self.pending.items():
                if row.age:
                    jobs.append(row.booking.model_copy(update={"day": self.date, "eta": "08:00", "arrival_until": "08:00"}))
                    carried[identifier] = row.age
                else:
                    jobs.append(row.booking)
                if row.current_eta:
                    arrivals[identifier] = row.current_eta
            site = Warehouse(unavailable=list(self.operating_day.unavailable), arrivals=arrivals)
            self.problem = SchedulingProblem(jobs, site, as_of=self.clock, retained=tuple(self.reservations), carried=carried)
            self.state = self.problem.initial
            self.actions = self.problem.actions(self.state)
            return penalty

    def step(self, action):
        if self.terminated:
            raise RuntimeError("Reset the simulator before taking another action")
        valid = 0 <= action < len(self.actions)
        selected = self.actions[action if valid else 0]
        assignment = selected.assignment
        self.state = self.problem.advance(self.state, selected)
        cost = selected.cost
        if assignment is not None:
            self.reservations.append(assignment)
            self.pending.pop(assignment.booking_id)
            self.metrics["scheduled"] += 1
            self.metrics["late"] += assignment.late
            self.metrics["wait_minutes"] += max(0, assignment.start - selected.task.ready)
            self.metrics["urgent_scheduled"] += selected.task.booking.urgent
        if not valid:
            self.metrics["fallbacks"] += 1
        if self.state.pending:
            self.actions = self.problem.actions(self.state)
        else:
            cost += self.reveal_until_decision()
        self.metrics["cost"] += cost
        reward = -(cost + (0 if valid else INVALID_COST)) / DEFER_COST
        return self.observe(), reward, self.terminated, False, self.info()
