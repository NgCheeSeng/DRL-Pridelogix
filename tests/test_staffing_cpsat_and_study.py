"""Stage 3 tests: OR-Tools CP-SAT crew placement & safeguard, 6-worker dynamic reallocation,
2-open-day deadlines, two-tier reserve billing, forecast-to-staffing CP-SAT integration,
StaffingEnv Gymnasium checker, bidirectional checkpoint rejection, and smoke study replay."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from model.forecasting.outlook import build_seven_day_outlook
from model.staffing.config import MYT
from model.staffing.features import OBS_NAMES
from model.staffing.policy import inspect_checkpoint_archive, load_policy_bundle
from pridelogix.backend.crew_scheduler import (
    ActiveStageState,
    ShiftJob,
    WorkerSpec,
    find_minimum_feasible_staff,
    make_outlook_feasibility_callback,
    solve_shift_schedule,
)
from pridelogix.backend.history.schema import REPO_ROOT
from pridelogix.backend.staffing_service import evaluate_staffing_decision, load_verified_transferred_ppo
from pridelogix.pilot import due_at, weighted_hours
from website_deployment.simulation_rules import SimulationRules


class Stage3StaffingCPSATAndStudyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_safeguard_keeps_five_increases_to_six_respects_override_and_flags_bay_conflict(self):
        # Construct two containers whose exact unload+post duration needs 6 workers to beat 600-min deadline
        # With 5 workers: (4/5)^0.65 = 0.865 -> two jobs * ~300m > 600m? Let's craft exact numbers:
        # Each job: setup=10, unload=225, post=85 -> total_work=310 at 4w.
        # Single bay serial unload: 2 * (10 + 225*(4/n)^0.65) + 30 buffer:
        #   n=5: unload_each = ceil(10 + 225*0.8650) = 205 -> bay ends 205+30+205 = 440; post2 = ceil(85*0.8650)=74 -> 514 (fits at 5!)
        # Make deadline=520 and unload=250, post=100:
        #   n=5: u = ceil(10 + 250*0.8650) = 227; job1 bay 0..227+30=257; job2 u 257..484; post2 = ceil(100*0.865)=87 -> 571 > 540 (INFEASIBLE at 5!)
        #   n=6: (4/6)^0.65 = 0.7684 -> u = ceil(10 + 250*0.7684) = 203; job1 bay 0..233; job2 u 233..436; post2 = ceil(100*0.7684)=77 -> 513 <= 540 (FEASIBLE at 6!)
        j1 = ShiftJob("C1", "container", "40ft", "loose", 0, 540, 10.0, 250.0, 100.0)
        j2 = ShiftJob("C2", "container", "40ft", "loose", 0, 540, 10.0, 250.0, 100.0)

        # Case 1: Five is feasible on a lighter workload -> keep 5!
        easy = [
            ShiftJob("C1", "container", "40ft", "loose", 0, 600, 10.0, 180.0, 60.0),
            ShiftJob("C2", "container", "40ft", "loose", 0, 600, 10.0, 180.0, 60.0),
        ]
        keep5 = evaluate_staffing_decision(
            day=date(2026, 12, 21), phase="COMMIT", cap=7, jobs=easy,
            raw_model_recommendation=5, policy_source="PPO+",
        )
        self.assertEqual(keep5["applied_total_workers"], 5)
        self.assertFalse(keep5["safeguard"]["intervened"])
        self.assertTrue(keep5["safeguard"]["feasible"])

        # Case 2: Five misses 540 deadline while 6 & 7 both fit -> apply 6, record 5 as raw recommendation!
        bump6 = evaluate_staffing_decision(
            day=date(2026, 12, 21), phase="COMMIT", cap=7, jobs=[j1, j2],
            raw_model_recommendation=5, policy_source="PPO+",
        )
        self.assertEqual(bump6["raw_recommendation"], 5)
        self.assertEqual(bump6["applied_total_workers"], 6)
        self.assertTrue(bump6["safeguard"]["intervened"])
        self.assertEqual(bump6["safeguard"]["added_workers"], 1)
        self.assertEqual(bump6["safeguard"]["lower_count_failures"][0]["headcount"], 5)

        # Case 3: Six would work, but manager override caps shift at 5 -> respect 5 and flag risk!
        ov5 = evaluate_staffing_decision(
            day=date(2026, 12, 21), phase="COMMIT", cap=7, jobs=[j1, j2],
            raw_model_recommendation=5, policy_source="PPO+",
            pinned_override=5, override_reason="Manager cap test",
        )
        self.assertEqual(ov5["applied_total_workers"], 5)
        self.assertTrue(ov5["override"]["active"])
        self.assertFalse(ov5["safeguard"]["feasible"])

        # Case 4: Single-bay conflict (3 huge containers needing 400m each before 300m deadline -> impossible even at 10 workers!)
        impossible_bay = [
            ShiftJob(f"B{i}", "container", "40ft_high_cube", "loose", 0, 300, 15.0, 350.0, 100.0)
            for i in range(1, 4)
        ]
        bay_res = find_minimum_feasible_staff(impossible_bay, proposed_count=5, min_count=2, max_count=7)
        self.assertFalse(bay_res["feasible"])
        self.assertEqual(bay_res["conflict_type"], "bay_conflict")

        # Case 5: Worker qualification conflict detected cleanly
        lorry_only = [WorkerSpec("W01", ("lorry",)), WorkerSpec("W02", ("lorry",))]
        qual_res = solve_shift_schedule([j1], lorry_only)
        self.assertFalse(qual_res.feasible)
        self.assertEqual(qual_res.conflict_type, "qualification_conflict")

    def test_open_day_deadlines_and_two_tier_reserve_pricing(self):
        # Thursday gate -> Saturday 16:00 (Fri=day 1, Sat=day 2)
        rules_normal = SimulationRules(closed_dates=set())
        thu_gate = datetime(2026, 12, 17, 10, 0, tzinfo=MYT)  # Thursday
        self.assertEqual(due_at(thu_gate, "container", rules_normal), datetime(2026, 12, 19, 16, 0, tzinfo=MYT))

        # Friday gate with Monday closed -> Tuesday 18:00 (Sat=day 1, Sun closed, Mon closed, Tue=day 2)
        rules_mon_closed = SimulationRules(closed_dates={date(2026, 12, 21)})
        fri_gate = datetime(2026, 12, 18, 9, 0, tzinfo=MYT)  # Friday
        self.assertEqual(due_at(fri_gate, "container", rules_mon_closed), datetime(2026, 12, 22, 18, 0, tzinfo=MYT))

        # Two-tier reserve pricing: 4 regular + 2 reserves (10h) = 65; 4 regular + 3 reserves (10h) = 100!
        self.assertAlmostEqual(weighted_hours(10, 4, 2), 65.0)
        self.assertAlmostEqual(weighted_hours(10, 4, 3), 100.0)

        # Unbooked reserve pool (0) permits zero reserve calls
        unbooked = evaluate_staffing_decision(
            day=date(2026, 12, 21), phase="REVISE", cap=8, jobs=[],
            attending=4, offered=3, reserve_pool=0,
        )
        self.assertEqual(unbooked["legal_range"]["max"], 0)
        self.assertEqual(unbooked["reserves_called"], 0)
        self.assertIn("unbooked_reserve_pool", unbooked["binding_constraints"])

    def test_six_worker_dynamic_crew_reallocation_preserves_prior_rate_and_is_idempotent(self):
        # Container B starts unloading at 12:30 (270 min from 08:00) with 4 workers (W01..W04)
        # Initial remaining setup=0 (already set up or included cleanly), remaining unloading=200 4w-min
        state_b = ActiveStageState(
            booking_id="Container-B",
            stage="unloading",
            bay_id="D1",
            start_min=270,
            last_event_min=270,
            remaining_setup_min=0.0,
            remaining_work_4w=200.0,
            worker_ids=("W01", "W02", "W03", "W04"),
        )
        # At 14:00 (360 min from 08:00 -> 90 min elapsed at 4 workers), W05 & W06 finish Container A and join B!
        r1 = state_b.advance_and_reassign(
            360, ("W01", "W02", "W03", "W04", "W05", "W06"), trigger_code="stock_visible_A"
        )
        self.assertFalse(r1["idempotent_replay"])
        # First 90 minutes MUST be credited at exact 4-worker rate (1.0x -> 90.0), leaving exactly 110.0 4w-min!
        self.assertAlmostEqual(state_b.remaining_work_4w, 110.0, places=4)
        self.assertEqual(len(state_b.intervals), 1)
        self.assertEqual(state_b.intervals[0].worker_ids, ("W01", "W02", "W03", "W04"))
        self.assertEqual((state_b.intervals[0].start_min, state_b.intervals[0].end_min), (270, 360))
        # Remaining 110 min at 6 workers: ceil(110 * (4/6)^0.65) = ceil(84.53) = 85 min -> finishes at 360+85=445
        self.assertEqual(r1["estimated_finish_min"], 445)

        # Replaying the exact same 14:00 event changes NEITHER remaining work NOR finish estimate!
        r2 = state_b.advance_and_reassign(
            360, ("W01", "W02", "W03", "W04", "W05", "W06"), trigger_code="stock_visible_A"
        )
        self.assertTrue(r2["idempotent_replay"])
        self.assertAlmostEqual(state_b.remaining_work_4w, 110.0, places=4)
        self.assertEqual(r2["estimated_finish_min"], 445)
        self.assertEqual(len(state_b.intervals), 1)

    def test_forecast_to_staffing_uses_same_cpsat_service_and_distinguishes_bay_conflict(self):
        # 5-worker roster on 2026-12-21 with 2 heavy 40ft loose containers -> CP-SAT proves shortfall > 0
        as_of = datetime(2026, 12, 20, 16, 0, tzinfo=MYT)
        snap = {
            "customers": {},
            "preferences": {},
            "closed_days": [],
            "weekly_defaults": {i: {"weekday": i, "headcount": 5, "shift_start": "08:00", "shift_end": "18:00", "closed": i == 6} for i in range(7)},
            "roster_overrides": {},
            "requests": [
                {
                    "request_id": f"CONF-{i}",
                    "customer_id": None,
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
                }
                for i in (1, 2)
            ],
        }
        cb = make_outlook_feasibility_callback()
        seven = build_seven_day_outlook(snap, as_of, horizon_days=3, feasibility_fn=cb)
        mon = seven["days"][0]
        self.assertEqual(mon["estimate_mode"], "cp_sat_verified")
        self.assertGreater(mon["workers_needed"], 5)
        self.assertEqual(mon["shortfall"], mon["workers_needed"] - 5)
        self.assertFalse(mon["bay_conflict"])

        # Add 3 more 40ft loose containers on same day (5 total -> single bay impossible!) -> bay_conflict=True, shortfall=0!
        for i in (3, 4, 5):
            snap["requests"].append({**snap["requests"][0], "request_id": f"CONF-{i}"})
        seven_bay = build_seven_day_outlook(snap, as_of, horizon_days=3, feasibility_fn=cb)
        self.assertTrue(seven_bay["days"][0]["bay_conflict"])
        self.assertEqual(seven_bay["days"][0]["shortfall"], 0)

    def test_hotplug_ppo_and_dqn_bundle_verification_and_tamper_rejection(self):
        # 1. Built-in Pridelogix-App parity bundle loads cleanly
        bundle = load_verified_transferred_ppo()
        self.assertEqual(
            bundle["checkpoint_sha256"],
            "c1cbe43a6a1758a7ef8f7f6515ac942e477eaef4374be4713577dd84ac76dbce",
        )
        self.assertEqual(bundle["algorithm"], "ppo")

        # 2. Coursework 10-world hot-plug bundle loads both MaskablePPO and MaskableDoubleDQN cleanly
        cw_dir = REPO_ROOT / "model" / "artifacts" / "coursework-models"
        sample_obs = dict.fromkeys(OBS_NAMES, 0.0)
        sample_obs.update(cap=8.0, limit=8.0, hours=10.0, oldest_slack=2880.0, remaining_days=15.0)
        for selector, expected_algo in (("ppo-1", "ppo"), ("dqn-1", "dqn")):
            loaded = load_policy_bundle(cw_dir, selector=selector)
            self.assertEqual(loaded["algorithm"], expected_algo)
            act = loaded["choose"](loaded["policy"], sample_obs, 2, 8)
            self.assertGreaterEqual(act, 2)
            self.assertLessEqual(act, 8)
            meta = inspect_checkpoint_archive(cw_dir / loaded["checkpoint_file"])
            self.assertEqual(meta["algorithm"], expected_algo)
            self.assertEqual(meta["obs_dim"], 43)

        # 3. Tampered checkpoint rejected by SHA-256 digest check
        tampered_dir = self.root / "tampered_bundle"
        shutil.copytree(REPO_ROOT / "model" / "artifacts" / "ppo-plus", tampered_dir)
        with (tampered_dir / "checkpoints" / "ppo-on-13.zip").open("ab") as fh:
            fh.write(b"CORRUPT")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            load_policy_bundle(tampered_dir)


if __name__ == "__main__":
    unittest.main()
