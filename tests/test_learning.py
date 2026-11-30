import unittest

from stable_baselines3.common.env_checker import check_env

from pridelogix.learning import SchedulingEnv
from pridelogix.scenarios import synthetic_day


class LearningTests(unittest.TestCase):
    def test_gymnasium_contract_and_repeatable_scenarios(self):
        environment = SchedulingEnv()
        check_env(environment, warn=True)
        first, _ = environment.reset(seed=17)
        again, _ = environment.reset(seed=17)
        self.assertTrue((first == again).all())
        self.assertEqual(synthetic_day(18, stress=True), synthetic_day(18, stress=True))
