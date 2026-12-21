import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from pridelogix.pilot import due_at, lorry_outcome, weighted_hours
from website_deployment.simulation_rules import SimulationRules
from website_deployment.web import create_app

DAY = "2026-01-05"
STAFF = f"/warehouses/{DAY}/staffing-decisions"
ROSTER = f"/warehouses/{DAY}/roster"


class PilotManager(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, PRIDELOGIX_ADVICE=str(self.root)))
        self.clock("2026-01-03T16:00")
        self.client = self.enterContext(TestClient(create_app(
            self.root / "manager.db", daily_refresh=False, clock=lambda: self.now)))
        self.serial = 0

    def clock(self, when):
        self.now = datetime.fromisoformat(when + "+08:00")

    def get(self, path):
        response = self.client.get("/api/v1" + path)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def day(self):
        return self.get("/days/" + DAY)

    def write(self, path, fields, status=200, key=None):
        self.serial += 1
        result = self.client.request("PUT" if path == ROSTER else "POST", "/api/v1" + path,
                                     headers={"Idempotency-Key": key or f"pilot-{self.serial}"},
                                     json={"expected_revision": self.day()["revision"], **fields})
        self.assertEqual(result.status_code, status, result.text)
        return result.json()

    def roster(self):
        self.write(ROSTER, {"headcount": 8, "generate_worker_ids": True})

    def book(self, ref, vehicle="lorry", direction="inbound"):
        result = self.write("/requests", dict(requested_day=DAY, vehicle_type=vehicle,
                            reference=ref, eta="09:00", direction=direction), 201)
        job = result["request_id"]
        self.write(f"/requests/{job}/decisions", {"action": "confirm", "reason": "agreed"})
        return job

    def test_gate_is_idempotent_uses_site_clock_and_never_assigns(self):
        self.roster()
        first = self.book("ABC")
        second = self.book("DEF", "container")
        path = f"/bookings/{first}/arrival-now"
        self.write(path, {}, 422)
        self.clock(DAY + "T09:07:21")
        fields = {"expected_revision": self.day()["revision"]}
        saved = self.write(path, fields, key="gate")
        self.assertEqual(saved["event"]["occurred_at"], self.now.isoformat())
        self.clock(DAY + "T09:08:00")
        self.assertEqual(saved, self.write(path, fields, key="gate"))
        self.write(path, {}, 409)
        self.write(f"/bookings/{second}/arrival-now", fields, 409)
        self.write(f"/bookings/{second}/arrival-now", {})
        state = self.day()
        self.assertEqual(state["dispatch_queue"], [first, second])
        self.assertFalse(state["operational_assignments"])
        rows = {b["booking_id"]: b for b in state["bookings"]}
        self.assertEqual(rows[first]["service_due_at"], DAY + "T18:00:00+08:00")
        self.assertEqual(rows[second]["service_due_at"], "2026-01-07T18:00:00+08:00")

    def test_gate_rejects_outbound_cancelled_and_read_only(self):
        self.roster()
        outbound = self.book("OUT", direction="outbound")
        cancelled = self.book("CANCEL")
        self.write(f"/requests/{cancelled}/cancel", {"reason": "cancelled by client"})
        self.clock(DAY + "T10:02")
        self.write(f"/bookings/{outbound}/arrival-now", {}, 422)
        self.write(f"/bookings/{cancelled}/arrival-now", {}, 409)
        with patch.dict(os.environ, PRIDELOGIX_SIMULATION_READ_ONLY="1"):
            with TestClient(create_app(self.root / "manager.db", daily_refresh=False, clock=lambda: self.now)) as viewer:
                response = viewer.post(f"/api/v1/bookings/{outbound}/arrival-now",
                                       headers={"Idempotency-Key": "viewer"},
                                       json={"expected_revision": self.day()["revision"]})
                self.assertEqual(response.status_code, 403)

    def test_late_lorry_scored_once_without_fabricated_departure(self):
        self.roster()
        job = self.book("LATE")
        self.clock(DAY + "T17:55")
        self.write(f"/bookings/{job}/arrival-now", {})
        self.assertEqual(self.day()["dispatch_queue"], [job])
        self.clock("2026-01-06T08:00")
        state = self.day()
        self.assertFalse(state["dispatch_queue"])
        entry = state["bookings"][0]
        self.assertTrue(entry["lorry_score"]["assumed"])
        self.assertEqual(entry["lorry_score"]["driver_minutes"], 5)
        self.assertEqual(list(entry["events"]), ["arrival"])
        self.assertFalse(self.get(STAFF)["inputs"]["known"])

    def test_weekly_pool_fixed_and_daily_capacity_limits(self):
        self.roster()
        self.write("/warehouses/2026-01-12/reserve-pool", dict(workers=4), 409)
        self.write(f"/warehouses/{DAY}/reserve-pool", dict(workers=4))
        self.assertEqual(self.get("/warehouses/2026-01-10/staffing-decisions")["reserve_pool"], 4)
        self.assertIsNone(self.get("/warehouses/2026-01-12/staffing-decisions")["reserve_pool"])
        self.write(STAFF, dict(phase="COMMIT", approved=7, reason="site plan",
                               input_digest=self.get(STAFF)["input_digest"]))
        self.clock(DAY + "T08:00")
        state = self.get(STAFF + "?phase=REVISE&absent=0&offered=4")
        self.assertEqual((state["minimum"], state["limit"]), (0, 1))

    def test_single_inbound_assignment_respects_attendance(self):
        self.roster()
        first, second = self.book("ABC"), self.book("DEF")
        self.write(STAFF, dict(phase="COMMIT", approved=4, reason="site plan",
                               input_digest=self.get(STAFF)["input_digest"]))
        self.clock(DAY + "T08:00")
        state = self.get(STAFF + "?phase=REVISE")
        self.write(STAFF, dict(phase="REVISE", approved=0, absent=0, offered=0, input_digest=state["input_digest"]))
        for key in (first, second):
            self.write(f"/bookings/{key}/arrival-now", {})
        self.clock(DAY + "T08:05")
        def assign(key, crew, dock, status):
            self.write(f"/bookings/{key}/events", dict(event="assign", occurred_at=self.now.isoformat(),
                       crew_size=crew, dock_id=dock), status)
        assign(first, 5, "D1", 409)
        assign(first, 2, "D1", 200)
        assign(second, 2, "D2", 409)
        self.assertEqual(self.get("/dispatch/recommendation?date=" + DAY)["reason_code"], "bay_busy")

    def test_minimum_applies_to_regular_and_opening_total(self):
        self.write(ROSTER, {"headcount": 1, "generate_worker_ids": True}, 409)
        self.roster()
        self.write(f"/warehouses/{DAY}/reserve-pool", {"workers": 2})
        self.write(f"/warehouses/{DAY}/reserve-pool", {"workers": 4}, 409)
        review = self.get(STAFF)
        self.assertEqual((review["minimum"], review["recommendation"]), (2, 2))
        fields = dict(phase="COMMIT", input_digest=review["input_digest"], reason="override")
        self.write(STAFF, dict(fields, approved=1), 409)
        self.write(STAFF, dict(fields, approved=3))
        self.clock(DAY + "T08:00")
        opening = self.get(STAFF + "?phase=REVISE&absent=2&offered=3")
        self.assertEqual((opening["minimum"], opening["limit"]), (1, 2))
        fields = dict(phase="REVISE", absent=2, offered=3, reason="override",
                      input_digest=opening["input_digest"])
        self.write(STAFF, dict(fields, approved=0), 409)
        result = self.write(STAFF, dict(fields, approved=2))
        self.assertEqual(result["final"], 3)
        self.assertEqual(result["weighted_hours"], 35)
        self.assertEqual(self.day()["roster"]["headcount"], 8)

    def test_attendance_correction_cannot_exceed_daily_reserve_supply(self):
        self.roster()
        self.write(f"/warehouses/{DAY}/reserve-pool", {"workers": 4})
        self.write(STAFF, dict(phase="COMMIT", approved=2, input_digest=self.get(STAFF)["input_digest"]))
        self.clock(DAY + "T08:00")
        view = self.get(STAFF + "?phase=REVISE&absent=0&offered=1")
        self.write(STAFF, dict(phase="REVISE", approved=0, absent=0, offered=1,
                               input_digest=view["input_digest"], reason="Expected quiet morning"))
        endpoint = f"/warehouses/{DAY}/actuals"
        self.write(endpoint, dict(regular_present=2, reserves_present=2, reason="Over supply"), 409)
        self.assertFalse(self.get(STAFF)["corrections"])
        self.write(endpoint, dict(regular_present=2, reserves_present=1, reason="Reserve arrived"))
        self.assertEqual(self.day()["actual_workers"], 3)

    def test_shortage_requires_manager_exception(self):
        self.roster()
        self.write(STAFF, dict(phase="COMMIT", approved=2, input_digest=self.get(STAFF)["input_digest"]))
        self.clock(DAY + "T08:00")
        view = self.get(STAFF + "?phase=REVISE&absent=1&offered=2")
        self.assertEqual((view["shortage"], view["limit"]), (True, 0))
        fields = dict(phase="REVISE", approved=0, absent=1, offered=2, input_digest=view["input_digest"])
        self.write(STAFF, fields, 422)
        saved = self.write(STAFF, dict(fields, reason="Supervisor monitoring until relief arrives"))
        self.assertEqual((saved["shortage"], saved["final"]), (True, 1))
        actuals = f"/warehouses/{DAY}/actuals"
        self.write(actuals, dict(regular_present=2, reserves_present=1, reason="over pool"), 409)
        self.write(actuals, dict(regular_present=2, reserves_present=0, reason="return from delay"))
        state = self.get(STAFF)
        self.assertEqual(state["history"][-1]["final"], 1)
        self.assertEqual(state["corrections"][-1]["result"]["final"], 2)

    def test_open_days_tiers_and_no_overnight_lorry_charge(self):
        rules = SimulationRules(closed_dates={"2026-01-12"})
        gate = datetime.fromisoformat("2026-01-09T17:51:00+08:00")
        self.assertEqual(due_at(gate, "container", rules).isoformat(), "2026-01-13T18:00:00+08:00")
        thu = gate.replace(day=8)
        self.assertEqual(due_at(thu, "container", rules).isoformat(), "2026-01-10T16:00:00+08:00")
        for finish in (None, gate.replace(hour=18, minute=40)):
            outcome = lorry_outcome(gate, finish, gate.replace(day=13))
            self.assertEqual(outcome["driver_minutes"], 9)
            self.assertTrue(outcome["assumed"])
        self.assertEqual([weighted_hours(10, 4, n) for n in range(5)], [40, 52.5, 65, 100, 120])

    def test_parallel_checking_respects_attendance_and_one_unloading_bay(self):
        self.roster()
        first, second = self.book("ABC"), self.book("DEF")
        self.clock(DAY + "T12:00")
        def segment(ref, stage, n, status):
            self.write(f"/bookings/{ref}/yard-events", dict(event="segment", stage=stage, workers=n,
                started_at=DAY+"T09:00:00+08:00", occurred_at=DAY+"T10:00:00+08:00"), status)
        segment(first, "unloading", 4, 200)
        segment(second, "unloading", 2, 409)
        segment(second, "checking", 5, 409)
        segment(second, "putaway", 2, 200)

    def test_ppo_plus_is_primary_with_monthly_issue(self):
        run = Path(__file__).resolve().parents[2] / "results/inbound-staffing-v4/full-a"
        if not (run / "checkpoints/ppo-on-13.zip").is_file():
            self.skipTest("Frozen local checkpoint unavailable")
        self.roster()
        self.book("C1", "container")
        self.assertEqual(self.get(STAFF)["policy"], "booking-only")
        path = "/forecasts/2026-01"
        source = self.get(path)["source"]
        data = dict(source, contract="v4.monthly.1", model="test", values=[
            dict(scope="warehouse", target=target, entity_key="ALL", probability=.9, containers=16,
                 lorries=6, cartons=4200, pallets=76, hours=90, p10=60, p50=90, p90=140, regime="normal")
            for target in ("request", "arrival")])
        (self.root / "2026-01.forecast.json").write_text(json.dumps(data), encoding="utf-8")
        self.write(path, {"source_digest": source["source_digest"], "service_day": DAY})
        view = self.get(STAFF)
        self.assertEqual(view["policy"], "PPO+", view["detail"])
        self.assertTrue(2 <= view["recommendation"] <= 8)
        self.assertEqual(view["inputs"]["observation"]["today_containers"], 1)
        self.assertEqual(view["inputs"]["observation"]["monthly_p50"], 90)
        self.assertEqual(view["recommendation"], self.get(STAFF)["recommendation"])
        self.write(STAFF, dict(phase="COMMIT", input_digest=view["input_digest"], approved=5, reason="manual"))
        self.clock(DAY + "T08:00")
        morning = self.get(STAFF + "?phase=REVISE&absent=1&offered=4")
        self.assertEqual((morning["policy"], morning["limit"], morning["recommendation"]), ("PPO+", 0, 0))
