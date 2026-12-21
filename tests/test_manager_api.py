import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from fastapi.testclient import TestClient

from website_deployment.simulation_rules import SimulationRules
from website_deployment.web import create_app


DAY = "2026-12-14"
NEXT_DAY = "2026-12-15"
API = "/api/v1"


class ManagerApiTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.db = Path(directory) / "schedule.sqlite"
        self.set_clock("07:30")
        self.client = self.new_client()
        self.keys = iter(range(100))

    def set_clock(self, time, day=DAY):
        self.clock = datetime.fromisoformat(f"{day}T{time}:00+08:00")

    def new_client(self):
        return self.enterContext(TestClient(create_app(self.db, daily_refresh=False, clock=lambda: self.clock)))

    def day(self, day=DAY, client=None):
        return (client or self.client).get(f"{API}/days/{day}").json()

    def revision(self, day=DAY):
        return self.day(day)["revision"]

    def send(self, method, path, payload, *, day=DAY, key=None, expected=None, status=200, client=None):
        body = dict(payload, expected_revision=self.revision(day) if expected is None else expected)
        response = (client or self.client).request(method, API + path, json=body,
                                                   headers={"Idempotency-Key": key or f"key-{next(self.keys)}"})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def roster(self, day=DAY, **options):
        return self.send("PUT", f"/warehouses/{day}/roster",
                         {"headcount": 6, "generate_worker_ids": True} | options, day=day)

    def intake(self, reference, **options):
        return self.send("POST", "/requests", {"requested_day": DAY, "direction": "inbound", "vehicle_type": "lorry",
                                              "reference": reference, "eta": "08:00", "arrival_until": "09:30",
                                              "load": {"pallets": 1}} | options, status=201)["request_id"]

    def decide(self, identifier, action="confirm", **options):
        return self.send("POST", f"/requests/{identifier}/decisions",
                         {"action": action, "reason": "Manager review"} | options)

    def event(self, booking, event, **fields):
        options = {key: fields.pop(key) for key in ("expected", "status", "key") if key in fields}
        body = {"event": event, "occurred_at": self.clock.isoformat()} | fields
        return self.send("POST", f"/bookings/{booking}/events", body, **options)

    def reason(self, response, code):
        self.assertEqual(response["detail"]["reason_code"], code)

    def count(self, table):
        with closing(sqlite3.connect(self.db)) as connection:
            return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def advice(self):
        return self.client.get(f"{API}/dispatch/recommendation", params={"date": DAY}).json()

    def test_lifecycle_preserves_opening_and_measures_physical_wait(self):
        self.assertEqual(self.revision(), 0)
        self.assertEqual(self.day()["roster"]["status"], "manager_input_required")
        self.assertEqual(self.advice()["reason_code"], "roster_required")
        self.roster()
        job = self.intake("FIRST")
        confirmed = self.decide(job)
        appointment = confirmed["appointment"]
        self.send("POST", f"/bookings/{job}/reservation", {"action": "protect", "reason": "Agreed"})
        self.set_clock("08:00")
        self.event(job, "arrival")
        opening = self.day()["opening_plan"]
        self.assertEqual(opening["status"], "complete")
        self.assertEqual(opening["rows"][0]["kind"], "protection")
        self.assertEqual(opening["cutoff_at"], self.clock.isoformat())
        self.set_clock("08:05")
        recommendation = self.advice()
        self.assertEqual(recommendation["policy"], "deterministic-v1")
        self.assertEqual(recommendation["booking_id"], job)
        self.assertEqual(recommendation["worker_ids"], appointment["worker_ids"])
        self.event(job, "assign", worker_ids=recommendation["worker_ids"], dock_id=recommendation["dock_id"],
                   recommendation_id=recommendation["recommendation_id"])
        preparing = self.day()["bookings"][0]
        self.assertEqual(preparing["status"], "preparing")
        self.assertNotIn("start", preparing["events"])
        self.assertEqual(self.day()["resources"]["assigned_worker_ids"], recommendation["worker_ids"])
        self.set_clock("08:15")
        started = self.event(job, "start")
        self.assertEqual(started["event"]["wait_minutes"], 15)
        self.set_clock("09:20")
        revision = self.revision()
        result = self.event(job, "complete", expected=revision, key="complete")
        self.assertEqual(result["event"]["assignment"]["releases_at"], f"{DAY}T09:50:00+08:00")
        self.assertEqual(self.day()["resources"]["assigned_worker_ids"], recommendation["worker_ids"])
        self.assertIn(recommendation["dock_id"], self.day()["resources"]["occupied_dock_ids"])
        self.set_clock("09:50")
        self.assertEqual(self.day()["resources"]["assigned_worker_ids"], [])
        self.assertEqual(self.day()["resources"]["occupied_dock_ids"], [])
        self.assertEqual(self.day()["opening_plan"], opening)
        day = self.client.get("/api/calendar", params={"date": DAY}).json()["days"][0]
        week = self.client.get("/api/calendar", params={"date": DAY, "view": "weekly"}).json()["days"]
        self.assertEqual(week[0], day)
        self.assertEqual(day["assignments"][0]["operational_status"], "completed")
        self.assertEqual(day["assignments"][0]["start"], 8 * 60 + 15)
        restarted = self.new_client()
        self.assertEqual(self.day(client=restarted), self.day())
        after = self.count("manager_audit")
        replay = self.send("POST", f"/bookings/{job}/events",
                           {"event": "complete", "occurred_at": f"{DAY}T01:20:00Z"},
                           expected=revision, key="complete", client=restarted)
        self.assertEqual(replay, result)
        self.assertEqual(self.count("manager_events"), 4)
        self.assertEqual(self.count("manager_audit"), after)

    def test_late_actual_closeout_keeps_resources_held_after_shift(self):
        self.roster(shift={"start": "08:00", "end": "10:00"})
        job = self.intake("Overrun")
        self.decide(job)
        self.set_clock("08:00")
        self.event(job, "arrival")
        self.set_clock("08:01")
        self.event(job, "assign", worker_ids=["W01", "W02", "W03"], dock_id="D2")
        self.set_clock("08:11")
        self.event(job, "start")
        self.set_clock("10:05")
        self.assertEqual(self.day()["resources"]["occupied_dock_ids"], ["D2"])
        finished = self.event(job, "complete")
        self.assertTrue(finished["event"]["after_shift"])
        self.assertEqual(finished["event"]["assignment"]["releases_at"], f"{DAY}T10:35:00+08:00")
        self.set_clock("10:34")
        self.assertEqual(self.day()["resources"]["assigned_worker_ids"], ["W01", "W02", "W03"])
        self.set_clock("10:35")
        self.assertEqual(self.day()["resources"]["assigned_worker_ids"], [])

    def test_waitlist_review_alternate_confirmation_and_retry(self):
        self.roster()
        self.roster(NEXT_DAY)
        job = self.intake("ALT")
        self.decide(job, "waitlist", reason_code="dock_full")
        reviewed = self.decide(job, "waitlist", reason_code="next_shift")
        self.assertEqual(reviewed["request_id"], job)
        self.assertEqual(self.day()["waitlist"][0]["decision"]["reason_code"], "next_shift")
        source_revision = self.revision()
        target_revision = self.revision(NEXT_DAY)
        payload = {"action": "confirm", "reason": "Slot available", "target_day": NEXT_DAY,
                   "expected_target_revision": target_revision}
        path = f"/requests/{job}/decisions"
        response = self.send("POST", path, payload, key="alternate", expected=source_revision)
        self.assertEqual(response["affected_revisions"], {DAY: source_revision + 1, NEXT_DAY: target_revision + 1})
        other = self.intake("Decline")
        self.decide(other, "decline")
        after = self.count("manager_audit")
        self.assertEqual(response, self.send("POST", path, payload, key="alternate", expected=source_revision))
        self.reason(self.send("POST", path, payload | {"reason": "changed"}, key="alternate",
                              expected=source_revision, status=409), "idempotency_key_reused")
        self.reason(self.send("POST", path, {"action": "waitlist", "reason": "Review"}, status=409), "invalid_transition")
        self.assertEqual(self.count("manager_audit"), after)
        self.assertEqual(self.count("bookings"), 1)
        self.assertEqual(self.day(NEXT_DAY)["bookings"][0]["booking_id"], job)
        self.assertEqual(self.day()["waitlist"], [])
        self.assertEqual(self.count("manager_decisions"), 4)

    def test_stale_target_and_missing_resources_roll_back(self):
        self.roster()
        r = self.roster(NEXT_DAY)["revision"]
        identifier = self.intake("R")
        self.roster(NEXT_DAY, headcount=7)
        before = self.revision()
        response = self.send("POST", f"/requests/{identifier}/decisions",
                             {"action": "confirm", "reason": "Alternate", "target_day": NEXT_DAY,
                              "expected_target_revision": r}, key="target-stale", status=409)
        self.reason(response, "stale_revision")
        self.assertEqual(response["detail"]["day"], NEXT_DAY)
        self.assertEqual(self.revision(), before)
        self.assertEqual(self.count("bookings"), 0)
        with closing(sqlite3.connect(self.db)) as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM manager_retries WHERE key='target-stale'").fetchone())

    def test_protect_amend_release_and_roster_conflict(self):
        self.roster()
        first = self.intake("A")
        second = self.intake("B", eta="13:00", arrival_until="14:30")
        a = self.decide(first)["appointment"]
        b = self.decide(second)["appointment"]
        path = f"/bookings/{first}/reservation"
        self.send("POST", path, {"action": "protect", "reason": "Fixed slot"})
        conflicting = {"action": "amend", "reason": "Try", "start": "13:00", "end": "14:30",
                       "worker_ids": b["worker_ids"], "dock_id": b["dock_id"]}
        self.reason(self.send("POST", path, conflicting, status=409), "commitment_conflict")
        updated = self.send("POST", path, conflicting | {"start": "10:00", "end": "11:30",
                                                       "worker_ids": a["worker_ids"], "dock_id": a["dock_id"]})
        self.assertEqual(updated["reservation"]["starts_at"], f"{DAY}T10:00:00+08:00")
        self.reason(self.send("PUT", f"/warehouses/{DAY}/roster",
                              {"headcount": 1, "generate_worker_ids": True}, status=409), "commitment_conflict")
        self.client.app.state.store.refresh_all()
        bookings = self.day()["bookings"]
        current = next(booking for booking in bookings if booking["booking_id"] == first)
        self.assertEqual(current["reservation"], updated["reservation"])
        self.send("POST", path, {"action": "release", "reason": "Approved change"})
        current = next(booking for booking in self.day()["bookings"] if booking["booking_id"] == first)
        self.assertIsNone(current["reservation"])
        self.assertEqual(current["day"], DAY)
        self.assertEqual(current["appointment"]["starts_at"], updated["reservation"]["starts_at"])

    def test_recommendation_options_stale_mask_and_override(self):
        self.roster(unavailable={"W06": [{"start": "09:00", "end": "11:00"}]})
        first = self.intake("A", arrival_until="10:00")
        self.decide(first)
        self.decide(self.intake("Competing booking", eta="11:30", arrival_until="13:30"))
        self.set_clock("08:00")
        self.reason(self.event(first, "assign", worker_ids=["W01", "W02"], dock_id="D2", status=409),
                    "invalid_transition")
        self.event(first, "arrival")
        self.set_clock("08:01")
        proposal = self.advice()
        self.assertEqual(proposal["feasible_crew_sizes"], [2, 3, 4])
        self.assertIn("crew", proposal["estimated_duration"]["factors"])
        self.intake("Revision bump")
        self.reason(self.event(first, "assign", worker_ids=proposal["worker_ids"], dock_id=proposal["dock_id"],
                               recommendation_id=proposal["recommendation_id"], status=409), "stale_recommendation")
        proposal = self.advice()
        self.reason(self.event(first, "assign", worker_ids=["W01", "W02", "W03"], dock_id=proposal["dock_id"],
                               recommendation_id=proposal["recommendation_id"], status=422), "override_reason_required")
        self.reason(self.event(first, "assign", worker_ids=["W01", "W01"], dock_id="D2", status=409),
                    "resource_unavailable")
        self.reason(self.event(first, "assign", worker_ids=["W01", "W06"], dock_id="D2", status=409),
                    "resource_unavailable")
        assigned = self.event(first, "assign", worker_ids=["W01", "W02", "W03"], dock_id=proposal["dock_id"],
                              recommendation_id=proposal["recommendation_id"], override_reason="Keep separate duties")
        self.assertEqual(assigned["event"]["assignment"]["crew_size"], 3)
        self.assertEqual(assigned["event"]["decision_proposal"]["crew_size"], 2)

    def test_shared_bay_queue_can_call_fifth_container_and_sixth_lorry(self):
        with patch.object(SimulationRules, "configured", return_value=SimulationRules(container_cap=5)):
            self.client = self.new_client()
        shared = {"id": "D1", "vehicle_types": ["container", "lorry"]}
        self.roster(headcount=10, staging_capacity=1, shift={"start": "08:00", "end": "23:59"},
                    docks=[shared, {"id": "D2", "vehicle_types": ["container", "lorry"]}])
        containers = [self.intake(f"Container {index}", vehicle_type="container", urgent=index == 5)
                      for index in range(1, 6)]
        lorries = [self.intake(f"Lorry {index}", urgent=index == 6) for index in range(1, 7)]
        jobs = containers + lorries
        for job in jobs:
            self.decide(job)
        self.roster(headcount=10, docks=[shared])
        self.assertEqual(self.advice()["reason_code"], "shift_not_open")
        for index, job in enumerate(jobs):
            self.set_clock(f"08:{index:02d}")
            self.event(job, "arrival")
        self.assertEqual(self.day()["dispatch_queue"], [containers[-1], lorries[-1], *containers[:-1], *lorries[:-1]])
        proposal = self.advice()
        self.assertEqual((proposal["booking_id"], proposal["dock_id"], proposal["queue_size"]),
                         (containers[-1], "D1", 11))
        self.event(containers[-1], "assign", crew_size=proposal["crew_size"], dock_id="D1",
                   recommendation_id=proposal["recommendation_id"])
        self.assertEqual(self.day()["resources"]["crew_by_bay"], {"D1": proposal["crew_size"]})
        self.assertEqual(self.advice()["reason_code"], "bay_busy")
        self.set_clock("08:35")
        self.assertEqual(self.event(containers[-1], "start")["event"]["wait_minutes"], 31)
        self.set_clock("09:50")
        self.event(containers[-1], "complete")
        self.set_clock("10:19")
        self.assertEqual(self.advice()["reason_code"], "bay_busy")
        self.assertEqual(self.advice()["next_decision_at"], f"{DAY}T10:20:00+08:00")
        self.set_clock("10:20")
        second = self.advice()
        self.assertEqual((second["booking_id"], second["dock_id"]), (lorries[-1], "D1"))
        self.event(lorries[-1], "assign", crew_size=second["crew_size"], dock_id="D1",
                   recommendation_id=second["recommendation_id"])

    def test_skip_incompatible_first_job_and_refresh_after_staffing_change(self):
        self.roster(headcount=5, docks=[{"id": "D1", "vehicle_types": ["container", "lorry"]}])
        container = self.intake("Urgent container", vehicle_type="container", urgent=True)
        lorry = self.intake("Lorry")
        for job in (container, lorry):
            self.decide(job)
        self.set_clock("08:01")
        self.event(container, "arrival")
        self.set_clock("08:02")
        self.event(lorry, "arrival")
        self.roster(headcount=2, docks=[{"id": "D1", "vehicle_types": ["lorry"]}])
        proposal = self.advice()
        self.assertEqual((proposal["booking_id"], proposal["skipped_count"]), (lorry, 1))
        self.reason(self.event(container, "assign", crew_size=3, dock_id="D1", status=409),
                    "resource_unavailable")
        self.roster(headcount=2, docks=[{"id": "D1", "vehicle_types": ["container", "lorry"]}])
        self.set_clock("08:03")
        self.assertEqual(self.advice()["booking_id"], lorry)
        self.roster(headcount=5)
        self.assertEqual(self.advice()["booking_id"], container)

    def test_pause_during_break_and_protected_appointment(self):
        self.roster(headcount=4, docks=[{"id": "D1", "vehicle_types": ["container", "lorry"]}],
                    unavailable={f"W{index:02d}": [{"start": "12:00", "end": "13:00"}] for index in range(1, 5)})
        job = self.intake("Protected lorry", eta="13:30", arrival_until="18:00")
        self.decide(job)
        self.set_clock("11:55")
        self.event(job, "arrival")
        self.set_clock("12:00")
        self.assertEqual(self.advice()["reason_code"], "crew_break")
        self.assertEqual(self.advice()["next_decision_at"], f"{DAY}T13:00:00+08:00")
        self.send("POST", f"/bookings/{job}/reservation", {"action": "protect", "reason": "Confirmed agreement"})
        self.set_clock("13:00")
        self.assertEqual(self.advice()["reason_code"], "protected_appointment_pending")
        self.set_clock("13:30")
        self.assertEqual(self.advice()["reason_code"], "protected_appointment")

    def test_two_bays_run_with_separate_crews_after_staffing_change(self):
        bays = [{"id": bay, "vehicle_types": ["container", "lorry"]} for bay in ("D1", "D2")]
        self.roster(headcount=2, docks=bays)
        first, second = (self.intake(label) for label in ("Lorry A", "Lorry B"))
        for job in (first, second):
            self.decide(job)
        self.set_clock("08:00")
        self.event(first, "arrival")
        self.set_clock("08:01")
        self.event(second, "arrival")
        self.event(first, "assign", crew_size=2, dock_id="D1")
        self.assertEqual(self.advice()["reason_code"], "insufficient_crew")
        self.roster(headcount=4)
        self.set_clock("08:02")
        proposal = self.advice()
        self.assertEqual((proposal["booking_id"], proposal["dock_id"], proposal["worker_ids"]),
                         (second, "D2", ["W03", "W04"]))
        self.event(second, "assign", crew_size=2, dock_id="D2", recommendation_id=proposal["recommendation_id"])
        self.assertEqual(self.day()["resources"]["crew_by_bay"], {"D1": 2, "D2": 2})

    def contest(self, calls):
        barrier = Barrier(len(calls))
        clients = [self.new_client() for _ in calls]

        def send(pair):
            (path, body), client = pair
            barrier.wait(timeout=5)
            response = client.post(API + path, json=body, headers={"Idempotency-Key": "competing"})
            return response.status_code, response.json()

        with ThreadPoolExecutor(max_workers=len(calls)) as pool:
            return list(pool.map(send, zip(calls, clients)))

    def test_two_apps_cannot_approve_the_last_slot(self):
        self.roster(headcount=2, shift={"start": "08:00", "end": "10:00"},
                    docks=[{"id": "ONLY", "vehicle_types": ["lorry"]}])
        ids = [self.intake("A"), self.intake("B")]
        payload = {"action": "confirm", "reason": "Last slot", "expected_revision": self.revision()}
        result = self.contest([(f"/requests/{identifier}/decisions", payload) for identifier in ids])
        self.assertEqual(sorted(code for code, _ in result), [200, 409])
        self.reason(next(body for code, body in result if code == 409), "stale_revision")
        loser = ids[next(index for index, (code, _) in enumerate(result) if code == 409)]
        self.reason(self.send("POST", f"/requests/{loser}/decisions", {"action": "confirm", "reason": "Retried"},
                              status=409), "capacity_unavailable")
        self.assertEqual(self.count("bookings"), 1)
        self.assertEqual(self.count("manager_decisions"), 1)

    def assert_one_resource_allocation(self, headcount, docks, assignments):
        self.roster(headcount=headcount, docks=[{"id": dock, "vehicle_types": ["lorry"]} for dock in docks])
        ids = [self.intake("A"), self.intake("B")]
        for identifier in ids:
            self.decide(identifier)
        self.set_clock("12:30")
        for identifier in ids:
            self.event(identifier, "arrival")
        self.set_clock("12:31")
        payload = {"event": "assign", "occurred_at": self.clock.isoformat(), "expected_revision": self.revision()}
        calls = [(f"/bookings/{identifier}/events", payload | assignment)
                 for identifier, assignment in zip(ids, assignments)]
        result = self.contest(calls)
        self.assertEqual(sorted(code for code, _ in result), [200, 409])
        self.reason(next(body for code, body in result if code == 409), "stale_revision")
        loser = next(index for index, (code, _) in enumerate(result) if code == 409)
        self.reason(self.event(ids[loser], "assign", status=409, **assignments[loser]), "resource_unavailable")
        self.assertEqual(self.count("manager_events"), 3)
        self.assertEqual(len(self.day()["operational_assignments"]), 1)

    def test_two_apps_cannot_allocate_last_crew_on_separate_docks(self):
        self.assert_one_resource_allocation(2, ["A", "B"], [
            {"dock_id": "A", "worker_ids": ["W01", "W02"]},
            {"dock_id": "B", "worker_ids": ["W01", "W02"]},
        ])

    def test_two_apps_cannot_allocate_last_dock_with_separate_crews(self):
        self.assert_one_resource_allocation(4, ["ONLY"], [
            {"dock_id": "ONLY", "worker_ids": ["W01", "W02"]},
            {"dock_id": "ONLY", "worker_ids": ["W03", "W04"]},
        ])

    def test_database_busy_response_allows_same_key_after_release(self):
        self.roster()
        revision = self.revision()
        payload = {"requested_day": DAY, "direction": "inbound", "vehicle_type": "lorry", "eta": "09:00"}
        with closing(sqlite3.connect(self.db)) as holder:
            holder.execute("BEGIN IMMEDIATE")
            busy = self.send("POST", "/requests", payload, key="blocked", expected=revision, status=503)
            holder.rollback()
        self.reason(busy, "database_busy")
        retried = self.send("POST", "/requests", payload, key="blocked", expected=revision, status=201)
        self.assertEqual(retried["revision"], revision + 1)
        self.assertEqual(self.count("manager_requests"), 1)

    def test_delayed_capture_uses_cutoff_and_marks_missing_roster(self):
        self.roster()
        before = self.intake("Preopening")
        self.decide(before)
        self.set_clock("10:00")
        later = self.intake("After opening", eta="14:00", arrival_until="15:00")
        self.decide(later)
        opening = self.day()["opening_plan"]
        self.assertEqual(opening["status"], "complete")
        self.assertEqual(opening["cutoff_at"], f"{DAY}T08:00:00+08:00")
        self.assertEqual(opening["captured_at"], f"{DAY}T10:00:00+08:00")
        self.assertEqual([row["booking_id"] for row in opening["rows"]], [before])
        self.set_clock("10:00", NEXT_DAY)
        self.roster(NEXT_DAY)
        incomplete = self.day(NEXT_DAY)["opening_plan"]
        self.assertEqual(incomplete["status"], "incomplete")
        self.assertIn("roster_missing_at_cutoff", incomplete["incomplete_reasons"])

    def test_availability_explains_capacity_and_calendar_reports_dock_staffing(self):
        self.roster(headcount=12, shift={"start": "08:00", "end": "18:00"})
        self.roster(NEXT_DAY, headcount=12, shift={"start": "08:00", "end": "18:00"})
        response = self.client.post("/api/bookings", json={
            "id": "legacy-late", "day": DAY, "direction": "inbound", "vehicle": "container",
            "eta": "13:30", "service_minutes": 150,
        })
        self.assertEqual(response.status_code, 201)
        identifier = self.intake("Test container", vehicle_type="container", eta="14:00", arrival_until="15:00",
                                 load={"size": "large", "cargo": "palletised", "pallets": 10, "special_handling": True})
        base = f"{API}/requests/{identifier}/availability"
        original = self.revision()
        blocked = self.client.get(base).json()
        self.assertFalse(blocked["available"])
        self.assertIn("180 minutes with 6 workers", blocked["message"])
        self.assertIn("90 minutes at Dock D1, 16:30–18:00", blocked["message"])
        self.assertEqual(self.revision(), original)

        failure = self.send("POST", f"/requests/{identifier}/decisions",
                            {"action": "confirm", "reason": "Ready"}, status=409)
        self.assertEqual(failure["detail"]["message"], blocked["message"])
        self.assertEqual(next(row for row in self.day()["requests"] if row["request_id"] == identifier)["status"], "pending")
        legacy = self.client.get("/api/calendar", params={"date": DAY}).json()["days"][0]["assignments"][0]
        self.assertEqual(legacy["crew_count"], 1)
        self.assertIsNone(legacy["worker_count"])
        self.roster(headcount=12, legacy_crews={legacy["crew"]: ["W01", "W02", "W03"]})
        mapped = self.client.get("/api/calendar", params={"date": DAY}).json()["days"][0]["assignments"][0]
        self.assertEqual(mapped["worker_count"], 3)
        self.assertEqual(mapped["worker_ids"], ["W01", "W02", "W03"])

        preview = self.client.get(base, params={"date": NEXT_DAY}).json()
        self.assertTrue(preview["available"])
        self.assertEqual(preview["appointment"]["crew_size"], 6)
        confirmed = self.decide(identifier, target_day=NEXT_DAY, expected_target_revision=preview["target_revision"])
        self.assertEqual(confirmed["appointment"], preview["appointment"])
        calendar = self.client.get("/api/calendar", params={"date": NEXT_DAY}).json()["days"][0]
        appointment = calendar["assignments"][0]
        self.assertEqual((appointment["dock"], appointment["crew_count"], appointment["worker_count"]), ("D1", 1, 6))

    def test_openapi_and_error_shapes(self):
        schema = self.client.get("/openapi.json").json()
        parameters = schema["paths"][f"{API}/requests"]["post"]["parameters"]
        self.assertEqual(parameters[0]["name"], "Idempotency-Key")
        self.assertTrue(parameters[0]["required"])
        self.assertEqual(self.client.post(f"{API}/requests", json={}).status_code, 422)
        self.reason(self.send("POST", "/requests/unknown/decisions", {"action": "waitlist", "reason": "R"}, status=404),
                    "not_found")

    def test_opening_manpower_revises_late_and_unstaffed_work(self):
        self.roster(headcount=8)
        first = self.intake("Opening work")
        later = self.intake("Replan this", eta="10:45", arrival_until="12:30")
        held = self.intake("Protection", eta="14:00", arrival_until="16:00")
        for identifier in (first, later, held):
            self.decide(identifier)
        self.send("POST", f"/bookings/{held}/reservation", {"action": "protect", "reason": "Locked by manager"})
        outbound = self.client.post("/api/bookings", json={
            "id": "outbound-control", "day": DAY, "direction": "outbound", "vehicle": "truck", "eta": "15:15"
        })
        self.assertEqual(outbound.status_code, 201)
        self.set_clock("08:00")
        store = self.client.app.state.store
        store.capture_openings()
        opening = self.day()["crew_plan"]["opening"]
        self.assertEqual(set(row["booking_id"] for row in opening["rows"]), {first, later, held})
        store.capture_openings()
        self.assertEqual(self.count("manager_crew_plans"), 1)

        self.set_clock("08:30")
        day_revision = self.revision()
        receipt = self.event(first, "arrival", key="late-gate", expected=day_revision)
        plan = self.day()["crew_plan"]
        self.assertEqual(plan["opening"], opening)
        self.assertEqual(plan["latest"]["trigger"]["code"], "gate_arrival")
        self.assertTrue(any(row["booking_id"] == first for row in plan["latest"]["changes"]))
        self.assertEqual(self.event(first, "arrival", key="late-gate", expected=day_revision), receipt)
        self.assertEqual(self.day()["crew_plan"], plan)

        self.set_clock("08:31")
        advice = self.advice()
        self.event(first, "assign", worker_ids=advice["worker_ids"], dock_id=advice["dock_id"],
                   recommendation_id=advice["recommendation_id"])
        before = self.day()["crew_plan"]
        self.set_clock("08:32")
        changes = {"headcount": 6, "generate_worker_ids": True, "unavailable": {
            f"W{index:02d}": [{"start": "10:45", "end": "13:30"}] for index in range(1, 7)
        }}
        stale = self.send("PUT", f"/warehouses/{DAY}/roster", changes, expected=day_revision, status=409)
        self.reason(stale, "stale_revision")
        self.send("PUT", f"/warehouses/{DAY}/roster", changes)
        revised = self.day()["crew_plan"]
        self.assertEqual(revised["opening"], opening)
        self.assertEqual(revised["latest"]["trigger"]["code"], "staffing_change")
        old = {row["booking_id"]: row for row in before["latest"]["rows"]}
        new = {row["booking_id"]: row for row in revised["latest"]["rows"]}
        self.assertEqual(new[first], old[first])
        self.assertEqual(new[held], old[held])
        self.assertNotEqual(new[later], old[later])
        self.set_clock("08:43")
        started = self.event(first, "start")
        self.assertEqual(started["event"]["wait_minutes"], 13)
        self.assertEqual(self.new_client().get(f"{API}/days/{DAY}").json()["crew_plan"], self.day()["crew_plan"])
