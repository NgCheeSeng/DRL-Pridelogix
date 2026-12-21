import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from pridelogix.domain import Booking, Warehouse
from website_deployment.database import LATEST_VERSION, backup, connect, initialize, replace_from, snapshot, table_names
from website_deployment.store import ScheduleStore
from website_deployment.web import create_app


DAY = "2027-01-04"
AT_OPEN = datetime.fromisoformat(f"{DAY}T07:00:00+08:00")


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def client(self, db):
        return self.enterContext(TestClient(create_app(db, daily_refresh=False, clock=lambda: AT_OPEN)))

    def snapshot(self, path):
        with closing(connect(path, readonly=True)) as connection:
            return snapshot(connection)

    def legacy(self, *, booking_id="ARCHIVED", lock_id="ARCHIVED"):
        original = self.root / "original.sqlite"
        vehicle = Booking(id=booking_id, day=DAY, vehicle="truck", direction="inbound", eta="09:00", service_minutes=60)
        site = Warehouse(locked=[{"booking_id": lock_id, "dock": "D2", "crew": "C1", "start": "09:00", "end": "10:00"}])
        with closing(sqlite3.connect(original)) as connection, connection:
            connection.executescript("""
                CREATE TABLE bookings (id TEXT PRIMARY KEY, day TEXT NOT NULL, vehicle TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE INDEX bookings_day ON bookings(day, vehicle);
                CREATE TABLE warehouse (day TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE schedules (day TEXT PRIMARY KEY, payload TEXT NOT NULL);
            """)
            connection.execute("INSERT INTO bookings VALUES (?, ?, ?, ?)", (booking_id, DAY, "truck", vehicle.model_dump_json()))
            connection.execute("INSERT INTO warehouse VALUES (?, ?)", (DAY, site.model_dump_json()))
            connection.execute("INSERT INTO schedules VALUES (?, ?)", (DAY, json.dumps(
                {"day": DAY, "policy": "astar", "assignments": [{"booking_id": booking_id}], "deferred": []}
            )))
        return original

    def migrate(self, path):
        store = ScheduleStore(path, initialize_database=False)
        initialize(path, allow_populated=True, rebuild=store.rebuild)

    def test_empty_restarts_and_manual_booking_persists(self):
        db = self.root / "empty.sqlite"
        db.touch()
        related = ("bookings", "warehouse", "schedules", "manager_days", "manager_requests",
                   "manager_claims", "manager_events", "manager_openings", "manager_audit", "manager_retries",
                   "manager_crew_plans")
        self.client(db)
        for _ in range(2):
            client = self.client(db)
            self.assertEqual(client.get("/health").json(), {"status": "ok"})
            calendar = client.get("/api/calendar", params={"date": DAY, "view": "weekly"}).json()
            self.assertEqual(len(calendar["days"]), 7)
            self.assertTrue(all(not day["assignments"] and not day["deferred"] for day in calendar["days"]))
            version, _, tables = self.snapshot(db)
            self.assertEqual(version, LATEST_VERSION)
            self.assertTrue(all(not tables[table] for table in related))
        booking = {"id": "MANUAL", "day": DAY, "vehicle": "truck", "direction": "outbound", "eta": "09:00"}
        self.assertEqual(client.post("/api/bookings", json=booking).status_code, 201)
        restarted = self.client(db)
        self.assertEqual(restarted.get(f"/api/v1/days/{DAY}").json()["bookings"][0]["booking_id"], "MANUAL")

    def test_populated_legacy_staged_migration_and_repeat(self):
        original = self.legacy()
        baseline = self.snapshot(original)
        with self.assertRaisesRegex(ValueError, "staged database migrate"):
            create_app(original, daily_refresh=False)
        self.assertEqual(self.snapshot(original), baseline)
        migrated = self.root / "migrated.sqlite"
        replace_from(original, migrated, prepare=self.migrate)
        version, _, tables = self.snapshot(migrated)
        self.assertEqual(version, LATEST_VERSION)
        self.assertEqual(tables["bookings"], baseline[2]["bookings"])
        self.assertEqual(tables["warehouse"], baseline[2]["warehouse"])
        self.assertFalse(tables["manager_events"])
        self.assertEqual(len(tables["manager_requests"]), 1)
        self.assertEqual(len(tables["manager_legacy_locks"]), 1)
        migrated_snapshot = self.snapshot(migrated)
        self.assertEqual(tables["legacy_schedule_archive"], baseline[2]["schedules"])
        self.migrate(migrated)
        self.assertEqual(self.snapshot(migrated), migrated_snapshot)
        self.assertEqual(self.snapshot(original), baseline)
        client = self.client(migrated)
        row = client.get(f"/api/v1/days/{DAY}").json()["bookings"][0]
        self.assertEqual(row["vehicle_type"], "lorry")
        self.assertEqual(row["reservation"]["crew"], "C1")
        self.assertFalse(row["events"])
        single = client.get("/api/calendar", params={"date": DAY}).json()["days"][0]
        self.assertEqual(client.get("/api/calendar", params={"date": DAY, "view": "weekly"}).json()["days"][0], single)
        planned = single["assignments"][0]
        self.assertEqual((planned["start"], planned["dock"], planned["crew"], planned["locked"]), (540, "D2", "C1", True))
        endpoint = f"/api/v1/warehouses/{DAY}/roster"
        roster = {"headcount": 6, "generate_worker_ids": True, "expected_revision": 0}
        self.assertEqual(client.put(endpoint, json=roster, headers={"Idempotency-Key": "no-map"}).status_code, 200)
        self.assertEqual(client.get("/api/v1/dispatch/recommendation", params={"date": DAY}).json()["reason_code"],
                         "hold_required")
        roster.update(expected_revision=1, legacy_crews={"C1": ["W01", "W02"]})
        self.assertEqual(client.put(endpoint, json=roster, headers={"Idempotency-Key": "mapped"}).status_code, 200)
        details = client.get(f"/api/v1/days/{DAY}").json()
        self.assertEqual(details["unresolved_legacy_locks"], [])
        self.assertEqual(details["bookings"][0]["reservation"]["worker_ids"], ["W01", "W02"])

    def test_v2_restore_migrate_and_rollback_with_crew_history(self):
        original = self.root / "populated-v2.sqlite"
        client = self.client(original)
        endpoint = f"/api/v1/warehouses/{DAY}/roster"
        client.put(endpoint, json={"headcount": 6, "generate_worker_ids": True, "expected_revision": 0},
                   headers={"Idempotency-Key": "roster"}).raise_for_status()
        client.post("/api/bookings", json={
            "id": "V2-INBOUND", "day": DAY, "direction": "inbound", "vehicle": "truck", "eta": "09:00"
        }).raise_for_status()
        with closing(connect(original)) as connection, connection:
            connection.execute("DROP TABLE manager_crew_plans")
            connection.execute("PRAGMA user_version = 2")
        initial = self.snapshot(original)
        durable = backup(original, self.root / "pre-v3.sqlite")
        target = self.root / "migrated-v3.sqlite"
        replace_from(durable, target, prepare=self.migrate)
        version, _, restored = self.snapshot(target)
        self.assertEqual(version, LATEST_VERSION)
        self.assertEqual({key: rows for key, rows in restored.items() if key != "manager_crew_plans"}, initial[2])
        first = self.snapshot(target)
        self.migrate(target)
        self.assertEqual(self.snapshot(target), first)

        clock = [datetime.fromisoformat(f"{DAY}T08:00:00+08:00")]
        app = create_app(target, daily_refresh=False, clock=lambda: clock[0])
        manager = self.enterContext(TestClient(app))
        app.state.store.capture_openings()
        original_plan = manager.get(f"/api/v1/days/{DAY}").json()["crew_plan"]["opening"]
        self.assertEqual(original_plan["rows"][0]["booking_id"], "V2-INBOUND")
        clock[0] = datetime.fromisoformat(f"{DAY}T10:00:00+08:00")
        actual = {"expected_revision": 2, "event": "arrival", "occurred_at": clock[0].isoformat()}
        result = manager.post("/api/v1/bookings/V2-INBOUND/events", json=actual,
                              headers={"Idempotency-Key": "gate"})
        result.raise_for_status()
        plan = manager.get(f"/api/v1/days/{DAY}").json()["crew_plan"]
        self.assertEqual(plan["opening"], original_plan)
        self.assertEqual(plan["latest"]["trigger"]["code"], "gate_arrival")
        for _ in range(2):
            restarted = self.client(target)
            self.assertEqual(restarted.get(f"/api/v1/days/{DAY}").json()["crew_plan"], plan)
            retry = restarted.post("/api/v1/bookings/V2-INBOUND/events", json=actual,
                                   headers={"Idempotency-Key": "gate"})
            self.assertEqual(retry.json(), result.json())
        before_rollback = self.snapshot(target)
        preserved = self.root / "before-rollback-v3.sqlite"
        replace_from(durable, target, replace_existing=True, before_replace=preserved)
        self.assertEqual(self.snapshot(preserved), before_rollback)
        self.assertEqual(self.snapshot(target), initial)

    def test_invalid_legacy_reference_rolls_back_and_unknown_version_fails(self):
        original = self.legacy(lock_id="missing")
        with self.assertRaisesRegex(ValueError, "Invalid legacy locked booking reference"):
            self.migrate(original)
        with closing(connect(original)) as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertEqual(table_names(connection), {"bookings", "warehouse", "schedules"})
            connection.execute("PRAGMA user_version=99")
        with self.assertRaisesRegex(ValueError, "Unknown SQLite schema version"):
            create_app(original, daily_refresh=False)

    def test_backup_wal_data_and_operational_rollback_round_trip(self):
        legacy = self.legacy()
        target = self.root / "working.sqlite"
        replace_from(legacy, target, prepare=self.migrate)
        client = self.client(target)
        roster = {"headcount": 6, "generate_worker_ids": True, "legacy_crews": {"C1": ["W01", "W02"]},
                  "expected_revision": 0}
        self.assertEqual(client.put(f"/api/v1/warehouses/{DAY}/roster", json=roster,
                                    headers={"Idempotency-Key": "roster"}).status_code, 200)
        booking = {"event": "arrival", "occurred_at": AT_OPEN.isoformat(), "expected_revision": 1}
        accepted = client.post("/api/v1/bookings/ARCHIVED/events", json=booking, headers={"Idempotency-Key": "gate"})
        self.assertEqual(accepted.status_code, 200)
        connection = connect(target)
        with closing(connection):
            connection.execute("PRAGMA wal_autocheckpoint=0")
            connection.execute("CREATE TABLE IF NOT EXISTS wal_probe (id TEXT PRIMARY KEY)")
            connection.execute("INSERT INTO wal_probe VALUES ('committed')")
            connection.commit()
            self.assertTrue(Path(str(target) + "-wal").is_file())
            wal_backup = backup(target, self.root / "wal.sqlite")
            self.assertEqual(self.snapshot(target), self.snapshot(wal_backup))
            connection.execute("DROP TABLE wal_probe")
            connection.commit()
        stable = backup(target, self.root / "stable.sqlite")
        baseline = self.snapshot(stable)
        self.assertEqual(self.snapshot(target), baseline)
        visible = client.get(f"/api/v1/days/{DAY}").json()
        restored = self.root / "restored.sqlite"
        replace_from(stable, restored)
        self.assertEqual(self.snapshot(restored), baseline)
        self.assertEqual(self.client(restored).get(f"/api/v1/days/{DAY}").json(), visible)
        booking["expected_revision"] = 2
        client.post("/api/v1/bookings/ARCHIVED/reservation", json={"action": "release", "reason": "Later",
                                                                  "expected_revision": 2},
                    headers={"Idempotency-Key": "release"}).raise_for_status()
        changed = self.snapshot(target)
        self.assertNotEqual(changed, baseline)
        with self.assertRaisesRegex(ValueError, "explicit replacement"):
            replace_from(stable, target)
        safety = self.root / "before-rollback.sqlite"
        replace_from(stable, target, replace_existing=True, before_replace=safety)
        self.assertEqual(self.snapshot(safety), changed)
        self.assertEqual(self.snapshot(target), baseline)
        self.assertEqual(self.client(target).get(f"/api/v1/days/{DAY}").json(), visible)

    def test_foreign_keys_and_active_writer_refuse_unverified_cutover(self):
        db = self.root / "main.sqlite"
        initialize(db)
        source = backup(db, self.root / "known.sqlite")
        with closing(connect(db)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            self.assertEqual(connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("INSERT INTO manager_workers VALUES (?,?)", (DAY, "orphan"))
            connection.execute("INSERT INTO manager_days(day) VALUES (?)", (DAY,))
            with self.assertRaisesRegex(ValueError, "checkpoint was busy"):
                replace_from(source, db, replace_existing=True, before_replace=self.root / "safety.sqlite")
            connection.rollback()
        self.assertEqual(self.snapshot(db), self.snapshot(source))
        with closing(sqlite3.connect(db)) as connection, connection:
            connection.execute("INSERT INTO manager_workers VALUES (?,?)", (DAY, "orphan"))
        with self.assertRaisesRegex(ValueError, "Invalid SQLite references"):
            create_app(db, daily_refresh=False)
