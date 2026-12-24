"""Stage 6 packaging unit tests: loopback enforcement, free-port selection, single-instance lock,
known-input inference parity check, and forbidden distribution inventory auditing."""
from __future__ import annotations

import json
import socket
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from pridelogix.backend.history import create_blank_template
from pridelogix.backend.packaging.build import TEMPLATE, audit_distribution_inventory, build_release
from pridelogix.backend.packaging.launcher import (
    check_existing_instance,
    main as launcher_main,
    pick_loopback_port,
    run_known_input_inference_check,
)


class PackagingUnitTests(unittest.TestCase):
    def test_known_input_inference_check_uses_verified_ppo_and_cpsat(self):
        res = run_known_input_inference_check()
        self.assertEqual(res["checkpoint_sha256"], "c1cbe43a6a1758a7ef8f7f6515ac942e477eaef4374be4713577dd84ac76dbce")
        self.assertGreaterEqual(res["recommended_workers"], 2)
        self.assertLessEqual(res["recommended_workers"], 7)
        self.assertTrue(res["solver_feasible"])
        self.assertTrue(res["solver_verified"])

    def test_loopback_enforcement_and_occupied_port_fallback(self):
        # Non-loopback host rejected immediately with exit code 2
        self.assertEqual(launcher_main(["--host", "0.0.0.0", "--no-browser"]), 2)

        # Occupied port selects another free loopback port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            busy = int(s.getsockname()[1])
            s.listen(1)
            chosen = pick_loopback_port(busy)
            self.assertNotEqual(chosen, busy)
            self.assertGreater(chosen, 0)

    def test_stale_lockfile_ignored_and_inventory_audit_catches_forbidden_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "schedule.db"
            lock = root / "pridelogix.instance.json"
            lock.write_text(json.dumps({"port": 19999, "instance_id": "dead", "db_path": str(db)}), encoding="utf-8")
            self.assertIsNone(check_existing_instance(lock, db))

            dist = root / "dist"
            (dist / "handoff").mkdir(parents=True)
            create_blank_template(dist / TEMPLATE)
            self.assertEqual(audit_distribution_inventory(dist), [])

            with closing(sqlite3.connect(dist / TEMPLATE)) as conn, conn:
                conn.execute("INSERT INTO weekly_roster_defaults VALUES (0, 4, '08:00', '18:00', 0, '2026-01-01')")
            leaks = ["schedule.db", "private.sqlite3", "orders.db-wal", ".env.local", TEMPLATE.name]
            for filename in leaks:
                (dist / filename).write_bytes(b"bad")
            self.assertCountEqual(audit_distribution_inventory(dist), [TEMPLATE.as_posix(), *leaks])

    def test_release_publish_is_atomic_and_never_overwrites_a_previous_build(self):
        def compile_stub(stage, skip_frontend_build):
            app = stage / "PrideLogix"
            app.mkdir()
            (app / "PrideLogix.exe").write_bytes(b"test binary")
            return app

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            release = root / "PrideLogix-Windows-x64"
            with patch("pridelogix.backend.packaging.build._compile", side_effect=compile_stub):
                with patch("pridelogix.backend.packaging.build.write_third_party_licenses", side_effect=OSError):
                    with self.assertRaises(OSError):
                        build_release(root)
                self.assertFalse(release.exists())
                manifest = build_release(root)
                self.assertTrue((release / TEMPLATE).is_file())
                self.assertEqual(audit_distribution_inventory(release), [])
                with self.assertRaises(FileExistsError):
                    build_release(root)
                self.assertEqual((release / manifest["exe_path"]).read_bytes(), b"test binary")


if __name__ == "__main__":
    unittest.main()
