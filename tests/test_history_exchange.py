"""Database schema evolution (v6->v7), blank exchange template, validator, atomic idempotent
importer, path safeguards, causal read model, and customer identity tests."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from alembic import command
from alembic.config import Config

from pridelogix.backend.database import LATEST_VERSION, backup, connect, engine, initialize, replace_from, snapshot
from pridelogix.backend.history import (
    HISTORY_CONTRACT,
    create_blank_template,
    create_sample_fixture,
    import_history,
    normalize_company_name,
    snapshot_as_of,
    validate_history_source,
)
from pridelogix.backend.history.schema import REPO_ROOT, TEMPLATE_TABLES
from website_deployment.database import BASE_SCHEMA, CREW_PLAN_SCHEMA, MANAGER_SCHEMA, upgrade_v5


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

    def test_fixture_validates_imports_twice_idempotently_and_excludes_outbound(self):
        sample = self.root / "sample.sqlite"
        report_file = self.root / "validation.json"
        db = self.root / "sandbox.db"

        create_sample_fixture(sample, seed=4201, months=25)
        report = validate_history_source(sample, report_path=report_file)
        self.assertTrue(report["valid"], report["errors"])
        self.assertTrue(report["coverage"]["full_25_month_complete"])
        self.assertEqual(report["totals"]["requests_outbound_flagged"], 1)
        self.assertIn("REQ-OUTBOUND-01", report["flagged_outbound_ids"])
        self.assertGreaterEqual(report["totals"]["open_tails"], 1)
        self.assertTrue(report_file.is_file())

        first = import_history(sample, db)
        self.assertEqual(first["status"], "applied")
        self.assertFalse(first["noop"])
        self.assertEqual(first["summary"]["counts"]["outbound_skipped"], 1)

        with closing(connect(db, readonly=True)) as conn:
            snap_after_first = snapshot(conn)
            self.assertIsNone(
                conn.execute("SELECT id FROM manager_requests WHERE id='REQ-OUTBOUND-01'").fetchone()
            )
            self.assertIsNotNone(
                conn.execute("SELECT id FROM manager_requests WHERE id='REQ-20261221-EX1'").fetchone()
            )

        second = import_history(sample, db)
        self.assertEqual(second["change_version"], first["change_version"])
        self.assertEqual(second["status"], "already_imported")
        self.assertTrue(second["noop"])
        with closing(connect(db, readonly=True)) as conn:
            self.assertEqual(snapshot(conn), snap_after_first)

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

        db = self.root / "target.db"
        with self.assertRaises(ValueError):
            import_history(bad, db)

    def test_mid_import_failure_rolls_back_cleanly_and_conflicts_refuse_overwrite(self):
        sample = self.root / "sample.sqlite"
        db = self.root / "target.db"
        create_sample_fixture(sample, seed=4201, months=2)
        initialize(db)
        with closing(connect(db, readonly=True)) as conn:
            before = snapshot(conn)

        with closing(connect(db)) as conn, conn:
            conn.execute("""CREATE TRIGGER reject_notification BEFORE INSERT ON runtime_state
                            WHEN NEW.key='change_version'
                            BEGIN SELECT RAISE(ABORT, 'blocked change notification'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "blocked change notification"):
            import_history(sample, db)
        with closing(connect(db)) as conn, conn:
            conn.execute("DROP TRIGGER reject_notification")

        with closing(connect(db, readonly=True)) as conn:
            self.assertEqual(snapshot(conn), before)

        import_history(sample, db)
        mutated = self.root / "mutated.sqlite"
        create_sample_fixture(mutated, seed=4201, months=2)
        with closing(sqlite3.connect(mutated)) as conn, conn:
            conn.execute("UPDATE metadata SET value='conflict-dataset' WHERE key='dataset_id'")
            conn.execute("UPDATE requests SET estimated_quantity=1250 WHERE id='REQ-20261221-EX1'")
        with self.assertRaisesRegex(ValueError, "Conflicting request ID"):
            import_history(mutated, db)

    def test_path_safeguards_block_self_template_backup_and_protected_destinations(self):
        sample = self.root / "sample.sqlite"
        create_sample_fixture(sample, seed=4201, months=1)
        original = sample.read_bytes()
        with self.assertRaises(FileExistsError):
            create_sample_fixture(sample, seed=4202, months=1)
        self.assertEqual(sample.read_bytes(), original)

        with self.assertRaisesRegex(ValueError, "same file"):
            import_history(sample, sample)
        with self.assertRaisesRegex(ValueError, "template or backup"):
            import_history(sample, self.root / "PrideLogix-history-template.sqlite")
        with self.assertRaisesRegex(ValueError, "template or backup"):
            import_history(sample, self.root / "schedule-backup.sqlite")
        with self.assertRaisesRegex(ValueError, "protected path"):
            import_history(sample, REPO_ROOT / "model" / "artifacts" / "test.db")
        with self.assertRaisesRegex(ValueError, "protected path"):
            import_history(sample, REPO_ROOT / "database" / "backups" / "test.db")
        with self.assertRaisesRegex(ValueError, "operational"):
            create_blank_template(REPO_ROOT / "database" / "schedule.db")
        active = self.root / "active.db"
        with patch.dict(os.environ, {"PRIDELOGIX_DB": str(active)}):
            with self.assertRaisesRegex(ValueError, "PRIDELOGIX_DB"):
                create_blank_template(active)

    def test_populated_v6_fixture_upgrades_to_v7_restarts_and_restores(self):
        v6_db = self.root / "populated-v6.sqlite"
        with closing(connect(v6_db)) as conn:
            with conn:
                for stmt in BASE_SCHEMA:
                    conn.execute(stmt)
                for stmt in MANAGER_SCHEMA:
                    conn.execute(stmt)
                conn.execute(CREW_PLAN_SCHEMA)
                upgrade_v5(conn)
                conn.execute("PRAGMA user_version = 5")
        with engine(v6_db).connect() as sql:
            with sql.begin():
                cfg = Config()
                cfg.set_main_option(
                    "script_location",
                    str(REPO_ROOT / "pridelogix" / "backend" / "migrations"),
                )
                cfg.attributes["connection"] = sql
                command.stamp(cfg, "v5")
                command.upgrade(cfg, "v6")
                sql.exec_driver_sql("INSERT INTO manager_days(day) VALUES ('2026-12-21')")
                sql.exec_driver_sql(
                    "INSERT INTO customers(id, created_at, segment, metadata) VALUES ('C014', '2025-01-01T00:00:00+00:00', 'retail', '{}')"
                )
        with closing(connect(v6_db, readonly=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 6)
            self.assertEqual(conn.execute("SELECT version_num FROM alembic_version").fetchone()[0], "v6")
            v6_snap = snapshot(conn)

        v6_backup = backup(v6_db, self.root / "pre-v7-backup.sqlite")

        initialize(v6_db, allow_populated=True)
        initialize(v6_db, allow_populated=True)
        initialize(v6_db, allow_populated=True)

        with closing(connect(v6_db, readonly=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], LATEST_VERSION)
            self.assertEqual(conn.execute("SELECT version_num FROM alembic_version").fetchone()[0], "v7")
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(conn.execute("SELECT id FROM customers").fetchall(), [("C014",)])

        restored = self.root / "restored-v6.sqlite"
        replace_from(v6_backup, restored)
        with closing(connect(restored, readonly=True)) as conn:
            self.assertEqual(snapshot(conn), v6_snap)

    def test_future_confirmation_cannot_leak_from_imported_final_status(self):
        sample, db = self.root / "history.sqlite", self.root / "operations.db"
        create_sample_fixture(sample, seed=4201, months=2)
        import_history(sample, db)
        rid = "REQ-20261221-EX1"
        with closing(connect(db)) as conn, conn:
            conn.execute("UPDATE manager_request_outcomes SET recorded_at=? WHERE request_id=?",
                         ("2026-12-20T09:00:00+08:00", rid))
        early = snapshot_as_of(db, datetime.fromisoformat("2026-12-20T08:59:00+08:00"))
        later = snapshot_as_of(db, datetime.fromisoformat("2026-12-20T09:00:00+08:00"))
        before = next(r for r in early["requests"] if r["request_id"] == rid)
        after = next(r for r in later["requests"] if r["request_id"] == rid)
        self.assertEqual(before["status"], "pending")
        self.assertIsNone(before["booking_id"])
        self.assertEqual(after["status"], "confirmed")

    def test_causal_time_visibility_0800_vs_0812_vs_1200_and_future_mutation_invariance(self):
        sample = self.root / "sample.sqlite"
        db = self.root / "causal.db"
        create_sample_fixture(sample, seed=4201, months=2)
        import_history(sample, db)

        t_0800 = datetime.fromisoformat("2026-12-21T08:00:00+08:00")
        t_0815 = datetime.fromisoformat("2026-12-21T08:15:00+08:00")
        t_1205 = datetime.fromisoformat("2026-12-21T12:05:00+08:00")

        snap_0800 = snapshot_as_of(db, t_0800)
        ex1_0800 = next(r for r in snap_0800["requests"] if r["request_id"] == "REQ-20261221-EX1")
        self.assertEqual(ex1_0800["estimated_quantity"], 1200)
        self.assertEqual(ex1_0800["estimated_unit"], "cartons")
        self.assertIsNone(ex1_0800["actual_quantity"])
        self.assertFalse(any(a["id"] == "ATT-20261221-ABS" for a in snap_0800["attendance"]))

        snap_0815 = snapshot_as_of(db, t_0815)
        self.assertTrue(any(a["id"] == "ATT-20261221-ABS" for a in snap_0815["attendance"]))
        ex1_0815 = next(r for r in snap_0815["requests"] if r["request_id"] == "REQ-20261221-EX1")
        self.assertIsNone(ex1_0815["actual_quantity"])

        snap_1205 = snapshot_as_of(db, t_1205)
        ex1_1205 = next(r for r in snap_1205["requests"] if r["request_id"] == "REQ-20261221-EX1")
        self.assertEqual(ex1_1205["estimated_quantity"], 1200)
        self.assertEqual(ex1_1205["actual_quantity"], 1350)
        self.assertEqual(ex1_1205["actual_unit"], "cartons")

        with closing(connect(db)) as conn, conn:
            conn.execute("UPDATE cargo_quantities SET quantity=1499 WHERE id='QTY-EX1-ACT'")
            conn.execute(
                """UPDATE customer_match_reviews
                   SET status='linked', resolved_customer_id='C021', reviewed_at='2026-12-21T15:00:00+00:00'
                   WHERE request_id='REQ-20261221-AMB'"""
            )

        self.assertEqual(snapshot_as_of(db, t_0800), snap_0800)

        t_after_review = datetime.fromisoformat("2026-12-22T00:00:00+08:00")
        snap_after = snapshot_as_of(db, t_after_review)
        amb_before = next(r for r in snap_0800["requests"] if r["request_id"] == "REQ-20261221-AMB")
        amb_after = next(r for r in snap_after["requests"] if r["request_id"] == "REQ-20261221-AMB")
        self.assertIsNone(amb_before["customer_id"])
        self.assertEqual(amb_after["customer_id"], "C021")
        self.assertEqual(normalize_company_name("ABC Trading Sdn. Bhd."), "abc trading sdn bhd")


if __name__ == "__main__":
    unittest.main()
