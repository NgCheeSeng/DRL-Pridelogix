import unittest
from collections import Counter
from datetime import date
from pathlib import Path

from model_training.experiment import run_stream
from model_training.environment import WarehouseEnv
from model_training.stream import DemandConfig, days, profile
from pridelogix.domain import Warehouse
from pridelogix.policy import load_policy
from pridelogix.scheduler import FEATURE_VERSION, LEGACY_OBSERVATION_SIZE, OBSERVATION_SIZE, SchedulingProblem, plan_day


class StreamTests(unittest.TestCase):
    def test_profile_spans_three_years_with_urgent_jobs_and_peaks(self):
        config = DemandConfig()
        sample = profile(42, config)
        self.assertEqual(len(sample["months"]), 36)
        self.assertEqual(sample["months"][0]["month"], "2026-01")
        self.assertGreater(sum(month["urgent"] for month in sample["months"]), 0)
        self.assertGreater(sum(month["peak_days"] for month in sample["months"]), 0)
        self.assertEqual(sample, profile(42, config))

    def test_observation_exposes_only_current_bookings(self):
        config = DemandConfig(years=1)
        env = WarehouseEnv(config)
        observation, _ = env.reset(seed=42, options={"stream_seed": 42})
        self.assertEqual(observation.shape, (OBSERVATION_SIZE,))
        self.assertEqual(FEATURE_VERSION, 2)
        expected = next(days(42, config))
        self.assertEqual(env.date, expected.date)
        self.assertLess(env.clock, expected.waves[-1].clock)
        self.assertFalse({job.id for job in expected.waves[-1].jobs} & set(env.problem.tasks))
        self.assertTrue(env.observation_space.contains(observation))

    def test_three_year_episode_conserves_every_booking_and_ends(self):
        env = WarehouseEnv(DemandConfig())
        _, _ = env.reset(seed=42)
        seen = Counter()
        for _ in range(65_000):
            seen[env.date.year] += 1
            self.assertTrue(all(action.assignment is None or action.assignment.crew_start >= env.clock
                                for action in env.actions))
            observation, _, terminated, truncated, info = env.step(0)
            self.assertTrue(env.observation_space.contains(observation))
            self.assertFalse(truncated)
            if terminated:
                break
        self.assertTrue(terminated)
        self.assertEqual(set(seen), {2026, 2027, 2028})
        self.assertEqual(info["received"], info["scheduled"] + info["missed"])
        self.assertGreater(info["carried"], 0)
        self.assertGreater(info["eta_updates"], 0)
        self.assertGreater(info["urgent_received"], 0)
        self.assertLess(env.date, date(2029, 1, 1))

    def test_legacy_and_new_checkpoints_work_on_same_day(self):
        directory = Path(__file__).resolve().parents[1] / "model_training" / "models"
        booking = next(job for day in days(42, DemandConfig(years=1)) for wave in day.waves for job in wave.jobs)
        problem = SchedulingProblem([booking], Warehouse())
        actions = problem.actions(problem.initial)
        self.assertEqual(len(problem.observation(problem.initial, actions, version=1)), LEGACY_OBSERVATION_SIZE)
        for name, version in (("dqn-s11", 1), ("dqn-stream-s11", FEATURE_VERSION)):
            policy = load_policy(directory, name)
            self.assertEqual(policy.feature_version, version)
            plan = plan_day([booking], Warehouse(), policy)
            self.assertEqual(plan.policy, name)
            self.assertEqual(len(plan.assignments) + len(plan.deferred), 1)

    def test_astar_benchmark_consumes_same_year_of_inputs_as_random(self):
        config = DemandConfig(years=1)
        scored = run_stream(config, 60, "astar")
        random = run_stream(config, 60, "random")
        for metric in ("received", "urgent_received", "reported_eta_updates", "peak_days", "operating_days"):
            self.assertEqual(scored[metric], random[metric])
        self.assertEqual(scored["received"], scored["scheduled"] + scored["missed"])
