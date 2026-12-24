"""End-to-end verification of hot-pluggable DRL staffing models, Delay-Storm SQLite import, and live outlook."""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from pridelogix.backend.database import initialize
from pridelogix.backend.history.schema import REPO_ROOT
from website_deployment.web import create_app


class HotPlugModelsApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.tmp / "schedule.db"
        initialize(self.db)
        self.now = datetime.fromisoformat("2026-12-24T10:00:00+08:00")
        self.app = create_app(self.db, daily_refresh=False, clock=lambda: self.now)

    def test_hotplug_coursework_ppo_and_dqn_with_delay_storm_sqlite(self):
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

        # 3. Reject invalid/corrupt archive cleanly (HTTP 422) without disturbing active model
        bad = client.post(
            "/api/v1/system/models/upload",
            content=b"not-a-valid-zip",
            headers={"x-filename": "corrupt.zip"},
        )
        self.assertEqual(bad.status_code, 422)

        # 4. Hot-plug standalone coursework PPO+ (ppo-on-15.zip) and Double-DQN+ (dqn-on-14.zip)
        ckpt_dir = REPO_ROOT / "model" / "artifacts" / "coursework-models" / "checkpoints"
        uploaded_ids: list[str] = []
        for fname, expected_algo, expected_short in (
            ("ppo-on-15.zip", "ppo", "PPO+"),
            ("dqn-on-14.zip", "dqn", "DQN+"),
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


if __name__ == "__main__":
    unittest.main()
