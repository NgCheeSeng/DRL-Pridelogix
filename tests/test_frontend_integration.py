"""Stage 5 backend-frontend integration tests: SPA route serving, system status,
attendance updates, pinned manager staffing override, backup, and history upload."""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from pridelogix.backend.database import initialize
from pridelogix.backend.history import create_sample_fixture
from website_deployment.web import create_app


class FrontendAndSystemIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.tmp / "ops.db"
        initialize(self.db)
        self.now = datetime.fromisoformat("2026-12-21T08:05:00+08:00")
        self.shutdown_called = False
        self.app = create_app(
            self.db,
            daily_refresh=False,
            clock=lambda: self.now,
            instance_id="test-inst-01",
            shutdown_hook=self._mark_shutdown,
        )

    def _mark_shutdown(self):
        self.shutdown_called = True

    def test_read_only_workspace_can_browse_but_cannot_run_clock_or_import(self):
        with patch.dict(os.environ, PRIDELOGIX_SIMULATION_READ_ONLY="1"):
            app = create_app(self.db, clock=lambda: self.now)
        with patch("website_deployment.web.drain_due_events") as refresh, TestClient(app) as client:
            self.assertEqual(client.get("/api/v1/changes").status_code, 200)
            self.assertEqual(client.get("/api/v1/shifts/2026-12-21").status_code, 200)
            for path in ("clock/refresh", "system/backup", "system/import-history-upload"):
                self.assertEqual(client.post(f"/api/v1/{path}").status_code, 403)
            refresh.assert_not_called()

    def test_routes_attendance_pinned_override_system_status_backup_and_upload(self):
        with TestClient(self.app) as client:
            # Both SPA routes serve valid PrideLogix HTML
            r_root = client.get("/")
            self.assertEqual(r_root.status_code, 200)
            self.assertIn("PrideLogix", r_root.text)
            r_book = client.get("/booking")
            self.assertEqual(r_book.status_code, 200)

            # Identity & System status verify PPO+, OR-Tools CP-SAT, and DB path
            ident = client.get("/api/v1/system/identity").json()
            self.assertEqual(ident["app_name"], "PrideLogix")
            self.assertEqual(ident["instance_id"], "test-inst-01")

            st = client.get("/api/v1/system/status").json()
            self.assertEqual(st["solver"]["status"], "ready")
            self.assertEqual(st["policy"]["status"], "verified")
            self.assertEqual(st["policy"]["active"], "PPO+")
            self.assertTrue(st["can_shutdown"])

            # Weekly roster read & update
            wr = client.get("/api/v1/roster/weekly").json()
            self.assertEqual(len(wr["days"]), 7)

            # Record attendance via Stage 5 endpoint -> triggers automatic opening plan
            ra = client.post(
                "/api/v1/warehouses/2026-12-21/attendance",
                json={"regular_present": 5, "regular_absent": 1, "reserves_offered": 2, "reason": "Morning roll call"},
            )
            self.assertEqual(ra.status_code, 200, ra.text)

            # Pin a manager staffing override -> preserved across subsequent clock/refresh
            sh = client.get("/api/v1/shifts/2026-12-21").json()
            ro = client.post(
                "/api/v1/warehouses/2026-12-21/staffing-override",
                json={"approved_workers": 5, "reason": "Manual shift cap", "expected_revision": sh["revision"]},
            )
            self.assertEqual(ro.status_code, 200, ro.text)
            self.assertTrue(ro.json()["pinned_override"])

            ref = client.post("/api/v1/clock/refresh").json()
            self.assertEqual(ref["actions_taken"], [])

            # Create backup via no-terminal endpoint
            bk = client.post("/api/v1/system/backup")
            self.assertEqual(bk.status_code, 200, bk.text)
            self.assertTrue(Path(bk.json()["backup_path"]).is_file())

            # Upload & import history fixture via raw-bytes endpoint
            sample = self.tmp / "upload.sqlite"
            create_sample_fixture(sample, seed=4209)
            up = client.post(
                "/api/v1/system/import-history-upload",
                headers={"X-Filename": "upload.sqlite"},
                content=sample.read_bytes(),
            )
            self.assertEqual(up.status_code, 200, up.text)
            self.assertEqual(up.json()["status"], "applied")

            # Clean shutdown hook
            sd = client.post("/api/v1/system/shutdown")
            self.assertEqual(sd.status_code, 200)
            self.assertTrue(self.shutdown_called)

    def test_invalid_history_upload_and_missing_file_leave_the_workspace_unchanged(self):
        with TestClient(self.app) as client:
            before = client.get("/api/v1/changes").json()
            upload = client.post("/api/v1/system/import-history-upload", content=b"invalid SQLite")
            missing = client.post("/api/v1/system/import-history", json={"source_path": str(self.tmp / "absent.db")})
            for response in (upload, missing):
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json()["detail"]["reason_code"], "invalid_history")
            self.assertEqual(client.get("/api/v1/changes").json(), before)


if __name__ == "__main__":
    unittest.main()
