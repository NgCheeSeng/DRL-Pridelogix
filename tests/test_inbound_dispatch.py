import unittest
from dataclasses import replace

from model.dispatch import Dispatch, scripted
from model.simulator import Config, Day, stamp
from test_inbound_simulator import MONDAY, SATURDAY, request


class DispatchTests(unittest.TestCase):
    def test_shared_workers_compatible_docks_and_real_completion(self):
        jobs = (request("A", eta=480), request("B", eta=480, vehicle="lorry", size="medium"))
        env = Dispatch(10, Config(years=1, eta_delay_rate=0), [Day(MONDAY, 6, False, False, jobs)], confirmed=True, trace=True)
        choices = env.seek()
        self.assertEqual(env.now, stamp(MONDAY, 480))
        option = next(item for item in choices if item.job_id == "A" and item.workers >= 5)
        env.act(option)
        self.assertEqual(env.metrics["completed"], 0)
        self.assertEqual(env.seek()[0].job_id, "B")
        self.assertGreater(env.now, stamp(MONDAY, 480))
        scripted(env)
        self.assertEqual(env.metrics["completed"], 2)
        self.assertEqual(env.metrics["violations"], 0)
        self.assertTrue(all(row["workers_in_use"] <= row["roster"] for row in env.trace))

    def test_opening_forecast_does_not_schedule_already_active_job_twice(self):
        job = request("opening", day=SATURDAY, eta=480, released=stamp(SATURDAY, 480),
                      cargo="loose", size="high-cube", skus=12, special=True)
        env = Dispatch(1, Config(years=1, eta_delay_rate=0), [Day(SATURDAY, 6, False, False, (job,))],
                       confirmed=True, trace=True)
        scripted(env)
        self.assertEqual(env.metrics["completed"], 1)
        self.assertTrue(any(row.reason == "revalidated" for row in env.ledger.log))
        self.assertFalse(any(row.reason == "revalidation_at_risk" for row in env.ledger.log))

    def test_shortage_waits_for_an_idle_worker_without_interrupting_service(self):
        jobs = (request("in-progress", eta=480),)
        env = Dispatch(10, Config(years=1, eta_delay_rate=0), [Day(MONDAY, 6, False, True, jobs)], confirmed=True)
        choices = env.seek()
        env.act(next(item for item in choices if item.workers == 6))
        result = scripted(env)
        self.assertEqual(result["completed"], 1)
        self.assertGreater(result["deferred_shortage_worker_minutes"], 0)
        self.assertEqual(result["violations"], 0)

    def test_a_fifth_container_waits_outside(self):
        jobs = tuple(request(str(index), eta=480) for index in range(5))
        env = Dispatch(1, Config(years=1, eta_delay_rate=0), [Day(MONDAY, 10, True, False, jobs)], confirmed=True)
        env.seek()
        self.assertEqual(env.metrics["peak_yard"], 4)
        self.assertEqual(env.metrics["peak_outside"], 1)
        scripted(env)
        self.assertGreater(env.metrics["vehicle_wait_minutes"], 0)
        self.assertEqual(env.metrics["received"], env.metrics["completed"] + env.metrics["missed"])

    def test_late_saturday_assignment_is_not_feasible(self):
        job = request("rush", day=SATURDAY, eta=930, urgent=True, released=stamp(SATURDAY, 900))
        env = Dispatch(1, Config(years=1, eta_delay_rate=0), [Day(SATURDAY, 10, True, False, (job,))], confirmed=True)
        scripted(env)
        self.assertEqual(env.metrics["completed"], 0)
        self.assertEqual(env.metrics["missed"], 1)
