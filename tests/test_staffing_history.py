"""Stage 1 tests: backward-compatible SQLite v5 migration, customer isolation & 24-month synthetic history."""
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient


from website_deployment.database import LATEST_VERSION, backup, connect, initialize, replace_from, snapshot
from website_deployment.history_export import (
    read_customers,
    read_request_history,
    read_workforce_history,
)
from website_deployment.web import create_app


DAY = "2027-02-01"
AT_OPEN = datetime.fromisoformat(f"{DAY}T07:30:00+08:00")


class Stage1DatabaseAndHistoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_v4_to_v5_migration_preserves_unknown_customers_and_restores(self):
        db = self.root / "v4-source.sqlite"
        app = create_app(db, daily_refresh=False, clock=lambda: AT_OPEN)
        with TestClient(app) as client:
            client.put(
                f"/api/v1/warehouses/{DAY}/roster",
                json={"headcount": 6, "generate_worker_ids": True, "expected_revision": 0},
                headers={"Idempotency-Key": "roster-1"},
            ).raise_for_status()
            # Intake WITHOUT customer_id (simulates legacy record with unknown customer identity).
            resp = client.post(
                "/api/v1/requests",
                json={
                    "expected_revision": 1, "requested_day": DAY, "direction": "inbound",
                    "vehicle_type": "container", "vehicle_format": "40ft", "eta": "09:00",
                    "reference": "OMS-LEGACY-01", "load": {"cargo": "loose", "cartons": 600},
                },
                headers={"Idempotency-Key": "req-legacy"},
            )
            resp.raise_for_status()
            req_id = resp.json()["request_id"]
            # Decline the request so we verify rejected requests remain stored.
            client.post(
                f"/api/v1/requests/{req_id}/decisions",
                json={"expected_revision": 2, "action": "decline", "reason": "Full day"},
                headers={"Idempotency-Key": "dec-legacy"},
            ).raise_for_status()

        # Downgrade version marker and drop v5 tables to simulate an actual v4 DB cutover.
        with closing(connect(db)) as conn, conn:
            # Remove the later Alembic objects too. A real v4 file has no v6/v7 stamp.
            for table in (
                "daily_outlook_versions", "local_notices", "runtime_state", "import_journal",
                "crew_assignment_intervals", "cargo_quantities", "reserve_pools",
                "workforce_attendance", "worker_profiles", "roster_overrides",
                "weekly_roster_defaults", "calendar_disruptions", "customer_preferences",
                "customer_match_reviews", "customer_aliases",
                "staffing_decisions", "forecast_values", "forecast_issues",
                "service_segments", "request_revisions", "alembic_version",
            ):
                conn.execute(f"DROP TABLE IF EXISTS {table}")
            for col in ("handover_at", "origin", "oms_declared", "client_name", "quantity_unit"):
                conn.execute(f"ALTER TABLE manager_requests DROP COLUMN {col}")
            conn.execute("DROP TABLE shift_workforce")
            conn.execute("DROP TABLE yard_events")
            conn.execute("DROP TABLE manager_request_outcomes")
            conn.execute("DROP TABLE customers")
            conn.execute("PRAGMA user_version = 4")

        copied = backup(db, self.root / "v4-copy.sqlite")
        migrated = self.root / "v5-migrated.sqlite"
        replace_from(copied, migrated, prepare=lambda p: initialize(p, allow_populated=True))

        with closing(connect(migrated, readonly=True)) as conn:
            ver, _, _ = snapshot(conn)
        self.assertEqual(ver, LATEST_VERSION)
        self.assertEqual(LATEST_VERSION, 7)

        requests = read_request_history(migrated)
        self.assertEqual(len(requests), 1)
        self.assertIsNone(requests[0]["customer_id"])
        self.assertEqual(requests[0]["reference"], "OMS-LEGACY-01")
        self.assertEqual(requests[0]["status"], "declined")
        self.assertEqual(requests[0]["vehicle_type"], "container")
        self.assertEqual(requests[0]["cargo_type"], "loose")

        # Idempotent re-migration & backup restoration check.
        before = backup(migrated, self.root / "v5-backup.sqlite")
        initialize(migrated, allow_populated=True)
        restored = self.root / "v5-restored.sqlite"
        replace_from(before, restored)
        with closing(connect(migrated, readonly=True)) as c1, closing(connect(restored, readonly=True)) as c2:
            self.assertEqual(snapshot(c1), snapshot(c2))

    def test_customer_identity_is_isolated_from_oms_reference(self):
        db = self.root / "customer-isolation.sqlite"
        app = create_app(db, daily_refresh=False, clock=lambda: AT_OPEN)
        with TestClient(app) as client:
            client.put(
                f"/api/v1/warehouses/{DAY}/roster",
                json={"headcount": 6, "generate_worker_ids": True, "expected_revision": 0},
                headers={"Idempotency-Key": "r1"},
            ).raise_for_status()
            r1 = client.post(
                "/api/v1/requests",
                json={
                    "expected_revision": 1, "requested_day": DAY, "direction": "inbound",
                    "vehicle_type": "lorry", "vehicle_format": "truck_lorry", "eta": "10:00",
                    "customer_id": "CUST-0007", "reference": "OMS-202702-001",
                    "load": {"cargo": "palletised", "pallets": 8},
                },
                headers={"Idempotency-Key": "i1"},
            )
            r1.raise_for_status()
            r2 = client.post(
                "/api/v1/requests",
                json={
                    "expected_revision": 2, "requested_day": DAY, "direction": "inbound",
                    "vehicle_type": "lorry", "vehicle_format": "truck_lorry", "eta": "11:00",
                    "customer_id": "CUST-0007", "reference": "OMS-202702-002",
                    "load": {"cargo": "palletised", "pallets": 6},
                },
                headers={"Idempotency-Key": "i2"},
            )
            r2.raise_for_status()

        customers = read_customers(db)
        self.assertEqual([c["customer_id"] for c in customers], ["CUST-0007"])
        reqs = read_request_history(db)
        self.assertEqual(len(reqs), 2)
        self.assertEqual({r["customer_id"] for r in reqs}, {"CUST-0007"})
        self.assertEqual({r["reference"] for r in reqs}, {"OMS-202702-001", "OMS-202702-002"})
        workforce = read_workforce_history(db)
        self.assertEqual(len(workforce), 1)
        self.assertEqual(workforce[0]["available_workers"], 6)
