"""Verification and reproducibility tests for V4.1 scenario dataset generator (`pridelogix.scenarios.1`)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from model.staffing_v41.scenario_generator import (
    CONTRACT,
    TABLE_ORDER,
    ScenarioConfig,
    build_bundle,
    digest_obj,
    generate_stochastic_world,
    verify_bundle,
    verify_world,
)


class ScenarioGeneratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = ScenarioConfig(
            dataset_id="v41-test-20261201-20270101",
            start=date(2026, 12, 1),
            end=date(2027, 1, 1),
            tail_end=date(2027, 1, 16),
            seed=40001,
        )

    def test_same_seed_produces_identical_canonical_rows(self) -> None:
        run_a, _ = generate_stochastic_world(self.cfg)
        run_b, _ = generate_stochastic_world(self.cfg)
        self.assertEqual(digest_obj(run_a), digest_obj(run_b))
        self.assertEqual(run_a, run_b)

    def test_bundle_build_verify_and_invalid_fixture_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / self.cfg.dataset_id
            manifest = build_bundle(self.cfg, root)
            self.assertEqual(manifest["contract"], CONTRACT)
            self.assertEqual(len(manifest["worlds"]), 3)
            self.assertEqual(len(manifest["invalid_fixtures"]), 3)
            self.assertNotIn("manifest.json", manifest["files"])

            summary = verify_bundle(root)
            self.assertEqual(summary["worlds_verified"], 3)
            self.assertEqual(summary["invalid_fixtures_rejected"], 3)
            self.assertEqual(len(summary["section5_challenges_covered"]), 10)

            # Confirm Section 4 exact 18-row worked example checks
            we_checks = json.loads(
                (root / "worked_example/handoff_20260202/checks.json").read_text(encoding="utf-8")
            )["worked_example_checks"]
            self.assertEqual(we_checks["total_rows_across_9_tables"], 18)
            self.assertEqual(we_checks["public_reference_minutes"], 450)
            self.assertEqual(we_checks["r01_due_at"], "2026-02-04T18:00:00+08:00")
            self.assertEqual(we_checks["weighted_hours_commit6_absent2_reserves2"], 65.0)
            self.assertEqual(we_checks["weighted_hours_commit6_absent2_reserves3"], 100.0)
            self.assertEqual(we_checks["r02_disclosed_eta_at_0952"], 600)
            self.assertEqual(we_checks["r02_disclosed_eta_at_0955"], 620)
            self.assertFalse(we_checks["r02_gate_visible_at_1022"])
            self.assertTrue(we_checks["r02_gate_visible_at_1023"])

            # Confirm all 9 CSVs exist for every world and use LF only
            for w in manifest["worlds"]:
                for tname in TABLE_ORDER:
                    csv_path = root / w["path"] / "csv" / f"{tname}.csv"
                    self.assertTrue(csv_path.is_file(), csv_path)
                    self.assertNotIn(b"\r\n", csv_path.read_bytes())

            # Confirm every invalid fixture explicitly fails verify_world
            for inv in manifest["invalid_fixtures"]:
                with self.assertRaises(ValueError):
                    verify_world(root / inv["path"], {"scenario_id": inv["fixture_id"]})

            # Confirm manifest detects tampering
            readme = root / "README.md"
            readme.write_text(readme.read_text(encoding="utf-8") + "\ntampered\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                verify_bundle(root)

    def test_bundled_standalone_generator_reproduces_identical_digests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "bundle_a"
            second = Path(tmp) / "bundle_b"
            m1 = build_bundle(self.cfg, first)

            # Run the bundled copy inside `generator/` without repository PYTHONPATH
            cmd = [
                sys.executable,
                "-B",
                str(first / "generator/generate_scenarios.py"),
                "build",
                "--config",
                str(first / "generator/config.json"),
                "--output",
                str(second),
            ]
            res = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, res.stderr + "\n" + res.stdout)

            m2 = json.loads((second / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(
                [(w["path"], w["canonical_row_digest"], w["table_counts"]) for w in m1["worlds"]],
                [(w["path"], w["canonical_row_digest"], w["table_counts"]) for w in m2["worlds"]],
            )


if __name__ == "__main__":
    unittest.main()
