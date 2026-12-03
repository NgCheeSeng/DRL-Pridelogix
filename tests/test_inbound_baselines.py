import unittest

from model.baseline import astar, baseline_rows
from model.dispatch import HOLD, Dispatch
from model.simulator import Config, Day, stamp
from test_inbound_simulator import MONDAY, request


class BaselineTests(unittest.TestCase):
    def test_astar_can_hold_for_a_blocked_urgent_vehicle(self):
        requests = (
            request("opening", eta=570, load_seed=1),
            request("urgent", eta=810, urgent=True),
            request("lorry", eta=810, vehicle="lorry", size="large"),
        )
        env = Dispatch(42, Config(years=1, eta_delay_rate=0), [Day(MONDAY, 7, False, False, requests)], confirmed=True)
        start = env.seek()
        env.act(next(action for action in start if action.workers == 5))
        env.seek()
        self.assertEqual(env.now, stamp(MONDAY, 810))
        self.assertEqual({option.job_id for option in env.actions.values() if option.job_id}, {"lorry"})
        self.assertEqual(astar(env), HOLD)

    def test_paired_streams_conserve_jobs_and_have_stable_outcomes(self):
        first = baseline_rows(Config(years=1), [60])
        second = baseline_rows(Config(years=1), [60])
        self.assertEqual({row["policy"] for row in first}, {"astar", "random"})
        for left, right in zip(first, second, strict=True):
            self.assertEqual({key: item for key, item in left.items() if key != "policy_ms_per_decision"},
                             {key: item for key, item in right.items() if key != "policy_ms_per_decision"})
            self.assertEqual(left["violations"], 0)
            self.assertEqual(left["received"], left["completed"] + left["missed"])
        for key in ("received", "urgent_received", "confirmed", "operating_days", "peak_days"):
            self.assertEqual(first[0][key], first[1][key])
