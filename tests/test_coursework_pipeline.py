"""Contract and reproducibility tests for the expanded DRL-Pridelogix coursework pipeline."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from gymnasium.utils.env_checker import check_env

from model.staffing.coursework.sqlite_export import export_world_to_importable_sqlite
from model.staffing.coursework.worlds import generate_world_tables, load_coursework_config, load_coursework_world
from model.staffing.config import CONTRACT, ROOT
from model.staffing.data.projection import Ledger
from model.staffing.env import InboundStaffingEnv, OBS_NAMES, SCALES
from model.staffing.simulation.world import World
from pridelogix.backend.history.validator import validate_history_source
from pridelogix.backend.staffing_service import load_verified_transferred_ppo


class CourseworkPipelineTests(unittest.TestCase):
    def test_coursework_config_splits_are_disjoint(self) -> None:
        cfg = load_coursework_config()
        splits = cfg["splits"]
        self.assertEqual(len(splits["training_normal"]), 8)
        self.assertEqual(len(splits["training_delay"]), 2)
        self.assertEqual(len(splits["evaluation"]), 5)
        self.assertEqual(len(splits["delay_storm"]), 5)
        self.assertEqual(len(splits["overload_16"]), 5)
        self.assertEqual(len(splits["overload_20"]), 5)
        self.assertEqual(len(splits["compound_shock"]), 5)
        all_seeds = [s for vals in splits.values() for s in vals]
        self.assertEqual(len(all_seeds), len(set(all_seeds)), "Split seeds must be strictly disjoint")

    def test_delay_storm_generates_more_delays_than_normal(self) -> None:
        cfg = load_coursework_config()
        ds_cfg = cfg["dataset"]
        norm = generate_world_tables(99101, ds_cfg, cfg["regimes"]["normal"])
        storm = generate_world_tables(99101, ds_cfg, cfg["regimes"]["delay_storm"])
        eta_norm = sum(1 for e in norm["request_events"] if e["kind"] == "eta")
        eta_storm = sum(1 for e in storm["request_events"] if e["kind"] == "eta")
        self.assertGreater(eta_storm, eta_norm * 1.5, "Delay storm must materially increase delayed arrivals")

    def test_gymnasium_contract_and_legal_masking(self) -> None:
        ds = ROOT / "data" / "synthetic" / "coursework-v4"
        if not (ds / "bundle.json").is_file():
            self.skipTest("Coursework dataset not built yet")
        tables = load_coursework_world(ds, "training_normal", 24101)
        w = World(tables, {}, 24101, "training_normal", limit=14)
        env = InboundStaffingEnv([w], k=250_000.0, use_forecast=True)
        self.assertEqual(CONTRACT, "v4.two-phase.1")
        self.assertEqual(len(OBS_NAMES), 43)
        self.assertEqual(len(SCALES), 43)
        check_env(env, skip_render_check=True)
        obs, _ = env.reset(seed=7)
        self.assertEqual(obs.shape, (43,))
        mask = env.valid_action_mask()
        self.assertEqual(int(mask.sum()), env.limit + 1)

    def test_importable_sqlite_validation_passes(self) -> None:
        imp_dir = ROOT / "data" / "importable_sqlite"
        if not imp_dir.is_dir():
            self.skipTest("Importable SQLite directory not built yet")
        sqlites = sorted(imp_dir.glob("*.sqlite"))
        self.assertGreaterEqual(len(sqlites), 10)
        for sq in sqlites[:2]:
            report = validate_history_source(sq)
            self.assertTrue(report["valid"], f"{sq.name} failed validation: {report['errors'][:3]}")
            self.assertEqual(report["contract"], "pridelogix.history.1")

    def test_single_world_sqlite_roundtrip(self) -> None:
        cfg = load_coursework_config()
        tables = generate_world_tables(99102, cfg["dataset"], cfg["regimes"]["delay_enriched"])
        with tempfile.TemporaryDirectory() as td:
            out_path = Path(td) / "test_delay.sqlite"
            info = export_world_to_importable_sqlite(
                tables, out_path, dataset_id="unit-test-delay", seed=99102, regime="delay_enriched"
            )
            self.assertTrue(info["valid"])
            self.assertGreater(info["arrivals"], 100)
            self.assertGreater(info["crew_intervals"], 200)

    def test_frozen_app_dropin_bundle_verified(self) -> None:
        bundle = load_verified_transferred_ppo()
        self.assertEqual(bundle["contract_id"], "v4.two-phase.1")
        self.assertEqual(
            bundle["checkpoint_sha256"],
            "c1cbe43a6a1758a7ef8f7f6515ac942e477eaef4374be4713577dd84ac76dbce",
        )


if __name__ == "__main__":
    unittest.main()
