import unittest

from model.baseline import play
from model.booking import BookingStudy
from model.simulator import Config, Day, stamp
from test_inbound_simulator import MONDAY, NEXT, request


class BookingTests(unittest.TestCase):
    def run_review(self, vehicle, probabilities, extra=1):
        is_container = vehicle == "container"
        limit = 3 if is_container else 5
        jobs = tuple(
            request(f"X{index}", eta=480, vehicle=vehicle, size="20" if is_container else "small")
            for index in range(limit + extra)
        )
        config = Config(years=1, eta_delay_rate=0, review_probabilities=probabilities)
        env = BookingStudy(1, config, [Day(MONDAY, 10, False, False, jobs)],
                           docks={"mixed": ("container", "lorry"), "second": ("container", "lorry")})
        offered = []

        def choose(sim):
            if sim.phase == "booking":
                offered.append(tuple(sim.actions))
                return 0 if 0 in sim.actions else 2 if 2 in sim.actions else 3
            return next(iter(sim.actions))

        result = play(env, "scripted", choose)
        return env, result, offered

    def test_above_default_bookings_require_approval_and_are_rechecked(self):
        for vehicle in ("container", "lorry"):
            with self.subTest(vehicle=vehicle):
                env, result, offered = self.run_review(vehicle, (1, 0, 0), extra=2)
                self.assertIn(2, {index for options in offered for index in options})
                self.assertEqual(result["approved_exceptions"], 1)
                self.assertEqual(result["received"], result["completed"] + result["missed"])
                self.assertEqual(len(env.exceptions), 1)

    def test_decline_and_timeout_leave_default_unchanged(self):
        for probabilities, event in (((0, 1, 0), "review_declined"), ((0, 0, 1), "review_timeout")):
            with self.subTest(event=event):
                env, result, _ = self.run_review("lorry", probabilities)
                self.assertEqual(result[event], 1)
                self.assertEqual(env.count_confirmed(MONDAY, "lorry"), 5)
                self.assertEqual(result.get("approved_exceptions", 0), 0)

    def test_waitlisted_future_request_is_reconsidered_at_target_open(self):
        scenario = [Day(MONDAY, 6, False, False, (request("future", day=NEXT),)),
                    Day(NEXT, 8, False, False, ())]
        env = BookingStudy(2, Config(years=1), scenario)
        env.seek()
        env.act(env.actions[3])
        env.seek()
        self.assertEqual(env.now, stamp(NEXT, 480))
        self.assertEqual(env.phase, "booking")
        self.assertEqual(env.metrics["waitlisted"], 1)

    def test_future_week_bookings_stay_draft_until_opening(self):
        scenario = [Day(MONDAY, 6, False, False, (request("future", day=NEXT),)),
                    Day(NEXT, 8, False, False, ())]
        env = BookingStudy(2, Config(years=1, eta_delay_rate=0), scenario, trace=True)
        env.seek()
        self.assertEqual(env.phase, "booking")
        env.act(env.actions[0])
        env.seek()
        rows = [row for row in env.ledger.log if row.day == NEXT]
        self.assertEqual(rows[0].target, "draft")
        self.assertEqual(rows[0].workers, 6)
        self.assertTrue(any(row.at == stamp(NEXT, 480) and row.target == "published" and row.workers == 8
                            for row in rows))
        self.assertTrue(any(row.reason == "revalidated" and row.workers == 8 for row in rows))
