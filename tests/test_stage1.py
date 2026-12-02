import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from pridelogix.domain import Booking, Dock, Warehouse
from pridelogix.scheduler import plan_day
from pridelogix.web import create_app


DAY = date(2026, 11, 30)


def job(booking_id, **changes):
    data = dict(id=booking_id, day=DAY, direction="inbound", vehicle="container",
                eta="09:00", arrival_until="10:00", service_minutes=60)
    return Booking(**(data | changes))


class SchedulingTests(unittest.TestCase):
    def test_dock_and_crew_stay_reserved_during_buffer(self):
        site = Warehouse(docks=[Dock(id="D1")], crews=["C1"], buffer_minutes=30)
        result = plan_day([job("a"), job("b")], site)
        first, second = result.assignments
        self.assertEqual(first.start, 540)
        self.assertEqual(first.buffer_until, 630)
        self.assertGreaterEqual(second.start, first.buffer_until)

    def test_outbound_prepares_before_pickup_and_uses_latest_eta(self):
        site = Warehouse(arrivals={"pickup": "11:30"})
        result = plan_day([job("pickup", direction="outbound", vehicle="truck",
                               prep_minutes=30)], site)
        assignment = result.assignments[0]
        self.assertEqual(assignment.start, 690)
        self.assertEqual(assignment.crew_start, 660)
        self.assertTrue(assignment.late)

    def test_blocked_shift_defers_without_overbooking(self):
        site = Warehouse(shift_start="09:00", shift_end="10:00", buffer_minutes=30)
        result = plan_day([job("a")], site)
        self.assertEqual(result.assignments, [])
        self.assertEqual([row.booking_id for row in result.deferred], ["a"])

    def test_astar_selects_compatible_dock_without_blocking_second_job(self):
        site = Warehouse(docks=[Dock(id="A"), Dock(id="B", vehicles=["truck"])],
                         crews=["X", "Y"], shift_start="09:00", shift_end="10:30")
        result = plan_day([job("a-truck", vehicle="truck"), job("z-container")], site)
        self.assertEqual({row.booking_id: row.dock for row in result.assignments},
                         {"z-container": "A", "a-truck": "B"})
        self.assertTrue(result.search_complete)

    def test_scheduling_is_safe_when_a_policy_chooses_invalid_index(self):
        class BadPolicy:
            name = "invalid-test-policy"

            def choose(self, _observation):
                return 1.5

        result = plan_day([job("a")], Warehouse(), policy=BadPolicy())
        self.assertEqual(len(result.assignments), 1)
        self.assertEqual(result.fallbacks, 1)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.app = create_app(root / "test.db", root / "models", daily_refresh=False)
        self.client = self.enterContext(TestClient(self.app))

    def test_json_ingest_is_idempotent_and_calendar_persists_schedule(self):
        payload = job("a").model_dump(mode="json")
        self.assertEqual(self.client.post("/api/bookings", json=payload).status_code, 201)
        self.assertEqual(self.client.post("/api/bookings", json=payload).status_code, 200)
        day = self.client.get(f"/api/calendar?date={DAY}&view=daily").json()
        week = self.client.get(f"/api/calendar?date={DAY}&view=weekly").json()
        self.assertEqual(len(day["days"][0]["assignments"]), 1)
        self.assertEqual(len(week["days"]), 7)
        self.assertEqual(day["days"][0], week["days"][0])
        self.assertIn("Warehouse schedule", self.client.get("/").text)

    def test_training_metadata_is_served_from_the_calendar_app(self):
        dashboard = self.client.get("/").text
        self.assertIn('id="training-view"', dashboard)
        description = self.client.get("/api/training").json()
        self.assertEqual(description["profile"]["years"], 3)
        self.assertEqual(description["observations"]["size"], 135)
        self.assertEqual(description["actions"]["size"], 9)

    def test_conditions_trigger_replanning_and_policy_failure_preserves_schedule(self):
        self.client.post("/api/bookings", json=job("a").model_dump(mode="json"))
        response = self.client.put(f"/api/warehouse/{DAY}", json={"arrivals": {"a": "12:00"}})
        self.assertEqual(response.status_code, 200)
        before = self.client.get(f"/api/calendar?date={DAY}&view=daily").json()
        self.assertEqual(before["days"][0]["assignments"][0]["start"], 720)
        self.assertEqual(self.client.post("/api/policy", json={"name": "missing"}).status_code, 422)
        self.assertEqual(self.client.get(f"/api/calendar?date={DAY}&view=daily").json(), before)

    def test_fourth_container_reports_pool_full(self):
        for index in range(4):
            response = self.client.post("/api/bookings", json=job(str(index)).model_dump(mode="json"))
            self.assertEqual(response.status_code, 201 if index < 3 else 409)

    def test_last_container_place_is_consumed_once(self):
        for identifier in ("a", "b"):
            self.client.post("/api/bookings", json=job(identifier).model_dump(mode="json"))

        def send(identifier):
            return self.client.post("/api/bookings", json=job(identifier).model_dump(mode="json")).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(send, ("c", "d"))), [201, 409])

    def test_locked_assignment_stays_put_when_warehouse_replans(self):
        for identifier in ("a", "b"):
            self.client.post("/api/bookings", json=job(identifier).model_dump(mode="json"))
        payload = {"docks": [{"id": "D1"}], "crews": ["C1"],
                   "locked": [{"booking_id": "b", "dock": "D1", "crew": "C1",
                               "start": "09:20", "end": "10:20"}]}
        result = self.client.put(f"/api/warehouse/{DAY}", json=payload)
        self.assertEqual(result.status_code, 200)
        locked, remaining = result.json()["assignments"]
        self.assertEqual((locked["booking_id"], locked["start"], locked["locked"]), ("b", 560, True))
        self.assertGreaterEqual(remaining["start"], locked["buffer_until"])

    def test_shift_snapshot_rejects_buffer_spilling_into_tomorrow(self):
        self.client.post("/api/bookings", json=job("a").model_dump(mode="json"))
        payload = {"locked": [{"booking_id": "a", "dock": "D1", "crew": "C1",
                               "start": "22:30", "end": "23:50"}]}
        result = self.client.put(f"/api/warehouse/{DAY}", json=payload)
        self.assertEqual(result.status_code, 422)
