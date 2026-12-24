"""Stage 4 verification suite: real-time MYT clock boundaries, strict causal disclosure,
restart/backward-clock recovery, competing bookings, atomic rollback, roster overrides,
closed-day skipping, stale reschedule protection, FIFO waitlist promotion, two-stage
container / one-stage lorry completion, customer match review, and origin/outbound guards.
"""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from pridelogix.backend.database import connect, encode, initialize
from pridelogix.backend.history import create_sample_fixture, import_history
from pridelogix.backend.operations import CustomerBookingRequest, submit_customer_booking
from website_deployment.web import create_app


class RealtimeOperationsApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.tmp / "ops.db"
        initialize(self.db)
        self.now = datetime.fromisoformat("2026-12-18T10:00:00+08:00")
        self.app = create_app(self.db, daily_refresh=False, clock=lambda: self.now)

    def _seed_weekly_defaults(self, client: TestClient, friday_headcount: int = 7):
        days = [
            {"weekday": 0, "headcount": 7, "shift_start": "08:00", "shift_end": "18:00", "closed": False},
            {"weekday": 1, "headcount": 7, "shift_start": "08:00", "shift_end": "18:00", "closed": False},
            {"weekday": 2, "headcount": 7, "shift_start": "08:00", "shift_end": "18:00", "closed": False},
            {"weekday": 3, "headcount": 7, "shift_start": "08:00", "shift_end": "18:00", "closed": False},
            {"weekday": 4, "headcount": friday_headcount, "shift_start": "08:00", "shift_end": "18:00", "closed": False},
            {"weekday": 5, "headcount": 5, "shift_start": "08:00", "shift_end": "16:00", "closed": False},
            {"weekday": 6, "headcount": 0, "shift_start": "08:00", "shift_end": "08:00", "closed": True},
        ]
        r = client.put("/api/v1/roster/weekly", json={"days": days})
        self.assertEqual(r.status_code, 200, r.text)

    def _booking_payload(self, day: str, ref: str, **overrides) -> dict:
        base = {
            "direction": "inbound",
            "requested_day": day,
            "vehicle_type": "container",
            "vehicle_format": "40ft",
            "cargo_type": "loose",
            "arrival_preference": "morning",
            "reference": ref,
            "oms_declared": True,
            "client_name": "Alpha Goods Sdn. Bhd.",
            "phone": "+6012-3456789",
            "email": "ops@alphagoods.my",
            "estimated_quantity": 1200,
            "estimated_unit": "cartons",
        }
        base.update(overrides)
        return base

    def test_clock_disclosure_order_0759_0800_0812_1200_and_side_effect_free_browsing(self):
        with TestClient(self.app) as client:
            self._seed_weekly_defaults(client)
            # Booking submitted on 18 Dec for 21 Dec
            self.now = datetime.fromisoformat("2026-12-18T10:00:00+08:00")
            resp = client.post(
                "/api/v1/bookings",
                headers={"Idempotency-Key": "dec18-bk1"},
                json=self._booking_payload("2026-12-21", "OMS-DEC18-01"),
            )
            self.assertEqual(resp.status_code, 201, resp.text)
            bk_id = resp.json()["booking_id"]
            req_id = resp.json()["request_id"]

            # Seed prior COMMIT (19 Dec 16:00), reserve pool, 07:55 attendance, 08:12 absence, and 12:00 actual quantity
            with closing(connect(self.db)) as conn:
                conn.execute("INSERT OR IGNORE INTO manager_days(day) VALUES ('2026-12-21')")
                conn.execute(
                    """INSERT INTO staffing_decisions(
                           service_day, phase, revision, cutoff, recorded_at, cap, recommendation,
                           approved, committed, policy, reason, input_digest, inputs
                       ) VALUES ('2026-12-21', 'COMMIT', 1, '2026-12-19T08:00:00+00:00',
                                 '2026-12-19T08:00:00+00:00', 7, 5, 5, 5, 'PPO+', 'prior_commit', 'd1', '{}')"""
                )
                conn.execute(
                    "INSERT INTO reserve_pools(week_start, workers, effective_at, recorded_at) VALUES ('2026-12-21', 3, '2026-12-18T02:00:00+00:00', '2026-12-18T02:00:00+00:00')"
                )
                # 5 regulars present + 2 reserves offered at 07:55 MYT (23:55 UTC prev day)
                for idx in range(1, 6):
                    conn.execute(
                        "INSERT OR IGNORE INTO worker_profiles(id, display_name, created_at) VALUES (?, ?, '2025-01-01T00:00:00+00:00')",
                        (f"W{idx:02d}", f"Worker {idx}"),
                    )
                    conn.execute(
                        """INSERT INTO workforce_attendance(id, day, worker_id, role, status, effective_at, recorded_at)
                           VALUES (?, '2026-12-21', ?, 'regular', 'present', '2026-12-20T23:55:00+00:00', '2026-12-20T23:55:00+00:00')""",
                        (f"ATT-REG-{idx}", f"W{idx:02d}"),
                    )
                for idx in range(1, 3):
                    conn.execute(
                        "INSERT OR IGNORE INTO worker_profiles(id, display_name, created_at) VALUES (?, ?, '2025-01-01T00:00:00+00:00')",
                        (f"R{idx:02d}", f"Reserve {idx}"),
                    )
                    conn.execute(
                        """INSERT INTO workforce_attendance(id, day, worker_id, role, status, effective_at, recorded_at)
                           VALUES (?, '2026-12-21', ?, 'reserve', 'offered', '2026-12-20T23:55:00+00:00', '2026-12-20T23:55:00+00:00')""",
                        (f"ATT-RES-{idx}", f"R{idx:02d}"),
                    )
                # 08:12 MYT absence (00:12 UTC)
                conn.execute(
                    """INSERT INTO workforce_attendance(id, day, worker_id, role, status, effective_at, recorded_at)
                       VALUES ('ATT-ABS-0812', '2026-12-21', 'W05', 'regular', 'absent',
                               '2026-12-21T00:12:00+00:00', '2026-12-21T00:12:00+00:00')"""
                )
                # 12:00 MYT actual quantity (04:00 UTC)
                conn.execute(
                    """INSERT INTO cargo_quantities(id, request_id, booking_id, kind, quantity, unit, source, effective_at, recorded_at)
                       VALUES ('QTY-ACT-1200', ?, ?, 'actual', 1350, 'cartons', 'manager_unloading',
                               '2026-12-21T04:00:00+00:00', '2026-12-21T04:00:00+00:00')""",
                    (req_id, bk_id),
                )
                conn.commit()

            # 1. At 07:59 MYT on 21 Dec
            self.now = datetime.fromisoformat("2026-12-21T07:59:00+08:00")
            s_0759 = client.get("/api/v1/shifts/2026-12-21").json()
            self.assertEqual(len(s_0759["orders"]), 1)
            self.assertEqual(s_0759["orders"][0]["reference"], "OMS-DEC18-01")
            self.assertEqual(s_0759["attendance"]["regular_absent"], 0)
            self.assertIsNone(s_0759["orders"][0]["actual_quantity"])
            self.assertFalse(any(d["phase"] == "REVISE" for d in s_0759["staffing_decisions"]))

            # Browsing future dates must be strictly side-effect free
            before_changes = client.get("/api/v1/changes").json()
            _ = client.get("/api/v1/shifts/2026-12-28")
            _ = client.get(
                "/api/v1/availability",
                params={"month": "2027-01", "vehicle_type": "container", "vehicle_format": "40ft", "cargo_type": "loose"},
            )
            after_changes = client.get("/api/v1/changes").json()
            self.assertEqual(before_changes["change_version"], after_changes["change_version"])
            self.assertEqual(before_changes["last_refresh"], after_changes["last_refresh"])

            # 2. At 08:00 MYT: opening plan executes using 18 Dec booking and 08:00 attendance
            self.now = datetime.fromisoformat("2026-12-21T08:00:00+08:00")
            ref_0800 = client.post("/api/v1/clock/refresh").json()
            self.assertEqual(len(ref_0800["actions_taken"]), 1)
            self.assertEqual(ref_0800["actions_taken"][0]["event"], "opening_plan")
            s_0800 = client.get("/api/v1/shifts/2026-12-21").json()
            revises_0800 = [d for d in s_0800["staffing_decisions"] if d["phase"] == "REVISE"]
            self.assertEqual(len(revises_0800), 1)
            self.assertEqual(revises_0800[0]["absent"], 0)
            self.assertIsNone(s_0800["orders"][0]["actual_quantity"])

            # 3. At 08:12 MYT: newly disclosed absence triggers an appended revision
            self.now = datetime.fromisoformat("2026-12-21T08:12:00+08:00")
            ref_0812 = client.post("/api/v1/clock/refresh").json()
            self.assertEqual(len(ref_0812["actions_taken"]), 1)
            self.assertEqual(ref_0812["actions_taken"][0]["event"], "attendance_change_revision")
            s_0812 = client.get("/api/v1/shifts/2026-12-21").json()
            self.assertEqual(s_0812["attendance"]["regular_absent"], 1)
            revises_0812 = [d for d in s_0812["staffing_decisions"] if d["phase"] == "REVISE"]
            self.assertEqual(len(revises_0812), 2)
            # Original 08:00 opening plan preserved intact; second revision reflects absent=1
            self.assertEqual(revises_0812[0], revises_0800[0])
            self.assertEqual(revises_0812[1]["absent"], 1)
            self.assertIsNone(s_0812["orders"][0]["actual_quantity"])

            # 4. At 12:00 MYT: actual quantity becomes visible without altering earlier plans
            self.now = datetime.fromisoformat("2026-12-21T12:00:00+08:00")
            ref_1200 = client.post("/api/v1/clock/refresh").json()
            self.assertEqual(ref_1200["actions_taken"], [])
            s_1200 = client.get("/api/v1/shifts/2026-12-21").json()
            self.assertEqual(s_1200["orders"][0]["actual_quantity"], 1350)
            self.assertEqual(s_1200["orders"][0]["estimated_quantity"], 1200)
            self.assertEqual(
                [d for d in s_1200["staffing_decisions"] if d["phase"] == "REVISE"],
                revises_0812,
            )

    def test_late_startup_0820_reopen_0821_backward_clock_missing_commit_and_coverage_boundary(self):
        with closing(connect(self.db)) as conn:
            conn.execute(
                """INSERT INTO runtime_state(key, value, updated_at)
                   VALUES ('history_coverage', ?, '2026-12-01T00:00:00+00:00')""",
                (encode({"first_month": "2025-01", "last_month": "2027-01"}),),
            )
            conn.commit()

        with TestClient(self.app) as client:
            self._seed_weekly_defaults(client)
            # 08:20 startup with NO prior commitment and NO attendance yet
            self.now = datetime.fromisoformat("2026-12-21T08:20:00+08:00")
            r_0820 = client.post("/api/v1/clock/refresh").json()
            self.assertEqual(r_0820["status"]["opening_status"]["status"], "provisional_attendance_pending")
            self.assertEqual(r_0820["status"]["opening_status"]["late_refresh_minutes"], 20)
            gap_kinds = {g["kind"] for g in r_0820["status"]["staffing_gaps"]}
            self.assertIn("late_refresh", gap_kinds)
            self.assertIn("missing_prior_commitment", gap_kinds)

            # 08:21 reopen -> no duplicate actions or duplicate late_refresh gaps
            self.now = datetime.fromisoformat("2026-12-21T08:21:00+08:00")
            r_0821 = client.post("/api/v1/clock/refresh").json()
            self.assertEqual(r_0821["actions_taken"], [])
            late_gaps = [g for g in r_0821["status"]["staffing_gaps"] if g["kind"] == "late_refresh"]
            self.assertEqual(len(late_gaps), 1)

            # Backward clock adjustment to 08:10 -> flagged, no duplicate action
            self.now = datetime.fromisoformat("2026-12-21T08:10:00+08:00")
            r_back = client.post("/api/v1/clock/refresh").json()
            self.assertTrue(r_back["clock_reversed"])
            self.assertEqual(r_back["actions_taken"], [])
            self.assertTrue(any(a["kind"] == "clock_reversal" for a in r_back["status"]["clock_anomalies"]))

            # History coverage boundary after Jan 2027
            self.now = datetime.fromisoformat("2027-02-02T09:00:00+08:00")
            ch = client.get("/api/v1/changes").json()
            self.assertTrue(ch["history_coverage_ended"])

    def test_competing_last_place_booking_idempotency_and_atomic_rollback(self):
        with TestClient(self.app) as client:
            self._seed_weekly_defaults(client)
            self.now = datetime.fromisoformat("2026-12-21T09:00:00+08:00")
            # Fill 2 of 3 container places on 2026-12-22
            for i in range(1, 3):
                r = client.post(
                    "/api/v1/bookings",
                    headers={"Idempotency-Key": f"seed-bk-{i}"},
                    json=self._booking_payload("2026-12-22", f"OMS-SEED-{i}", vehicle_format="20ft"),
                )
                self.assertEqual(r.status_code, 201, r.text)

            # Both independent clients check public availability and see places_left == 1, zero PII/roster leaks
            avail = client.get(
                "/api/v1/availability",
                params={"month": "2026-12", "vehicle_type": "container", "vehicle_format": "20ft", "cargo_type": "loose"},
            ).json()
            day22 = next(d for d in avail["days"] if d["day"] == "2026-12-22")
            self.assertEqual(day22["state"], "available")
            self.assertEqual(day22["places_left"], 1)
            self.assertNotIn("roster_cap", day22)
            self.assertNotIn("client_name", json.dumps(avail))

        # Two independent clients race for the last place
        def submit_race(idx: int):
            with TestClient(create_app(self.db, daily_refresh=False, clock=lambda: self.now)) as c:
                return c.post(
                    "/api/v1/bookings",
                    headers={"Idempotency-Key": f"race-client-{idx}"},
                    json=self._booking_payload("2026-12-22", f"OMS-RACE-{idx}", vehicle_format="20ft"),
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(submit_race, 1)
            f2 = pool.submit(submit_race, 2)
            res1, res2 = f1.result(), f2.result()

        statuses = sorted([res1.status_code, res2.status_code])
        self.assertEqual(statuses, [201, 409], (res1.text, res2.text))
        winner_idx, winner = (1, res1) if res1.status_code == 201 else (2, res2)
        loser = res2 if winner_idx == 1 else res1
        self.assertEqual(loser.json()["detail"]["reason_code"], "capacity_unavailable")
        self.assertGreaterEqual(len(loser.json()["detail"]["alternatives"]), 1)

        with TestClient(self.app) as client:
            # Winner retry with identical key + payload returns exact same booking_id
            retry = client.post(
                "/api/v1/bookings",
                headers={"Idempotency-Key": f"race-client-{winner_idx}"},
                json=self._booking_payload("2026-12-22", f"OMS-RACE-{winner_idx}", vehicle_format="20ft"),
            )
            self.assertEqual(retry.status_code, 201)
            self.assertEqual(retry.json()["booking_id"], winner.json()["booking_id"])

            # Reusing winner's key with changed payload -> 409
            mutated = client.post(
                "/api/v1/bookings",
                headers={"Idempotency-Key": f"race-client-{winner_idx}"},
                json=self._booking_payload("2026-12-22", "OMS-MUTATED-REF", vehicle_format="20ft"),
            )
            self.assertEqual(mutated.status_code, 409)

        # Atomic rollback check: failure between saving booking and writing audit leaves neither committed
        with closing(connect(self.db, readonly=True)) as conn:
            bk_before = conn.execute("SELECT COUNT(*) FROM bookings").fetchone()[0]
            aud_before = conn.execute("SELECT COUNT(*) FROM manager_audit").fetchone()[0]
            wl_before = conn.execute("SELECT COUNT(*) FROM manager_requests WHERE status='waitlisted'").fetchone()[0]
            self.assertEqual(bk_before, 3)
            self.assertEqual(wl_before, 0)

        req_obj = CustomerBookingRequest.model_validate(
            self._booking_payload("2026-12-23", "OMS-ROLLBACK-01", vehicle_format="20ft")
        )
        with closing(connect(self.db)) as conn:
            conn.execute("""CREATE TRIGGER interrupt_booking BEFORE INSERT ON manager_audit
                            WHEN NEW.operation='public_booking'
                            BEGIN SELECT RAISE(ABORT, 'interrupted audit'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "interrupted audit"):
            submit_customer_booking(self.db, req_obj, "rollback-key-1", self.now)

        with closing(connect(self.db, readonly=True)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM bookings").fetchone()[0], bk_before)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM manager_audit").fetchone()[0], aud_before)

    def test_later_weekly_roster_is_hidden_from_both_pages_and_the_shift(self):
        with TestClient(self.app) as client:
            self._seed_weekly_defaults(client, friday_headcount=0)
            recorded = self.now
            for instant, expected in (("2026-12-16T09:00:00+08:00", 7), (recorded.isoformat(), 0)):
                self.now = datetime.fromisoformat(instant)
                roster = client.get("/api/v1/roster/weekly").json()
                shift = client.get("/api/v1/shifts/2027-01-01").json()
                dates = client.get("/api/v1/availability?month=2027-01").json()["days"]
                self.assertEqual(roster["days"][4]["headcount"], expected)
                self.assertEqual(shift["roster"]["headcount"], expected)
                self.assertEqual(dates[0]["state"], "available" if expected else "full")

    def test_zero_roster_cannot_be_bypassed_by_staffing_override(self):
        with TestClient(self.app) as client:
            url = "/api/v1/warehouses/2026-12-22/"
            saved = client.put(url + "roster-override", json={"headcount": 0, "expected_revision": 0})
            response = client.post(url + "staffing-override", json={
                "approved_workers": 3, "expected_revision": saved.json()["revision"], "reason": "test",
            })
            self.assertEqual(response.status_code, 422)
            self.assertEqual(client.get("/api/v1/shifts/2026-12-22").json()["staffing_decisions"], [])

    def test_booking_replay_remains_idempotent_on_the_day_of_service(self):
        body = self._booking_payload("2026-12-22", "IDEMPOTENT-22")
        with TestClient(self.app) as client:
            def submit():
                return client.post("/api/v1/bookings", headers={"Idempotency-Key": "repeat-22"}, json=body)

            first = submit()
            self.assertEqual(first.status_code, 201, first.text)
            self.now = datetime.fromisoformat("2026-12-22T11:00:00+08:00")
            self.assertEqual(submit().json(), first.json())
            body["reference"] = "CHANGED"
            self.assertEqual(submit().status_code, 409)

    def test_customer_contact_fields_cannot_be_omitted_or_replaced_by_defaults(self):
        with TestClient(self.app) as client:
            for field in ("email", "phone"):
                body = self._booking_payload("2026-12-22", "MISSING-CONTACT")
                del body[field]
                for variant in (body, {**body, field: "   "}):
                    response = client.post("/api/v1/bookings", headers={"Idempotency-Key": field}, json=variant)
                    self.assertEqual(response.status_code, 422)
            self.assertEqual(client.get("/api/v1/shifts/2026-12-22").json()["orders"], [])

    def test_roster_overrides_closed_christmas_skip_and_stale_reschedule_preserves_original(self):
        with TestClient(self.app) as client:
            self.now = datetime.fromisoformat("2026-12-16T09:00:00+08:00")
            self._seed_weekly_defaults(client, friday_headcount=7)

            # Override ONLY Friday 2026-12-18 from 7 -> 5
            s18 = client.get("/api/v1/shifts/2026-12-18").json()
            r_ov = client.put(
                "/api/v1/warehouses/2026-12-18/roster-override",
                json={"headcount": 5, "reason": "Friday staff training", "expected_revision": s18["revision"]},
            )
            self.assertEqual(r_ov.status_code, 200, r_ov.text)
            self.assertEqual(client.get("/api/v1/shifts/2026-12-18").json()["roster"]["headcount"], 5)
            self.assertEqual(client.get("/api/v1/shifts/2027-01-01").json()["roster"]["headcount"], 7)

            # Zero override blocks online bookings on 2026-12-18
            s18 = client.get("/api/v1/shifts/2026-12-18").json()
            r_zero = client.put(
                "/api/v1/warehouses/2026-12-18/roster-override",
                json={"headcount": 0, "reason": "Full warehouse stocktake", "expected_revision": s18["revision"]},
            )
            self.assertEqual(r_zero.status_code, 200, r_zero.text)
            av18 = client.get(
                "/api/v1/availability",
                params={"month": "2026-12", "vehicle_type": "container", "vehicle_format": "20ft", "cargo_type": "loose"},
            ).json()
            d18 = next(d for d in av18["days"] if d["day"] == "2026-12-18")
            self.assertEqual(d18["places_left"], 0)
            self.assertEqual(d18["state"], "full")

            # Deleting override restores weekly Friday default of 7
            r_del = client.delete("/api/v1/warehouses/2026-12-18/roster")
            self.assertEqual(r_del.status_code, 200, r_del.text)
            self.assertEqual(r_del.json()["headcount"], 7)
            self.assertEqual(r_del.json()["source"], "weekly_default")

            # Mark 2026-12-25 (Christmas) closed
            with closing(connect(self.db)) as conn:
                conn.execute(
                    """INSERT INTO calendar_disruptions(id, day, scope, kind, label, closed, effective_at, recorded_at)
                       VALUES ('HOL-XMAS', '2026-12-25', 'warehouse', 'holiday', 'Christmas Day', 1, '2026-12-01T00:00:00+00:00', '2026-12-01T00:00:00+00:00')"""
                )
                conn.commit()

            # Book 3 confirmed 20ft loose containers on 2026-12-24 (with headcount=7, all 3 fit!)
            bk_ids = []
            for idx in range(1, 4):
                rb = client.post(
                    "/api/v1/bookings",
                    headers={"Idempotency-Key": f"dec24-c{idx}"},
                    json=self._booking_payload("2026-12-24", f"OMS-DEC24-{idx}", vehicle_format="20ft", cargo_type="loose"),
                )
                self.assertEqual(rb.status_code, 201, rb.text)
                bk_ids.append(rb.json()["booking_id"])

            # Reduce 2026-12-24 headcount to 2 (fits 2 containers, NOT 3)
            s24 = client.get("/api/v1/shifts/2026-12-24").json()
            r_drop = client.put(
                "/api/v1/warehouses/2026-12-24/roster-override",
                json={"headcount": 2, "reason": "Leave shortage", "expected_revision": s24["revision"]},
            )
            self.assertEqual(r_drop.status_code, 200, r_drop.text)
            drop_data = r_drop.json()
            # All 3 confirmed containers remain visible (never auto-cancelled or moved)
            s24_after = client.get("/api/v1/shifts/2026-12-24").json()
            self.assertEqual(len(s24_after["orders"]), 3)
            self.assertGreaterEqual(len(drop_data["at_risk_bookings"]), 1)

            at_risk_item = drop_data["at_risk_bookings"][0]
            target_bk = at_risk_item["booking_id"]
            # Must skip closed 2026-12-25 and suggest 2026-12-26 morning
            self.assertEqual(at_risk_item["earliest_alternative"]["day"], "2026-12-26")
            self.assertEqual(at_risk_item["earliest_alternative"]["arrival_preference"], "morning")

            # Preview reschedule options and then make target 2026-12-26 stale
            opts = client.get(f"/api/v1/bookings/{target_bk}/reschedule-options").json()
            stale_src_rev = opts["source_revision"]
            stale_tgt_rev = opts["alternatives"][0]["revision"]

            # Competing booking arrives on 2026-12-26
            r_comp = client.post(
                "/api/v1/bookings",
                headers={"Idempotency-Key": "dec26-competing"},
                json=self._booking_payload("2026-12-26", "OMS-DEC26-COMP", vehicle_format="20ft", cargo_type="palletised", estimated_quantity=10, estimated_unit="pallets"),
            )
            self.assertEqual(r_comp.status_code, 201, r_comp.text)

            # Rescheduling with stale target revision fails 409 and preserves original 24 Dec commitment
            r_stale = client.post(
                f"/api/v1/bookings/{target_bk}/reschedule",
                headers={"Idempotency-Key": "resched-stale"},
                json={
                    "new_day": "2026-12-26",
                    "arrival_preference": "morning",
                    "customer_agreed": True,
                    "reason": "Customer agreed to Saturday morning",
                    "expected_source_revision": stale_src_rev,
                    "expected_target_revision": stale_tgt_rev,
                },
            )
            self.assertEqual(r_stale.status_code, 409)
            self.assertEqual(r_stale.json()["detail"]["reason_code"], "stale_revision")
            self.assertEqual(len(client.get("/api/v1/shifts/2026-12-24").json()["orders"]), 3)

            # Refresh target revision and commit reschedule cleanly
            fresh_opts = client.get(f"/api/v1/bookings/{target_bk}/reschedule-options").json()
            fresh_tgt = next(a for a in fresh_opts["alternatives"] if a["day"] == "2026-12-26")
            r_ok = client.post(
                f"/api/v1/bookings/{target_bk}/reschedule",
                headers={"Idempotency-Key": "resched-fresh"},
                json={
                    "new_day": "2026-12-26",
                    "arrival_preference": "morning",
                    "customer_agreed": True,
                    "reason": "Customer agreed to Saturday morning",
                    "expected_source_revision": fresh_opts["source_revision"],
                    "expected_target_revision": fresh_tgt["revision"],
                },
            )
            self.assertEqual(r_ok.status_code, 200, r_ok.text)
            self.assertEqual(len(client.get("/api/v1/shifts/2026-12-24").json()["orders"]), 2)
            self.assertEqual(len(client.get("/api/v1/shifts/2026-12-26").json()["orders"]), 2)

    def test_legacy_waitlist_fifo_promotion_window_skip_and_date_isolation(self):
        with TestClient(self.app) as client:
            self._seed_weekly_defaults(client)
            self.now = datetime.fromisoformat("2026-12-21T10:00:00+08:00")
            # Fill 2026-12-23 with 3 confirmed containers
            reqs = []
            for idx in range(1, 4):
                r = client.post(
                    "/api/v1/bookings",
                    headers={"Idempotency-Key": f"wl-seed-{idx}"},
                    json=self._booking_payload("2026-12-23", f"OMS-FULL-{idx}", vehicle_format="20ft"),
                )
                self.assertEqual(r.status_code, 201, r.text)
                reqs.append(r.json()["request_id"])

            # Insert two disclosed waitlisted requests for 2026-12-23 (09:10 and 09:20) and one for 2026-12-24
            with closing(connect(self.db)) as conn:
                for rid, rday, ts, pref, vfmt in [
                    ("WL-0910", "2026-12-23", "2026-12-21T01:10:00+00:00", "morning", "20ft"),
                    ("WL-0920", "2026-12-23", "2026-12-21T01:20:00+00:00", "morning", "20ft"),
                    ("WL-OTHER", "2026-12-24", "2026-12-21T01:05:00+00:00", "morning", "20ft"),
                ]:
                    conn.execute("INSERT OR IGNORE INTO manager_days(day) VALUES (?)", (rday,))
                    payload = {
                        "requested_day": rday, "direction": "inbound", "vehicle_type": "container",
                        "vehicle_format": vfmt, "arrival_preference": pref, "reference": f"REF-{rid}",
                        "email": f"{rid.lower()}@example.my", "load": {"size": "small", "cargo": "loose"},
                    }
                    conn.execute(
                        """INSERT INTO manager_requests(
                               id, requested_day, status, revision, created_at, payload,
                               vehicle_type, vehicle_format, cargo_type, urgent
                           ) VALUES (?, ?, 'waitlisted', 1, ?, ?, 'container', ?, 'loose', 0)""",
                        (rid, rday, ts, encode(payload), vfmt),
                    )
                conn.commit()

            # Cancel one confirmed request on 2026-12-23 -> WL-0910 promoted before WL-0920
            s23 = client.get("/api/v1/shifts/2026-12-23").json()
            rc = client.post(
                f"/api/v1/requests/{reqs[0]}/cancel",
                headers={"Idempotency-Key": "cancel-free-one"},
                json={"expected_revision": s23["revision"], "reason": "Customer postponed shipment"},
            )
            self.assertEqual(rc.status_code, 200, rc.text)
            promoted = rc.json()["promoted_waitlist"]
            self.assertEqual([p["request_id"] for p in promoted], ["WL-0910"])

            with closing(connect(self.db, readonly=True)) as conn:
                st = dict(conn.execute("SELECT id, status FROM manager_requests WHERE id IN ('WL-0910','WL-0920','WL-OTHER')").fetchall())
                self.assertEqual(st, {"WL-0910": "confirmed", "WL-0920": "waitlisted", "WL-OTHER": "waitlisted"})
                notices = conn.execute("SELECT COUNT(*) FROM local_notices WHERE request_id='WL-0910' AND kind='waitlist_promotion'").fetchone()[0]
                self.assertEqual(notices, 1)

            # Incompatible-window skip test on 2026-12-29 (headcount=2: afternoon 40ft_high_cube loose cannot fit in 300m afternoon window,
            # while 09:20 morning 20ft palletised fits cleanly!)
            s29 = client.get("/api/v1/shifts/2026-12-29").json()
            client.put(
                "/api/v1/warehouses/2026-12-29/roster-override",
                json={"headcount": 2, "reason": "Small crew day", "expected_revision": s29["revision"]},
            )
            with closing(connect(self.db)) as conn:
                conn.execute("INSERT OR IGNORE INTO manager_days(day) VALUES ('2026-12-29')")
                for rid, ts, pref, vfmt, cargo in [
                    ("WL-SKIP-0910", "2026-12-21T01:10:00+00:00", "afternoon", "40ft_high_cube", "loose"),
                    ("WL-FIT-0920", "2026-12-21T01:20:00+00:00", "morning", "20ft", "palletised"),
                ]:
                    payload = {
                        "requested_day": "2026-12-29", "direction": "inbound", "vehicle_type": "container",
                        "vehicle_format": vfmt, "arrival_preference": pref, "reference": f"REF-{rid}",
                        "email": f"{rid.lower()}@example.my", "load": {"size": "large" if "40ft" in vfmt else "small", "cargo": cargo},
                    }
                    conn.execute(
                        """INSERT INTO manager_requests(
                               id, requested_day, status, revision, created_at, payload,
                               vehicle_type, vehicle_format, cargo_type, urgent
                           ) VALUES (?, '2026-12-29', 'waitlisted', 1, ?, ?, 'container', ?, ?, 0)""",
                        (rid, ts, encode(payload), vfmt, cargo),
                    )
                conn.commit()

            # Trigger waitlist check via a roster refresh (2 -> 2)
            s29 = client.get("/api/v1/shifts/2026-12-29").json()
            r_trig = client.put(
                "/api/v1/warehouses/2026-12-29/roster-override",
                json={"headcount": 2, "reason": "Recheck waitlist", "expected_revision": s29["revision"]},
            )
            self.assertEqual(r_trig.status_code, 200, r_trig.text)
            self.assertEqual([p["request_id"] for p in r_trig.json()["promoted_waitlist"]], ["WL-FIT-0920"])
            with closing(connect(self.db, readonly=True)) as conn:
                st2 = dict(conn.execute("SELECT id, status FROM manager_requests WHERE id IN ('WL-SKIP-0910','WL-FIT-0920')").fetchall())
                self.assertEqual(st2, {"WL-SKIP-0910": "waitlisted", "WL-FIT-0920": "confirmed"})

    def test_two_stage_container_one_stage_lorry_guards_and_customer_match_review(self):
        with closing(connect(self.db)) as conn:
            conn.execute(
                "INSERT INTO customers(id, created_at, segment, metadata) VALUES ('C001', '2025-01-01T00:00:00+00:00', 'retail', ?)",
                (encode({"display_name": "ABC Trading Logistics"}),),
            )
            conn.commit()

        with TestClient(self.app) as client:
            self._seed_weekly_defaults(client)
            self.now = datetime.fromisoformat("2026-12-21T09:00:00+08:00")

            # Direct outbound creation blocked (422)
            r_out = client.post(
                "/api/v1/bookings",
                headers={"Idempotency-Key": "out-1"},
                json=self._booking_payload("2026-12-22", "OMS-OUT-1", direction="outbound"),
            )
            self.assertEqual(r_out.status_code, 422)

            # Unexpected cross-origin rejected on loopback API (403)
            r_orig = client.get(
                "/api/v1/changes",
                headers={"Origin": "https://evil.example.com"},
            )
            self.assertEqual(r_orig.status_code, 403)
            self.assertEqual(r_orig.json()["detail"]["reason_code"], "forbidden_origin")

            # Book 1 container (ambiguous client "ABC Trading") and 1 lorry on 2026-12-22
            rc = client.post(
                "/api/v1/bookings",
                headers={"Idempotency-Key": "cnt-1"},
                json=self._booking_payload(
                    "2026-12-22", "OMS-CNT-1", client_name="ABC Trading",
                    estimated_quantity=1200, estimated_unit="cartons",
                ),
            )
            self.assertEqual(rc.status_code, 201, rc.text)
            cid = rc.json()["booking_id"]

            rl = client.post(
                "/api/v1/bookings",
                headers={"Idempotency-Key": "lor-1"},
                json=self._booking_payload(
                    "2026-12-22", "OMS-LOR-1", vehicle_type="lorry", vehicle_format="truck_lorry",
                    cargo_type="palletised", estimated_quantity=12, estimated_unit="pallets",
                ),
            )
            self.assertEqual(rl.status_code, 201, rl.text)
            lid = rl.json()["booking_id"]
            shift = client.get("/api/v1/shifts/2026-12-22").json()
            previews = {order["booking_id"]: order["roster_estimate"] for order in shift["orders"]}
            self.assertEqual([s["stage"] for s in previews[cid]], ["unloading", "post_unload"])
            self.assertEqual([s["stage"] for s in previews[lid]], ["unloading"])
            for interval in previews[cid] + previews[lid]:
                self.assertTrue(1 <= interval["workers"] <= shift["roster"]["headcount"])
                self.assertLess(interval["start_at"], interval["finish_at"])
                self.assertTrue(interval["finish_at"].endswith("+08:00"))

            # Customer match review: link "ABC Trading" -> C001 with approved alias
            cm = client.get("/api/v1/customer-matches").json()
            pending = [r for r in cm["reviews"] if r["entered_name"] == "ABC Trading" and r["status"] == "pending"]
            self.assertEqual(len(pending), 1)
            r_link = client.post(
                f"/api/v1/customer-matches/{pending[0]['id']}",
                json={"action": "link_existing", "customer_id": "C001", "approve_alias": True, "reason": "Confirmed trading name"},
            )
            self.assertEqual(r_link.status_code, 200, r_link.text)
            self.assertEqual(r_link.json()["entered_name"], "ABC Trading")
            self.assertEqual(r_link.json()["resolved_customer_id"], "C001")

            # Subsequent booking with "ABC Trading" auto-links with zero new pending match review
            rc2 = client.post(
                "/api/v1/bookings",
                headers={"Idempotency-Key": "cnt-2"},
                json=self._booking_payload("2026-12-23", "OMS-CNT-2", client_name="ABC Trading"),
            )
            self.assertEqual(rc2.status_code, 201, rc2.text)
            cm2 = client.get("/api/v1/customer-matches").json()
            self.assertFalse(any(r["entered_name"] == "ABC Trading" and r["status"] == "pending" for r in cm2["reviews"]))

            # Advance to service day 2026-12-22 and record gate arrivals at 09:00
            self.now = datetime.fromisoformat("2026-12-22T09:00:00+08:00")
            for idx, bid in enumerate((cid, lid), start=1):
                rev = client.get("/api/v1/days/2026-12-22").json()["revision"]
                ra = client.post(
                    f"/api/v1/bookings/{bid}/arrival-now",
                    headers={"Idempotency-Key": f"arr-{idx}"},
                    json={"expected_revision": rev},
                )
                self.assertEqual(ra.status_code, 200, ra.text)

            # Container unloaded at 12:00 -> bay frees at 12:30, estimate preserved alongside 1350 actual
            self.now = datetime.fromisoformat("2026-12-22T12:00:00+08:00")
            rev = client.get("/api/v1/shifts/2026-12-22").json()["revision"]
            c_stg1 = client.post(
                f"/api/v1/bookings/{cid}/complete",
                headers={"Idempotency-Key": "cnt-u1"},
                json={
                    "expected_stage": "unloading_finish",
                    "occurred_at": "2026-12-22T12:00:00+08:00",
                    "actual_quantity": 1350,
                    "actual_unit": "cartons",
                    "expected_revision": rev,
                },
            )
            self.assertEqual(c_stg1.status_code, 200, c_stg1.text)
            d1 = c_stg1.json()
            self.assertEqual(d1["bay_release_at"], "2026-12-22T12:30:00+08:00")
            self.assertTrue(d1["buffer_started"])
            self.assertFalse(d1["order_closed"])
            self.assertEqual(d1["next_milestone"], "stock_visible")

            # Repeated first click (new key, fresh revision) returns 409 and NEVER records stock_visible
            self.now = datetime.fromisoformat("2026-12-22T12:05:00+08:00")
            rev = client.get("/api/v1/shifts/2026-12-22").json()["revision"]
            c_dup = client.post(
                f"/api/v1/bookings/{cid}/complete",
                headers={"Idempotency-Key": "cnt-u1-repeat"},
                json={
                    "expected_stage": "unloading_finish",
                    "occurred_at": "2026-12-22T12:05:00+08:00",
                    "expected_revision": rev,
                },
            )
            self.assertEqual(c_dup.status_code, 409)
            self.assertEqual(c_dup.json()["detail"]["reason_code"], "duplicate_event")

            # Container stock visible at 14:15 -> closes order WITHOUT a second buffer
            self.now = datetime.fromisoformat("2026-12-22T14:15:00+08:00")
            rev = client.get("/api/v1/shifts/2026-12-22").json()["revision"]
            c_stg2 = client.post(
                f"/api/v1/bookings/{cid}/complete",
                headers={"Idempotency-Key": "cnt-sv1"},
                json={
                    "expected_stage": "stock_visible",
                    "occurred_at": "2026-12-22T14:15:00+08:00",
                    "expected_revision": rev,
                },
            )
            self.assertEqual(c_stg2.status_code, 200, c_stg2.text)
            self.assertFalse(c_stg2.json()["buffer_started"])
            self.assertTrue(c_stg2.json()["order_closed"])

            with closing(connect(self.db, readonly=True)) as conn:
                bufs = conn.execute(
                    "SELECT COUNT(*) FROM crew_assignment_intervals WHERE booking_id=? AND stage='buffer'", (cid,)
                ).fetchone()[0]
                self.assertEqual(bufs, 1)
                qtys = dict(conn.execute("SELECT kind, quantity FROM cargo_quantities WHERE booking_id=?", (cid,)).fetchall())
                self.assertEqual(qtys, {"estimate": 1200, "actual": 1350})

            # Lorry completes on first click and rejects second click
            rev = client.get("/api/v1/shifts/2026-12-22").json()["revision"]
            l_stg1 = client.post(
                f"/api/v1/bookings/{lid}/complete",
                headers={"Idempotency-Key": "lor-u1"},
                json={
                    "expected_stage": "unloading_finish",
                    "occurred_at": "2026-12-22T13:30:00+08:00",
                    "quantity_confirmed": True,
                    "expected_revision": rev,
                },
            )
            self.assertEqual(l_stg1.status_code, 200, l_stg1.text)
            self.assertTrue(l_stg1.json()["order_closed"])
            self.assertIsNone(l_stg1.json()["next_milestone"])

            rev = client.get("/api/v1/shifts/2026-12-22").json()["revision"]
            l_dup = client.post(
                f"/api/v1/bookings/{lid}/complete",
                headers={"Idempotency-Key": "lor-u2"},
                json={"expected_stage": "unloading_finish", "occurred_at": "2026-12-22T13:35:00+08:00", "expected_revision": rev},
            )
            self.assertEqual(l_dup.status_code, 409)
            l_sv = client.post(
                f"/api/v1/bookings/{lid}/complete",
                headers={"Idempotency-Key": "lor-sv"},
                json={"expected_stage": "stock_visible", "occurred_at": "2026-12-22T13:40:00+08:00", "expected_revision": rev},
            )
            self.assertEqual(l_sv.status_code, 422)

    def test_outlook_and_verify_replay_cli_on_imported_fixture(self):
        sample_src = self.tmp / "sample.sqlite"
        create_sample_fixture(sample_src, seed=4204)
        imported_db = self.tmp / "imported.db"
        import_history(sample_src, imported_db)

        now = datetime.fromisoformat("2026-12-28T09:00:00+08:00")
        app = create_app(imported_db, daily_refresh=False, clock=lambda: now)
        with TestClient(app) as client:
            r = client.get("/api/v1/outlook")
            self.assertEqual(r.status_code, 200, r.text)
            out = r.json()
            self.assertEqual(out["next_seven_days"]["window_start"], "2026-12-29")
            self.assertEqual(out["next_seven_days"]["window_end"], "2027-01-04")
            self.assertEqual(out["next_month"]["target_month"], "2027-01")
            self.assertIn("shortfall", out["next_seven_days"]["days"][0])
            self.assertEqual(out["next_seven_days"]["days"][0]["estimate_mode"], "cp_sat_verified")


if __name__ == "__main__":
    unittest.main()
