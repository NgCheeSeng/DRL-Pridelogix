import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from website_deployment.demo import seed_bay_demo
from website_deployment.web import create_app


DAY = "2026-12-14"


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.db = Path(self.enterContext(tempfile.TemporaryDirectory())) / "console.sqlite"
        self.now = datetime.fromisoformat(DAY + "T07:00:00+08:00")
        self.client = TestClient(create_app(self.db, daily_refresh=False, clock=lambda: self.now))
        self.serial = 0

    def day(self, day=DAY):
        return self.client.get(f"/api/v1/days/{day}").json()

    def mutation(self, method, path, body, *, day=DAY, key=None, expected=None, status=200):
        self.serial += 1
        response = self.client.request(
            method, f"/api/v1/{path}",
            headers={"Idempotency-Key": key or f"console-{self.serial}"},
            json={**body, "expected_revision": self.day(day)["revision"] if expected is None else expected},
        )
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def roster(self, day=DAY, **options):
        return self.mutation("PUT", f"warehouses/{day}/roster",
                             {"headcount": 6, "generate_worker_ids": True} | options, day=day)

    def intake(self, day=DAY, **options):
        return self.mutation("POST", "requests", {"requested_day": day, "direction": "inbound",
                             "vehicle_type": "lorry", "arrival_preference": "morning",
                             "reference": "Simulation order", "load": {"pallets": 1}} | options, status=201, day=day)

    def confirm(self, request, status=200):
        return self.mutation("POST", f"requests/{request['request_id']}/decisions",
                             {"action": "confirm", "reason": "Reviewed"}, day=request["requested_day"], status=status)

    def send_demo_request(self, method, path, body=None, key=None):
        response = self.client.request(method, path, json=body, headers={"Idempotency-Key": key} if key else {})
        self.assertTrue(response.is_success, response.text)
        return response.json()

    def test_quiet_demo_fits_one_bay_and_reseeds_without_duplicates(self):
        start = date(2026, 12, 16)
        self.assertEqual(seed_bay_demo(self.send_demo_request, start), 10)
        self.assertEqual(seed_bay_demo(self.send_demo_request, start), 0)

        for day, containers, lorries in ((16, 2, 0), (17, 2, 1), (18, 2, 0), (19, 3, 0)):
            with self.subTest(day=day):
                state = self.day(f"2026-12-{day}")
                self.assertCountEqual([request["vehicle_type"] for request in state["requests"]],
                                      ["container"] * containers + ["lorry"] * lorries)
                confirmed = 1 + lorries
                self.assertEqual(len(state["bookings"]), confirmed)
                self.assertEqual(len(state["waitlist"]), containers - 1)
                self.assertTrue(all(request["vehicle_type"] == "container" for request in state["waitlist"]))
                self.assertEqual(state["roster"]["docks"], [{"id": "D1", "vehicle_types": ["container", "lorry"]}])
                self.assertEqual(state["roster"]["shift"], {"start": "10:00", "end": "18:00"})
                self.assertEqual(state["dispatch_queue"], [])
                plans = sorted((row["placement"] for row in state["crew_plan_preview"]["latest"]["rows"]),
                               key=lambda placement: placement["starts_at"])
                self.assertEqual(len(plans), confirmed)
                self.assertTrue(all(left["releases_at"] <= right["starts_at"] for left, right in zip(plans, plans[1:])))
                for plan in plans:
                    self.assertTrue(plan["releases_at"][11:16] <= "12:00" or plan["starts_at"][11:16] >= "13:00")
                self.assertEqual(plans[-1]["estimated_duration"]["unloading_minutes"], 231)

    def test_quiet_demo_preserves_an_existing_busier_fixture(self):
        start = date(2026, 12, 16)
        self.intake(day=start.isoformat(), reference="BAY-DEMO-1216-01 Lorry")
        before = self.day(start.isoformat())
        with self.assertRaisesRegex(ValueError, "earlier bay demo"):
            seed_bay_demo(self.send_demo_request, start)
        self.assertEqual(self.day(start.isoformat()), before)
        self.assertEqual(self.day("2026-12-17")["roster"]["status"], "manager_input_required")

    def test_arrival_preference_eta_retry_and_preview_preserve_booking(self):
        self.roster()
        submitted = self.intake(vehicle_format="truck_lorry")
        self.assertIsNone(submitted["eta"])
        record = self.confirm(submitted)
        self.assertEqual(record["notice_preview"]["status"], "simulated")
        self.assertEqual(record["notice_preview"]["summary"], "Booking confirmed")
        identifier = record["booking_id"]
        self.now = datetime.fromisoformat(DAY + "T08:15:00+08:00")
        revision = self.day()["revision"]
        fields = {"eta": "10:15", "reason": "Reported by receiving"}
        result = self.mutation("PUT", f"bookings/{identifier}/eta", fields, expected=revision, key="eta")
        self.assertEqual(result, self.mutation("PUT", f"bookings/{identifier}/eta", fields, expected=revision, key="eta"))
        data = self.day()
        appointment = data["bookings"][0]
        self.assertEqual(appointment["arrival_preference"], "morning")
        self.assertIsNone(appointment["exact_eta"])
        self.assertEqual(appointment["reported_eta"], "10:15")
        self.assertEqual(appointment["appointment"], record["appointment"])
        self.assertEqual(data["crew_plan"]["latest"]["trigger"]["code"], "reported_eta_change")
        self.assertNotEqual(data["crew_plan"]["opening"]["rows"], data["crew_plan"]["latest"]["rows"])
        preview = self.client.get(f"/api/v1/bookings/{identifier}/reschedule").json()
        self.assertGreater(len(preview["options"]), 0)
        self.assertLessEqual(len(preview["options"]), 3)
        self.assertFalse(preview["commit_supported"])
        self.assertTrue(all(option["affected_booking_ids"] == [] for option in preview["options"]))
        self.assertEqual(self.day(), data)

    def test_closures_count_and_qualifications_are_independent(self):
        closed = "2026-12-25"
        self.roster(closed)
        self.assertTrue(self.day(closed)["admission"]["closed"])
        rejection = self.confirm(self.intake(closed), status=409)
        self.assertEqual(rejection["detail"]["reason_code"], "closed_day")
        self.roster(qualifications={f"W0{i}": ["lorry"] for i in range(3, 7)})
        request = self.intake(vehicle_type="container", vehicle_format="40ft_high_cube")
        blocked = self.confirm(request, status=409)
        self.assertIn("qualified", blocked["detail"]["message"])
        self.assertEqual(self.day()["admission"]["containers_booked"], 0)
        self.assertEqual(self.day()["admission"]["container_cap"], 3)

    def test_pre_shift_optimizer_runs_two_lorries_in_parallel_and_saves_at_opening(self):
        self.roster(headcount=10, shift={"start": "10:00", "end": "18:00"},
                    unavailable={f"W{number:02d}": [{"start": "12:00", "end": "13:00"}]
                                 for number in range(1, 11)})
        for name in ("Synthetic A", "Synthetic B"):
            job = self.intake(reference=name, eta="10:00", arrival_until="11:45",
                              load={"pallets": 1, "size": "small"})
            accepted = self.confirm(job)
            self.assertTrue(accepted["appointment"]["ends_at"].endswith("T11:15:00+08:00"))

        pre_shift = self.day()
        self.assertIsNone(pre_shift["crew_plan"])
        preview = pre_shift["crew_plan_preview"]
        self.assertTrue(preview["preview"])
        suggested = [row["placement"] for row in preview["latest"]["rows"]]
        self.assertEqual({row["dock_id"] for row in suggested}, {"D1", "D2"})
        self.assertTrue(all(row["starts_at"].endswith("T10:00:00+08:00") for row in suggested))
        self.assertTrue(all(row["ends_at"].endswith("T11:00:00+08:00") for row in suggested))
        self.assertTrue(set(suggested[0]["worker_ids"]).isdisjoint(suggested[1]["worker_ids"]))

        self.now = datetime.fromisoformat(DAY + "T10:00:00+08:00")
        self.client.app.state.store.capture_openings()
        opened = self.day()
        self.assertIsNone(opened["crew_plan_preview"])
        self.assertEqual(opened["crew_plan"]["opening"]["rows"], preview["latest"]["rows"])

    def test_lone_late_lorry_recommends_all_ten_and_assigns_by_count(self):
        self.roster(headcount=10, shift={"start": "08:00", "end": "23:59"})
        request = self.intake(reference="Test03", eta="20:00", arrival_until="23:59",
                              load={"cargo": "loose", "special_handling": True})
        identifier = self.confirm(request)["booking_id"]
        self.now = datetime.fromisoformat(DAY + "T20:33:02+08:00")
        self.mutation("POST", f"bookings/{identifier}/events", {"event": "arrival",
                                                             "occurred_at": self.now.isoformat()})
        self.now = datetime.fromisoformat(DAY + "T20:34:34+08:00")
        advice = self.client.get("/api/v1/dispatch/recommendation", params={"date": DAY}).json()
        self.assertEqual(advice["crew_size"], 10)
        self.assertEqual(advice["reason_code"], "fastest_single_booking")
        self.assertEqual(self.day()["crew_plan"]["latest"]["rows"][0]["placement"]["crew_size"], 10)
        body = {"event": "assign", "occurred_at": self.now.isoformat(), "dock_id": advice["dock_id"],
                "crew_size": 10, "recommendation_id": advice["recommendation_id"]}
        revision = self.day()["revision"]
        assigned = self.mutation("POST", f"bookings/{identifier}/events", body, key="ten", expected=revision)
        self.assertEqual(assigned, self.mutation("POST", f"bookings/{identifier}/events", body, key="ten", expected=revision))
        self.assertEqual(assigned["event"]["assignment"]["crew_size"], 10)
        self.assertEqual(len(set(assigned["event"]["assignment"]["worker_ids"])), 10)
        self.assertEqual(assigned["status"], "preparing")
        self.assertNotIn("start", self.day()["bookings"][0]["events"])

    def test_lone_job_respects_a_break_during_the_full_occupancy(self):
        self.roster(headcount=10, shift={"start": "08:00", "end": "23:59"},
                    unavailable={"W10": [{"start": "21:30", "end": "22:00"}]})
        request = self.intake(eta="20:00", arrival_until="23:59", load={"cargo": "loose", "special_handling": True})
        identifier = self.confirm(request)["booking_id"]
        self.now = datetime.fromisoformat(DAY + "T20:33:02+08:00")
        self.mutation("POST", f"bookings/{identifier}/events", {"event": "arrival",
                                                             "occurred_at": self.now.isoformat()})
        self.now = datetime.fromisoformat(DAY + "T20:34:34+08:00")
        advice = self.client.get("/api/v1/dispatch/recommendation", params={"date": DAY}).json()
        self.assertEqual(advice["crew_size"], 9)
        rejected = self.mutation("POST", f"bookings/{identifier}/events",
                                 {"event": "assign", "occurred_at": self.now.isoformat(),
                                  "dock_id": advice["dock_id"], "crew_size": 10}, status=409)
        self.assertEqual(rejected["detail"]["reason_code"], "resource_unavailable")

    def test_late_protection_stays_until_manager_release_and_permission(self):
        self.roster()
        identifier = self.confirm(self.intake())["booking_id"]
        self.mutation("POST", f"bookings/{identifier}/reservation", {"action": "protect", "reason": "Keep appointment"})
        self.now = datetime.fromisoformat(DAY + "T09:15:00+08:00")
        self.assertEqual(self.day()["bookings"][0]["protection_status"], "protected")
        blocked = self.client.get(f"/api/v1/bookings/{identifier}/reschedule").json()
        self.assertEqual(blocked["options"], [])
        self.mutation("POST", f"bookings/{identifier}/reservation", {"action": "release", "reason": "Reviewed release"})
        self.assertIsNone(self.day()["bookings"][0]["reservation"])

        with patch.dict("os.environ", {"PRIDELOGIX_SIMULATION_READ_ONLY": "1"}):
            viewer = TestClient(create_app(self.db, daily_refresh=False, clock=lambda: self.now))
        response = viewer.put(f"/api/v1/warehouses/{DAY}/roster", headers={"Idempotency-Key": "viewer"},
                              json={"headcount": 4, "generate_worker_ids": True, "expected_revision": self.day()["revision"]})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(viewer.get(f"/api/v1/days/{DAY}").json(), self.day())
