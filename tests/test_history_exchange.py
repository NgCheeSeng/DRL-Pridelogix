"""Validation and generation tests for the offline history exchange."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from pridelogix.history import (
    HISTORY_CONTRACT, create_blank_template, create_sample_fixture, validate_history_source,
)
from pridelogix.history.schema import REPO_ROOT, TEMPLATE_TABLES


class HistoryExchangeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_blank_template_has_documented_schema_and_zero_operational_rows(self):
        tpl = self.root / "PrideLogix-history-template.sqlite"
        info = create_blank_template(tpl)
        self.assertEqual(info["contract"], HISTORY_CONTRACT)
        self.assertEqual(info["operational_rows"], 0)
        self.assertEqual(len(info["sha256"]), 64)

        report = validate_history_source(tpl)
        self.assertTrue(report["valid"], report["errors"])
        self.assertEqual(report["totals"]["requests_total"], 0)
        self.assertEqual(report["totals"]["customers"], 0)
        self.assertFalse(report["coverage"]["full_25_month_complete"])

        with closing(sqlite3.connect(tpl)) as conn:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            self.assertEqual(tables, set(TEMPLATE_TABLES))
            for t in TEMPLATE_TABLES:
                if t == "metadata":
                    continue
                self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0], 0)

    def test_fixture_validates_and_flags_outbound(self):
        sample = self.root / "sample.sqlite"
        report_file = self.root / "validation.json"

        create_sample_fixture(sample, seed=4201, months=25)
        report = validate_history_source(sample, report_path=report_file)
        self.assertTrue(report["valid"], report["errors"])
        self.assertTrue(report["coverage"]["full_25_month_complete"])
        self.assertEqual(report["totals"]["requests_outbound_flagged"], 1)
        self.assertIn("REQ-OUTBOUND-01", report["flagged_outbound_ids"])
        self.assertGreaterEqual(report["totals"]["open_tails"], 1)
        self.assertTrue(report_file.is_file())

    def test_validator_rejects_bad_fk_units_chronology_worker_and_bay_overlap(self):
        bad = self.root / "bad.sqlite"
        create_sample_fixture(bad, seed=4202, months=2)

        with closing(sqlite3.connect(bad)) as conn:
            conn.execute("PRAGMA foreign_keys = OFF")
            with conn:
                conn.execute(
                    """INSERT INTO requests VALUES (
                        'REQ-BAD-FK','BK-BAD-FK','NO-SUCH-CUST','Ghost','OMS-FK',1,'inbound',
                        '2025-01-10T09:00:00+08:00','2025-01-12',540,'morning','container','40ft','loose',
                        5,'no',0,0,500,'cartons','2025-01-10T09:00:00+08:00','history')"""
                )
                conn.execute(
                    """INSERT INTO requests VALUES (
                        'REQ-BAD-UNIT','BK-BAD-UNIT','C014','ABC Trading Sdn Bhd','OMS-U',1,'inbound',
                        '2025-01-10T09:00:00+08:00','2025-01-12',600,'morning','container','40ft','loose',
                        5,'no',0,0,10,'pallets','2025-01-10T09:00:00+08:00','history')"""
                )
                conn.execute(
                    """INSERT INTO yard_outcomes VALUES (
                        'OUT-BAD-SEQ','REQ-BAD-UNIT','BK-BAD-UNIT','stock_visible',
                        '2025-01-12T10:00:00+08:00','2025-01-12T10:00:00+08:00',NULL,NULL,'history')"""
                )
                conn.execute(
                    """INSERT INTO crew_intervals VALUES (
                        'IV-OVERLAP-1','REQ-20261221-EX2','BK-20261221-EX2','2026-12-21','unloading',
                        '["W01","W02"]','D1','2026-12-21T09:00:00+08:00','2026-12-21T10:00:00+08:00',
                        'bad_overlap','2026-12-21T09:00:00+08:00','2026-12-21T10:00:00+08:00','history')"""
                )

        report = validate_history_source(bad)
        self.assertFalse(report["valid"])
        codes = {e["code"] for e in report["errors"]}
        self.assertIn("foreign_key_violation", codes)
        self.assertIn("unknown_customer", codes)
        self.assertIn("contradictory_unit", codes)
        self.assertIn("impossible_stage_order", codes)
        self.assertIn("overlapping_unload", codes)
        self.assertIn("duplicate_worker_allocation", codes)
        self.assertTrue(all(e["record_id"] for e in report["errors"]))

    def test_generator_preserves_existing_files_and_protected_destinations(self):
        sample = self.root / "sample.sqlite"
        create_sample_fixture(sample, seed=4201, months=1)
        original = sample.read_bytes()
        with self.assertRaises(FileExistsError):
            create_sample_fixture(sample, seed=4202, months=1)
        self.assertEqual(sample.read_bytes(), original)

        for directory in (REPO_ROOT / "model" / "artifacts", REPO_ROOT / "database" / "backups"):
            with self.assertRaisesRegex(ValueError, "protected path"):
                create_blank_template(directory / "test-template.sqlite")

        with self.assertRaisesRegex(ValueError, "operational"):
            create_blank_template(REPO_ROOT / "database" / "schedule.db")
        active = self.root / "active.db"
        with patch.dict(os.environ, {"PRIDELOGIX_DB": str(active)}):
            with self.assertRaisesRegex(ValueError, "PRIDELOGIX_DB"):
                create_blank_template(active)


if __name__ == "__main__":
    unittest.main()
