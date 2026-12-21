"""Tests for V4.1 scenario bundle validation and sandbox pilot import."""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from model.staffing_v41.scenario_generator import ScenarioConfig, build_bundle
from model.staffing_v41.scenarios import import_scenario, validate_bundle
from website_deployment.web import create_app


class ScenarioImporterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bundle = self.tmp / "v41-test-bundle"
        cfg = ScenarioConfig(
            dataset_id="v41-test-bundle",
            start=date(2026, 12, 1),
            end=date(2027, 1, 1),
            tail_end=date(2027, 1, 16),
            seed=40001,
        )
        build_bundle(cfg, self.bundle)

    def test_refuses_operational_and_source_paths(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        with self.assertRaises(ValueError):
            import_scenario(self.bundle, "dev_40001", repo_root / "data/operational/schedule.db")
        with self.assertRaises(ValueError):
            import_scenario(self.bundle, "dev_40001", self.bundle / "development/dev_40001/warehouse.db")

    def test_import_dev_world_and_verify_manager_api(self) -> None:
        pilot_dir = self.tmp / "pilot"
        target_db = pilot_dir / "schedule.db"
        advice_dir = pilot_dir / "advice"
        as_of = datetime.fromisoformat("2026-12-21T21:30:00+08:00")

        summary = import_scenario(
            self.bundle,
            "dev_40001",
            target_db,
            advice_dir=advice_dir,
            as_of=as_of,
        )
        stats = summary["stats"]
        self.assertEqual(stats["customers_imported"], 36)
        self.assertEqual(stats["rosters_configured"], 39)
        self.assertEqual(stats["requests_imported"], 75)
        self.assertGreater(stats["arrivals_recorded"], 30)
        self.assertGreater(stats["arrivals_future_after_cutoff"], 0)
        self.assertEqual(len(summary["published_forecasts"]), 1)
        self.assertEqual(summary["published_forecasts"][0]["month"], "2026-12")

        # Refuses re-importing into now-populated DB
        with self.assertRaises(ValueError):
            import_scenario(self.bundle, "dev_40001", target_db, allow_existing_empty=True)

        # Serve the imported DB with FastAPI TestClient and verify key API views
        with patch.dict(
            os.environ,
            PRIDELOGIX_ADVICE=str(advice_dir),
            PRIDELOGIX_SIMULATION_RULES=summary["simulation_rules_file"],
        ):
            with TestClient(create_app(target_db, daily_refresh=False, clock=lambda: as_of)) as client:
                cal = client.get("/api/calendar?date=2026-12-21&view=weekly")
                self.assertEqual(cal.status_code, 200, cal.text)
                self.assertEqual(len(cal.json()["days"]), 7)

                day = client.get("/api/v1/days/2026-12-21")
                self.assertEqual(day.status_code, 200, day.text)
                self.assertEqual(day.json()["roster"]["status"], "configured")

                staff = client.get("/api/v1/warehouses/2026-12-22/staffing-decisions?phase=COMMIT")
                self.assertEqual(staff.status_code, 200, staff.text)
                self.assertIn(staff.json()["policy"], ("PPO+", "booking-only"))
                self.assertEqual(staff.json()["forecast"]["status"], "available")

    def test_validate_bundle_passes(self) -> None:
        result = validate_bundle(self.bundle)
        self.assertEqual(result["worlds_verified"], 3)


if __name__ == "__main__":
    unittest.main()
