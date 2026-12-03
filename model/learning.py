import gymnasium as gym
import numpy as np

from .baseline import fixed_booking
from .booking import BookingStudy
from .dispatch import HOLD
from .simulator import Config, YARD_CAPACITY, shift, stamp


FEATURE_VERSION = 3
GLOBALS = 18
CANDIDATE_FIELDS = 19
ACTIONS = 9
OBSERVATIONS = GLOBALS + ACTIONS * CANDIDATE_FIELDS
ACTION_TYPES = {"accept": 1, "alternate": 2, "exception": 3, "waitlist": 4, "assign": 5, "hold": 6}
SIZE_CODES = {"20": 1, "40": 2, "high-cube": 3, "small": 1, "medium": 2, "large": 3}
PREFERENCE_CODES = {"morning": 0.5, "afternoon": 1.0}


def encode(sim):
    vector = np.zeros(OBSERVATIONS, dtype=np.float32)
    booking = sim.phase == "booking"
    target = sim.backlog[0].request.day if booking else sim.day
    workers = sim.rosters.get(target, 6)
    ready = tuple(sim.ready.values())
    confirmed = tuple(sim.confirmed.get(target, {}).values())
    reviews_pending = max(0, sim.metrics["review_requested"] - sim.metrics["review_resolved"])
    vector[:GLOBALS] = (
        booking, sim.now % 1440 / 1440, sim.day.weekday() / 6,
        sum(item.request.vehicle == "lorry" for item in ready) / 16,
        sum(item.request.vehicle == "container" for item in ready) / 16,
        sum(item.request.urgent for item in ready) / 16,
        sum(item.status == "confirmed" for item in confirmed) / 16,
        (len(sim.docks) - len(sim.active)) / len(sim.docks),
        (sim.free_workers if target == sim.day else workers) / 10,
        len(sim.yard) / YARD_CAPACITY, len(sim.outside) / 16,
        sum(item.request.vehicle == "container" for item in confirmed) / 16,
        sum(item.request.vehicle == "lorry" for item in confirmed) / 16,
        reviews_pending / 16, sum(item.request.day < sim.day for item in ready) / 16,
        workers / 10, shift(target)[1] / 1440, target in sim.rosters,
    )
    for index, action in sim.actions.items():
        offset = GLOBALS + index * CANDIDATE_FIELDS
        vector[offset] = 1
        vector[offset + 1] = ACTION_TYPES[action.kind] / len(ACTION_TYPES)
        if action.job_id is None:
            continue
        record = sim.records[action.job_id]
        job = record.request
        estimates = action.estimates
        expected = record.expected if record.expected is not None else stamp(action.target or job.day, job.eta)
        arrival_or_eta = record.arrival if record.arrival is not None else expected
        vector[offset + 2:offset + CANDIDATE_FIELDS] = (
            job.vehicle == "container", job.urgent, PREFERENCE_CODES.get(job.preference, 0),
            ((action.target - job.day).days / 21) if action.target else 0,
            action.start % 1440 / 1440 if action.start is not None else 0,
            expected % 1440 / 1440,
            estimates.p10 / 720 if estimates else 0, estimates.p50 / 720 if estimates else 0,
            estimates.p90 / 720 if estimates else 0,
            (list(sim.docks).index(action.dock) + 1) / len(sim.docks) if action.dock else 0,
            action.workers / 10, action.forecast_load,
            max(0, action.start - arrival_or_eta) / 600 if action.start is not None else 0,
            (sim.now - job.released) / (21 * 1440), action.priority / 100,
            SIZE_CODES.get(job.size, 0) / 3, {"loose": 1.0, "palletised": 0.5}.get(job.cargo, 0),
        )
    return np.clip(vector, 0, 1, out=vector)


class WarehouseEnv(gym.Env):
    def __init__(self, phase: str, config: Config):
        if phase not in {"dispatch", "joint"}:
            raise ValueError("Choose dispatch or joint training")
        self.phase = phase
        self.config = config
        self.action_space = gym.spaces.Discrete(ACTIONS)
        self.observation_space = gym.spaces.Box(0.0, 1.0, shape=(OBSERVATIONS,), dtype=np.float32)

    def _seek(self):
        while self.engine.seek():
            if self.phase == "joint" or self.engine.phase == "dispatch":
                return encode(self.engine)
            self.engine.act(self.engine.actions[fixed_booking(self.engine)])
        return np.zeros(OBSERVATIONS, dtype=np.float32)

    def info(self):
        return {"date": self.engine.day.isoformat(), "phase": self.engine.phase,
                "completed": self.engine.metrics["completed"], "confirmed": self.engine.metrics["confirmed"],
                "fallbacks": self.engine.metrics["fallbacks"]}

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        stream = (options or {}).get("stream_seed")
        if stream is None:
            stream = int(self.np_random.integers(0, 300_000_000))
        self.engine = BookingStudy(stream, self.config)
        self.previous_cost = 0
        return self._seek(), self.info()

    def step(self, action):
        if self.engine.terminated:
            raise RuntimeError("Reset before taking another action")
        if action not in self.engine.actions:
            self.engine.metrics["fallbacks"] += 1
            self.engine.cost += 72
            action = 3 if self.engine.phase == "booking" else HOLD
        self.engine.act(self.engine.actions[action])
        observation = self._seek()
        reward = -(self.engine.cost - self.previous_cost) / 60
        self.previous_cost = self.engine.cost
        return observation, reward, self.engine.terminated, False, self.info()
