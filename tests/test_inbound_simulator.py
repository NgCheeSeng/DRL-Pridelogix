import unittest
from dataclasses import replace
from datetime import date

from model.simulator import (CalendarLedger, Config, Request, day_stream, duration,
                             priority, shift, stamp)


MONDAY = date(2026, 1, 5)
SATURDAY = date(2026, 1, 10)
NEXT = date(2026, 1, 12)


def request(identifier="A", **changes):
    job = Request(identifier, stamp(MONDAY, 480), MONDAY, 540, "container", "40", "palletised")
    return replace(job, **changes)


class SimulatorTests(unittest.TestCase):
    def test_calendar_routes_current_week_and_publishes_future_on_monday(self):
        ledger = CalendarLedger()
        self.assertEqual(shift(MONDAY), (480, 1080))
        self.assertEqual(shift(SATURDAY), (480, 960))
        self.assertIsNone(shift(date(2026, 1, 11)))
        future = request("B", day=NEXT, urgent=True)
        ledger.apply(stamp(MONDAY, 480), [request(), future, future], workers=8)
        self.assertEqual(ledger.published[MONDAY], {"A"})
        self.assertEqual(ledger.drafts[NEXT], {"B"})
        self.assertNotIn(NEXT, ledger.published)
        self.assertEqual(sum(row.booking_id == "B" for row in ledger.log), 1)
        self.assertEqual(ledger.workers(NEXT), (6, False))
        ledger.apply(stamp(SATURDAY, 960), closing=True)
        self.assertNotIn(NEXT, ledger.published)
        ledger.apply(stamp(NEXT, 480), workers=10)
        self.assertEqual(ledger.published[NEXT], {"B"})
        self.assertEqual(ledger.workers(NEXT), (10, True))
        self.assertEqual(len({row.revision for row in ledger.log if row.day == NEXT and row.target == "published"}), 1)

    def test_duration_depends_on_vehicle_size_cargo_and_assigned_workers(self):
        standard = request()
        baseline = duration(standard, 4)
        self.assertLess(duration(standard, 6).p90, baseline.p90)
        self.assertGreater(duration(replace(standard, cargo="loose", size="high-cube"), 4).p90, baseline.p90)
        self.assertLess(duration(replace(standard, vehicle="lorry", size="medium"), 3).p90, baseline.p90)
        self.assertLessEqual(baseline.p10, baseline.p50)
        self.assertLessEqual(baseline.p50, baseline.p90)
        self.assertGreaterEqual(duration(replace(standard, size=None, cargo=None), 4).p90, baseline.p90)

    def test_priority_is_explainable_and_bounded(self):
        urgent = request(urgent=True, preference="morning")
        score = priority(urgent, stamp(MONDAY, 720), arrived=stamp(MONDAY, 480), carry=2)
        self.assertEqual((score.urgency, score.waiting, score.start_risk, score.carry, score.total), (40, 30, 20, 10, 100))

    def test_three_year_stream_is_repeatable_and_inbound_only(self):
        config = Config()
        first = list(day_stream(42, config))
        self.assertEqual(first, list(day_stream(42, config)))
        self.assertEqual({day.date.year for day in first}, {2026, 2027, 2028})
        self.assertEqual({day.date.weekday() for day in first}, set(range(6)))
        self.assertEqual({day.workers for day in first}, set(range(6, 11)))
        self.assertTrue(any(day.peak for day in first))
        self.assertTrue(any(job.urgent and job.released % 1440 not in config.waves for day in first for job in day.requests))
        self.assertTrue(any(job.day >= date.fromordinal(day.date.toordinal() + 7) for day in first for job in day.requests))
        self.assertTrue(all(job.vehicle in {"container", "lorry"} for day in first for job in day.requests))
