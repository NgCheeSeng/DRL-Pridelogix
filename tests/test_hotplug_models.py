"""End-to-end verification of hot-pluggable DRL staffing models, future-arrival archive guard,
and one-click online database backup/restore with cross-format HTTP 422 guardrails."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from pridelogix.backend.database import connect, initialize
from pridelogix.backend.history.schema import REPO_ROOT
from pridelogix.backend.operations import CustomerBookingRequest, submit_customer_booking
from website_deployment.web import create_app


class HotPlugAndRuntimeGuardrailTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.tmp / "schedule.db"
        initialize(self.db)
        self.now = datetime.fromisoformat("2026-12-24T10:00:00+08:00")
        self.app = create_app(self.db, daily_refresh=False, clock=lambda: self.now)

    def test_hotplug_all_four_coursework_checkpoints_with_delay_storm_sqlite(self):
        client = TestClient(self.app)

        # 1. Default built-in model matches Pridelogix-App ppo-on-13
        initial = client.get("/api/v1/system/models")
        self.assertEqual(initial.status_code, 200, initial.text)
        init_body = initial.json()
        self.assertEqual(init_body["active"]["bundle_id"], "builtin")
        self.assertEqual(init_body["active"]["short_name"], "PPO+")
        self.assertEqual(init_body["active"]["tag"], "ppo-on-13")

        # 2. Import Delay-Storm synthetic operations log
        sql_path = REPO_ROOT / "data" / "importable_sqlite" / "demo_delay_storm_24401.sqlite"
        imp = client.post(
            "/api/v1/system/import-history-upload",
            content=sql_path.read_bytes(),
            headers={"x-filename": sql_path.name},
        )
        self.assertEqual(imp.status_code, 200, imp.text)
        self.assertEqual(imp.json()["status"], "applied")

        # 3. Reject corrupt archive cleanly (HTTP 422) without disturbing active model
        bad = client.post(
            "/api/v1/system/models/upload",
            content=b"not-a-valid-zip",
            headers={"x-filename": "corrupt.zip"},
        )
        self.assertEqual(bad.status_code, 422)

        # 4. Hot-plug all 4 standalone exported coursework checkpoints (PPO+, DQN+, PPO, DQN)
        ckpt_dir = REPO_ROOT / "model" / "artifacts" / "coursework-models" / "checkpoints"
        uploaded_ids: list[str] = []
        for fname, expected_algo, expected_short in (
            ("ppo-on-15.zip", "ppo", "PPO+"),
            ("dqn-on-14.zip", "dqn", "DQN+"),
            ("ppo-off-11.zip", "ppo", "PPO"),
            ("dqn-off-15.zip", "dqn", "DQN"),
        ):
            up = client.post(
                "/api/v1/system/models/upload",
                content=(ckpt_dir / fname).read_bytes(),
                headers={"x-filename": fname},
            )
            self.assertEqual(up.status_code, 201, up.text)
            body = up.json()
            self.assertEqual(body["status"], "installed")
            self.assertTrue(body["activated"])
            self.assertEqual(body["algorithm"], expected_algo)
            self.assertEqual(body["short_name"], expected_short)
            self.assertEqual(body["contract_id"], "v4.two-phase.1")
            uploaded_ids.append(body["bundle_id"])

            out = client.get("/api/v1/outlook")
            self.assertEqual(out.status_code, 200, out.text)
            outlook = out.json()
            self.assertEqual(len(outlook["next_seven_days"]["days"]), 7)
            self.assertTrue(outlook["next_week"])
            self.assertTrue(outlook["monthly_history_24m"])
            summary = outlook["policy_prediction_summary"]
            self.assertTrue(summary["policy_active"])
            self.assertEqual(summary["policy_short_name"], expected_short)

        # 5. Removing active custom models restores built-in ppo-on-13 cleanly
        for bid in uploaded_ids:
            dl = client.delete(f"/api/v1/system/models/{bid}")
            self.assertEqual(dl.status_code, 200, dl.text)

        restored = client.get("/api/v1/system/models").json()
        self.assertEqual(restored["active"]["bundle_id"], "builtin")
        self.assertEqual(restored["active"]["tag"], "ppo-on-13")

    def test_future_arrival_archive_guard_prevents_out_of_order_error(self):
        client = TestClient(self.app)
        # Seed weekly roster so booking is admitted cleanly on Thursday 2026-12-24
        days = [
            {"weekday": i, "headcount": 6 if i < 6 else 0, "shift_start": "08:00",
             "shift_end": "16:00" if i == 5 else "18:00", "closed": i == 6}
            for i in range(7)
        ]
        self.assertEqual(client.put("/api/v1/roster/weekly", json={"days": days}).status_code, 200)

        # Create a confirmed inbound container booking on 2026-12-23 for service day 2026-12-24
        booked = submit_customer_booking(
            self.db,
            CustomerBookingRequest(
                requested_day="2026-12-24",
                vehicle_type="container",
                vehicle_format="40ft",
                cargo_type="loose",
                arrival_preference="morning",
                reference="OMS-FUTURE-GUARD-01",
                oms_declared=True,
                client_name="Synthetic Client C001",
                phone="+60123456789",
                email="ops@synthetic-c001.example",
                estimated_quantity=500,
                estimated_unit="cartons",
            ),
            "key-future-guard-book",
            datetime.fromisoformat("2026-12-23T14:00:00+08:00"),
        )
        req_id = booked["request_id"]
        booking_id = booked["booking_id"]

        # Inject a future-dated synthetic arrival row (simulating imported history extending past `now`)
        with closing(connect(self.db)) as conn, conn:
            conn.execute(
                """INSERT INTO manager_events(booking_id, event, occurred_at, written_at, payload)
                   VALUES (?, 'arrival', '2026-12-24T07:30:00+00:00', '2026-12-24T07:30:00+00:00', '{}')""",
                (booking_id,),
            )

        # Marking actual arrival at 10:00 MYT (02:00 UTC) must archive the future row instead of failing out-of-order
        day_rev = client.get("/api/v1/days/2026-12-24").json()["revision"]
        arr = client.post(
            f"/api/v1/bookings/{booking_id}/arrival-now",
            json={"expected_revision": day_rev},
            headers={"Idempotency-Key": "key-future-guard-arr"},
        )
        self.assertEqual(arr.status_code, 200, arr.text)

        with closing(sqlite3.connect(self.db)) as conn:
            revs = conn.execute(
                "SELECT kind FROM request_revisions WHERE request_id = ? AND kind = 'historical_arrival_archived'",
                (req_id,),
            ).fetchall()
        self.assertEqual(len(revs), 1)

    def test_online_backup_restore_and_cross_format_guardrails(self):
        client = TestClient(self.app)
        # 1. Create a local runtime backup
        bk = client.post("/api/v1/system/backup")
        self.assertEqual(bk.status_code, 200, bk.text)
        bk_file = Path(bk.json()["backup_path"]).name

        # 2. List & download backup
        listed = client.get("/api/v1/system/backups")
        self.assertEqual(listed.status_code, 200, listed.text)
        names = [item["filename"] for item in listed.json()["backups"]]
        self.assertIn(bk_file, names)

        dl = client.get(f"/api/v1/system/backups/{bk_file}/download")
        self.assertEqual(dl.status_code, 200)
        backup_bytes = dl.content
        self.assertTrue(backup_bytes.startswith(b"SQLite format 3\x00"))

        # 3. Cross-format guardrail A: uploading a 43-table runtime backup to Operations Log Importer returns 422
        wrong_imp = client.post(
            "/api/v1/system/import-history-upload",
            content=backup_bytes,
            headers={"x-filename": bk_file},
        )
        self.assertEqual(wrong_imp.status_code, 422, wrong_imp.text)

        # 4. Cross-format guardrail B: uploading a 17-table exchange .sqlite to Backup Restore returns 422
        exchange_path = REPO_ROOT / "database" / "templates" / "PrideLogix-operations-log-template.sqlite"
        wrong_res = client.post(
            "/api/v1/system/backups/restore-upload",
            content=exchange_path.read_bytes(),
            headers={"x-filename": exchange_path.name},
        )
        self.assertEqual(wrong_res.status_code, 422, wrong_res.text)

        # 5. Mutate DB by importing Delay-Storm log, then restore the earlier backup online
        sql_path = REPO_ROOT / "data" / "importable_sqlite" / "demo_delay_storm_24401.sqlite"
        imp = client.post(
            "/api/v1/system/import-history-upload",
            content=sql_path.read_bytes(),
            headers={"x-filename": sql_path.name},
        )
        self.assertEqual(imp.status_code, 200, imp.text)

        restored = client.post("/api/v1/system/backups/restore", json={"filename": bk_file})
        self.assertEqual(restored.status_code, 200, restored.text)
        res_body = restored.json()
        self.assertEqual(res_body["status"], "restored")
        self.assertTrue(Path(res_body["safety_backup_path"]).name.startswith("pre-restore-"))

        # Verify restored DB reverted to 0 bookings and restore-upload also works cleanly
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM bookings").fetchone()[0], 0)

        up_res = client.post(
            "/api/v1/system/backups/restore-upload",
            content=backup_bytes,
            headers={"x-filename": "uploaded-backup.sqlite"},
        )
        self.assertEqual(up_res.status_code, 200, up_res.text)
        self.assertEqual(up_res.json()["status"], "restored")


if __name__ == "__main__":
    unittest.main()
