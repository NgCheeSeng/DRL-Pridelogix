import unittest

import numpy as np
from stable_baselines3.common.env_checker import check_env

from model.learning import FEATURE_VERSION, OBSERVATIONS, WarehouseEnv
from model.simulator import Config


class LearningTests(unittest.TestCase):
    def test_dispatch_and_booking_share_versioned_observations(self):
        for phase in ("dispatch", "joint"):
            env = WarehouseEnv(phase, Config(years=1))
            check_env(env)
            first, _ = env.reset(seed=42)
            again, _ = env.reset(seed=42)
            self.assertTrue(np.array_equal(first, again))
            self.assertEqual(first.shape, (OBSERVATIONS,))
            self.assertEqual(OBSERVATIONS, 189)
            self.assertEqual(FEATURE_VERSION, 3)
            self.assertEqual(env.engine.phase, "booking" if phase == "joint" else "dispatch")

    def test_invalid_booking_action_falls_back_without_confirmation(self):
        env = WarehouseEnv("joint", Config(years=1))
        _, before = env.reset(seed=42)
        _, reward, _, _, after = env.step(8)
        self.assertLessEqual(reward, -1.2)
        self.assertEqual(after.get("fallbacks", 0), 1)
        self.assertEqual(after.get("confirmed", 0), before.get("confirmed", 0))
