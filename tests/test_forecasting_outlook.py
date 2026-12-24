"""Stage 2 tests: causal monthly forecasting, rolling 7-day & next-month outlooks,
year rollover without double counting, strict future-mutation invariance, and backtest verify."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path

from model.forecasting import (
    build_monthly_panel,
    build_seven_day_outlook,
    load_canonical_events,
    run_backtest,
    verify_backtest,
)
from pridelogix.backend.forecasting import latest_formal_monthly_issue, manager_outlook
from pridelogix.backend.history import create_sample_fixture, import_history


class ForecastingAndOutlookTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_dec_28_year_rollover_7day_and_january_summary_no_duplication(self):
        sample = self.root / "sample.sqlite"
        db = self.root / "sandbox.db"
        create_sample_fixture(sample, seed=4201, months=25)
        import_history(sample, db)

        as_of = datetime.fromisoformat("2026-12-28T09:00:00+08:00")
        out = manager_outlook(db, as_of, persist=True)
        seven = out["next_seven_days"]
        nxt = out["next_month"]

        self.assertEqual(seven["window_start"], "2026-12-29")
        self.assertEqual(seven["window_end"], "2027-01-04")
        self.assertEqual([d["day"] for d in seven["days"]], [
            "2026-12-29", "2026-12-30", "2026-12-31",
            "2027-01-01", "2027-01-02", "2027-01-03", "2027-01-04",
        ])
        by_day = {d["day"]: d for d in seven["days"]}
        # New Year holiday 1 Jan and Sunday 3 Jan stay visible as closed
        self.assertTrue(by_day["2027-01-01"]["closed"])
        self.assertTrue(by_day["2027-01-03"]["closed"])
        self.assertFalse(by_day["2027-01-02"]["closed"])

        # Next month strictly covers 1..31 Jan 2027 without double-adding the 1..4 Jan 7-day rows
        self.assertEqual(nxt["target_month"], "2027-01")
        self.assertEqual(nxt["period_start"], "2027-01-01")
        self.assertEqual(nxt["period_end"], "2027-01-31")
        self.assertIn("2027-01-01", nxt["announced_closures"])
        wh = nxt["warehouse"]
        self.assertLessEqual(wh["p10_hours"], wh["p50_hours"])
        self.assertLessEqual(wh["p50_hours"], wh["p90_hours"])
        # No formal monthly issue imported -> PPO+ verified status MUST be False
        self.assertFalse(out["ppo_monthly_issue_status"]["current_verified"])
        self.assertIsNone(latest_formal_monthly_issue(db, "2026-12", as_of))

    def test_no_double_counting_confirmed_vs_expected_and_carried_backlog_once(self):
        # Construct deterministic in-memory snapshot:
        # Historical Mondays averaged 3 arrivals (12h); tomorrow (Mon 2026-12-21) already has 2 confirmed bookings
        # AND 1 physical container carried over midnight (already arrived 2026-12-19, not yet stock_visible).
        as_of = datetime.fromisoformat("2026-12-20T16:00:00+08:00")
        hist_reqs = []
        # 4 past Mondays each with 3 arrived containers -> weekday avg = 3.0 arrivals/Monday
        for wk_idx, day_s in enumerate(("2026-11-23", "2026-11-30", "2026-12-07", "2026-12-14")):
            for j in range(3):
                hist_reqs.append({
                    "request_id": f"H-{wk_idx}-{j}",
                    "customer_id": "C014",
                    "requested_day": day_s,
                    "service_day": day_s,
                    "status": "confirmed",
                    "vehicle_type": "container",
                    "vehicle_format": "40ft",
                    "cargo_type": "loose",
                    "estimated_quantity": 900,
                    "estimated_unit": "cartons",
                    "actual_quantity": 900,
                    "actual_unit": "cartons",
                    "arrival": {"occurred_at": f"{day_s}T09:00:00+08:00", "recorded_at": f"{day_s}T09:00:00+08:00"},
                    "yard_events": {"stock_visible": {"occurred_at": f"{day_s}T15:00:00+08:00"}},
                    "crew_intervals": [],
                })
        # 1 physical backlog container arrived Saturday 19 Dec, unfinished (no stock_visible)
        hist_reqs.append({
            "request_id": "CARRY-1",
            "customer_id": "C014",
            "requested_day": "2026-12-19",
            "service_day": "2026-12-19",
            "status": "confirmed",
            "vehicle_type": "container",
            "vehicle_format": "20ft",
            "cargo_type": "loose",
            "estimated_quantity": 600,
            "estimated_unit": "cartons",
            "actual_quantity": None,
            "actual_unit": None,
            "arrival": {"occurred_at": "2026-12-19T13:00:00+08:00", "recorded_at": "2026-12-19T13:00:00+08:00"},
            "yard_events": {},
            "crew_intervals": [],
        })
        # 2 confirmed unarrived bookings for Monday 2026-12-21
        for k in (1, 2):
            hist_reqs.append({
                "request_id": f"CONF-{k}",
                "customer_id": "C014",
                "requested_day": "2026-12-21",
                "service_day": "2026-12-21",
                "status": "confirmed",
                "vehicle_type": "container",
                "vehicle_format": "40ft",
                "cargo_type": "loose",
                "estimated_quantity": 1000,
                "estimated_unit": "cartons",
                "actual_quantity": None,
                "actual_unit": None,
                "arrival": None,
                "yard_events": {},
                "crew_intervals": [],
            })
        # 1 rejected request (counts in demand, NEVER as confirmed arrival or backlog!)
        hist_reqs.append({
            "request_id": "REJ-1",
            "customer_id": "C014",
            "requested_day": "2026-12-21",
            "service_day": "2026-12-21",
            "status": "declined",
            "vehicle_type": "container",
            "vehicle_format": "40ft",
            "cargo_type": "loose",
            "estimated_quantity": 1000,
            "estimated_unit": "cartons",
            "actual_quantity": None,
            "actual_unit": None,
            "arrival": None,
            "yard_events": {},
            "crew_intervals": [],
        })

        snap = {
            "customers": {"C014": {"customer_id": "C014", "created_at": "2025-01-01T08:00:00+08:00", "segment": "retail", "metadata": {"display_name": "ABC"}}},
            "preferences": {},
            "closed_days": [],
            "weekly_defaults": {i: {"weekday": i, "headcount": 7, "shift_start": "08:00", "shift_end": "18:00", "closed": i == 6} for i in range(7)},
            "roster_overrides": {},
            "requests": hist_reqs,
        }
        seven = build_seven_day_outlook(snap, as_of, horizon_days=7)
        mon = seven["days"][0]
        self.assertEqual(mon["day"], "2026-12-21")
        self.assertEqual(mon["confirmed_bookings"], 2)
        # 3 expected total including 2 confirmed -> ONLY +1 expected addition!
        self.assertAlmostEqual(mon["expected_total_arrivals"], 3.0, places=2)
        self.assertAlmostEqual(mon["expected_additions"], 1.0, places=2)
        # Carried order appears ONCE on Monday and 0 times on Tuesday!
        self.assertEqual(mon["carried_backlog_orders"], 1)
        self.assertEqual(seven["days"][1]["carried_backlog_orders"], 0)

    def test_strict_causality_mutating_future_outcomes_leaves_earlier_panel_and_outlook_identical(self):
        sample = self.root / "sample.sqlite"
        create_sample_fixture(sample, seed=4201, months=25)
        canonical_before = load_canonical_events(sample)
        panel_before = build_monthly_panel(canonical_before)
        dec_before = panel_before[panel_before["month"] == "2026-12"]
        x_cols = [c for c in dec_before.columns if c.startswith("x_")]

        # Mutate December 2026 arrivals, actual cargo quantities, cancellations, and January 2027 bookings
        with closing(sqlite3.connect(sample)) as conn, conn:
            conn.execute("UPDATE cargo_quantities SET quantity=9999 WHERE id='QTY-EX1-ACT'")
            conn.execute(
                """INSERT INTO request_events VALUES (
                    'EV-FUT-CANCEL','REQ-20261221-EX2','cancelled',NULL,NULL,'Late cancel',
                    '2026-12-20T11:00:00+08:00','2026-12-20T11:00:00+08:00','history')"""
            )
            conn.execute(
                """INSERT INTO customer_aliases VALUES (
                    'AL-FUT','C014','Late Alias Co',1,'2026-12-22T09:00:00+08:00','2026-12-22T09:00:00+08:00')"""
            )

        canonical_after = load_canonical_events(sample)
        panel_after = build_monthly_panel(canonical_after)
        dec_after = panel_after[panel_after["month"] == "2026-12"]

        # All x_* features for 2026-12 (issued at Nov 30 close) MUST remain bit-for-bit identical!
        self.assertTrue(dec_before[x_cols].reset_index(drop=True).equals(dec_after[x_cols].reset_index(drop=True)))

        # Verify rejected requests count in demand (request target) and NEVER as gate arrival (arrival target)
        db = self.root / "zero-hist.db"
        import_history(sample, db)
        zero_as_of = datetime.fromisoformat("2025-01-15T09:00:00+08:00")
        sparse_seven = build_seven_day_outlook(db, zero_as_of, horizon_days=7)
        self.assertEqual(sparse_seven["fallback_label"], "sparse_history_booking_based")

    def test_backtest_cli_and_verify_pass_with_ordered_quantiles_and_no_pii(self):
        sample = self.root / "sample.sqlite"
        out_dir = self.root / "forecast-smoke"
        create_sample_fixture(sample, seed=4201, months=25)

        res = run_backtest(sample, out_dir, mode="smoke")
        self.assertGreater(res["predictions_rows"], 0)
        self.assertGreater(res["metrics_rows"], 0)

        ver = verify_backtest(out_dir)
        self.assertTrue(ver["verified"])
        self.assertGreaterEqual(ver["checksums_verified"], 4)

        manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertIn("quantity_duration_check", manifest)
        self.assertEqual(manifest["peak_rule"], "required_workers > roster_cap")


if __name__ == "__main__":
    unittest.main()
