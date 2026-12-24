"""Deterministic synthetic history fixture generator for development and automated testing.

Never writes into operational, packaged, or frozen research paths.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from .schema import LOCAL_TZ, file_sha256
from .template import create_blank_template


def _myt(day: date, hour: int, minute: int = 0) -> str:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=LOCAL_TZ).isoformat()


def create_sample_fixture(
    out_path: Path,
    *,
    seed: int = 4201,
    start_month: tuple[int, int] = (2025, 1),
    months: int = 25,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Build a valid multi-month synthetic SQLite exchange fixture including worked examples.

    By default spans Jan 2025 - Jan 2027 (25 months) with compact daily sampling plus explicit
    worked examples on 21 Dec 2026, 24 Dec 2026, 25 Dec 2026 (closed), 28 Dec 2026 - 4 Jan 2027.
    """
    dataset_id = f"synthetic-fixture-s{seed}"
    info = create_blank_template(
        out_path,
        dataset_id=dataset_id,
        version="1.0.0",
        seed=seed,
        overwrite=overwrite,
    )
    target = Path(info["path"])
    rng = np.random.default_rng(seed)

    customers = [
        ("C001", "Pacific Retail Distributors Sdn Bhd", "2024-06-01T08:00:00+08:00", "retail", "north"),
        ("C002", "Klang Valley Manufacturing Bhd", "2024-06-01T08:00:00+08:00", "manufacturing", "central"),
        ("C003", "Selangor Wholesale Supply Sdn Bhd", "2024-07-01T08:00:00+08:00", "wholesale", "central"),
        ("C004", "Penang Fast Moving Goods Sdn Bhd", "2024-08-01T08:00:00+08:00", "retail", "north"),
        ("C005", "Johor Hardware & Parts Sdn Bhd", "2024-09-01T08:00:00+08:00", "manufacturing", "south"),
        ("C006", "Meridian Packaging Sdn Bhd", "2024-10-01T08:00:00+08:00", "wholesale", "central"),
        ("C014", "ABC Trading Sdn Bhd", "2024-11-01T08:00:00+08:00", "retail", "central"),
        ("C020", "Apex Bulk Logistics Sdn Bhd", "2024-11-01T08:00:00+08:00", "wholesale", "central"),
        ("C021", "ABC Trading (East) Sdn Bhd", "2025-01-05T08:00:00+08:00", "occasional", "east"),
        ("C022", "ABC Trading (West) Sdn Bhd", "2025-01-05T08:00:00+08:00", "occasional", "west"),
        ("C030", "Harbor Newcomer Imports Sdn Bhd", "2026-12-01T08:00:00+08:00", "occasional", "central"),
    ]
    aliases = [
        ("AL-01", "C014", "ABC Trading Sdn. Bhd.", 1, "2025-02-01T09:00:00+08:00", "2025-02-01T09:00:00+08:00"),
        ("AL-02", "C014", "ABC Trading SB", 1, "2025-05-01T09:00:00+08:00", "2025-05-01T09:00:00+08:00"),
        ("AL-03", "C020", "Apex Bulk Logistics", 1, "2025-01-10T09:00:00+08:00", "2025-01-10T09:00:00+08:00"),
    ]
    preferences = [
        ("C014", 1, "2025-01-01T08:00:00+08:00", "2025-01-01T08:00:00+08:00", 1, "morning", "container", "loose", 4, "declared"),
        ("C014", 2, "2026-06-01T08:00:00+08:00", "2026-06-01T08:00:00+08:00", 2, "morning", "container", "loose", 3, "declared"),
        ("C001", 1, "2025-01-01T08:00:00+08:00", "2025-01-01T08:00:00+08:00", 3, "afternoon", "lorry", "palletised", 2, "declared"),
        ("C002", 1, "2025-01-01T08:00:00+08:00", "2025-01-01T08:00:00+08:00", 4, "morning", "container", "loose", 5, "declared"),
        ("C020", 1, "2025-01-01T08:00:00+08:00", "2025-01-01T08:00:00+08:00", 5, "not_sure", "lorry", "palletised", 2, "declared"),
    ]
    workers = [
        (f"W{i:02d}", f"Operator {i:02d}", json.dumps(["container", "lorry", "checking", "putaway"]), 1, "2024-12-01T08:00:00+08:00")
        for i in range(1, 11)
    ]
    weekly_defaults = [
        (0, 7, "08:00", "18:00", 0, "2025-01-01T08:00:00+08:00"),
        (1, 7, "08:00", "18:00", 0, "2025-01-01T08:00:00+08:00"),
        (2, 7, "08:00", "18:00", 0, "2025-01-01T08:00:00+08:00"),
        (3, 7, "08:00", "18:00", 0, "2025-01-01T08:00:00+08:00"),
        (4, 7, "08:00", "18:00", 0, "2025-01-01T08:00:00+08:00"),
        (5, 5, "08:00", "16:00", 0, "2025-01-01T08:00:00+08:00"),
        (6, 0, "08:00", "18:00", 1, "2025-01-01T08:00:00+08:00"),
    ]
    roster_overrides = [
        ("2026-12-21", 6, "Worked example 6-worker crew shift", "2026-12-19T15:00:00+08:00", "2026-12-19T15:00:00+08:00", "history"),
        ("2026-12-24", 6, "Pre-holiday shift", "2026-12-20T12:00:00+08:00", "2026-12-20T12:00:00+08:00", "history"),
    ]
    cal_events = [
        ("CAL-HOL-20250501", "2025-05-01", "holiday", "Labour Day", "warehouse", None, 0.0, 1, "2025-01-01T08:00:00+08:00", "2025-01-01T08:00:00+08:00", "history"),
        ("CAL-HOL-20260501", "2026-05-01", "holiday", "Labour Day", "warehouse", None, 0.0, 1, "2026-01-01T08:00:00+08:00", "2026-01-01T08:00:00+08:00", "history"),
        ("CAL-HOL-20261225", "2026-12-25", "holiday", "Christmas Day Closure", "warehouse", None, 0.0, 1, "2026-11-01T08:00:00+08:00", "2026-11-01T08:00:00+08:00", "history"),
        ("CAL-PROMO-C014-202612", "2026-12-21", "promotion", "Year-End Restock", "customer", "C014", 1.25, 0, "2026-11-20T09:00:00+08:00", "2026-11-20T09:00:00+08:00", "history"),
        ("CAL-HOL-20270101", "2027-01-01", "holiday", "New Year Holiday", "warehouse", None, 0.0, 1, "2026-12-01T08:00:00+08:00", "2026-12-01T08:00:00+08:00", "history"),
    ]
    closed_days = {e[1] for e in cal_events if e[7] == 1}
    reserve_pools = [
        ("2026-12-14", 3, "2026-12-11T16:00:00+08:00", "2026-12-11T16:00:00+08:00", "history"),
        ("2026-12-21", 3, "2026-12-18T16:00:00+08:00", "2026-12-18T16:00:00+08:00", "history"),
        ("2026-12-28", 3, "2026-12-24T16:00:00+08:00", "2026-12-24T16:00:00+08:00", "history"),
    ]

    # Monthly seasonal weights & customer base rates
    month_factors = [0.95, 0.78, 0.92, 0.98, 1.00, 0.94, 0.82, 0.95, 1.05, 1.15, 1.30, 1.38]
    active_cust_rates = [
        ("C001", "Pacific Retail Distributors Sdn Bhd", 2.2, "lorry", "palletised"),
        ("C002", "Klang Valley Manufacturing Bhd", 1.8, "container", "loose"),
        ("C003", "Selangor Wholesale Supply Sdn Bhd", 1.4, "container", "loose"),
        ("C004", "Penang Fast Moving Goods Sdn Bhd", 1.3, "lorry", "palletised"),
        ("C005", "Johor Hardware & Parts Sdn Bhd", 1.1, "container", "palletised"),
        ("C006", "Meridian Packaging Sdn Bhd", 0.9, "lorry", "loose"),
        ("C014", "ABC Trading Sdn Bhd", 2.1, "container", "loose"),
        ("C020", "Apex Bulk Logistics Sdn Bhd", 1.5, "lorry", "palletised"),
        ("C021", "ABC Trading (East) Sdn Bhd", 0.45, "lorry", "palletised"),
        ("C022", "ABC Trading (West) Sdn Bhd", 0.45, "container", "loose"),
    ]

    req_rows = []
    ev_rows = []
    arr_rows = []
    qty_rows = []
    iv_rows = []
    out_rows = []
    att_rows = []
    dec_rows = []

    seq = 1
    ev_seq = 1
    qty_seq = 1
    iv_seq = 1
    out_seq = 1

    # Generate multi-month history (skipping 2026-12-21 & 2026-12-24 which get exact worked examples)
    reserved_worked_days = {"2026-12-21", "2026-12-24"}
    y0, m0 = start_month
    for m_offset in range(months):
        total_m = (y0 * 12 + (m0 - 1)) + m_offset
        year, month0 = divmod(total_m, 12)
        month = month0 + 1
        first_day = date(year, month, 1)
        next_m = date(year + (1 if month == 12 else 0), 1 if month == 12 else month + 1, 1)
        open_days = [
            first_day + timedelta(days=d)
            for d in range((next_m - first_day).days)
            if (first_day + timedelta(days=d)).weekday() != 6
            and (first_day + timedelta(days=d)).isoformat() not in closed_days
            and (first_day + timedelta(days=d)).isoformat() not in reserved_worked_days
        ]
        if not open_days:
            continue
        seasonal = month_factors[month - 1]
        used_per_day: dict[str, int] = {}

        for cid, cname, base_rate, pref_veh, pref_cargo in active_cust_rates:
            count = int(rng.poisson(base_rate * seasonal))
            for _ in range(count):
                day = open_days[int(rng.integers(0, len(open_days)))]
                day_s = day.isoformat()
                slot_idx = used_per_day.get(day_s, 0)
                if slot_idx >= 2:
                    continue
                used_per_day[day_s] = slot_idx + 1

                veh = pref_veh if rng.random() < 0.8 else ("lorry" if pref_veh == "container" else "container")
                if veh == "container":
                    vfmt = str(rng.choice(["20ft", "40ft", "40ft_high_cube"], p=[0.30, 0.55, 0.15]))
                    cargo = pref_cargo if rng.random() < 0.82 else ("palletised" if pref_cargo == "loose" else "loose")
                else:
                    vfmt = "truck_lorry"
                    cargo = pref_cargo if rng.random() < 0.88 else ("loose" if pref_cargo == "palletised" else "palletised")

                unit = "cartons" if cargo == "loose" else "pallets"
                est_q = None if rng.random() < 0.10 else (int(rng.integers(350, 1400)) if unit == "cartons" else int(rng.integers(4, 24)))
                est_u = unit if est_q is not None else None
                lead = int(rng.integers(2, 7))
                sub_day = day - timedelta(days=lead)
                sub_ts = _myt(sub_day, int(rng.integers(8, 17)), int(rng.integers(0, 60)))
                eta_min = 540 if slot_idx == 0 else 780
                arr_pref = "morning" if eta_min < 720 else "afternoon"

                rid = f"REQ-{year}{month:02d}-{seq:04d}"
                bid = f"BK-{year}{month:02d}-{seq:04d}"
                seq += 1

                is_cancelled = rng.random() < 0.05
                is_rejected = (not is_cancelled) and (rng.random() < 0.04)
                is_unidentified = rng.random() < 0.04
                rec_cid = None if is_unidentified else cid
                rec_cname = "Walk-in Trading" if is_unidentified else cname

                req_rows.append((
                    rid, None if is_rejected else bid, rec_cid, rec_cname, f"OMS-{rid}", 1, "inbound",
                    sub_ts, day_s, eta_min, arr_pref, veh, vfmt, cargo,
                    int(rng.integers(1, 20)), "yes" if rng.random() < 0.35 else "no",
                    int(rng.random() < 0.1), int(rng.random() < 0.12), est_q, est_u, sub_ts, "history",
                ))
                ev_rows.append((f"EV-{ev_seq:05d}", rid, "submitted", day_s, eta_min, "Submitted", sub_ts, sub_ts, "history"))
                ev_seq += 1
                if est_q is not None:
                    qty_rows.append((f"QTY-{qty_seq:05d}", rid, "estimate", est_q, est_u, "customer_booking", sub_ts, sub_ts))
                    qty_seq += 1

                if is_rejected:
                    ev_rows.append((f"EV-{ev_seq:05d}", rid, "rejected", None, None, "Daily cap reached", sub_ts, sub_ts, "history"))
                    ev_seq += 1
                    continue

                ev_rows.append((f"EV-{ev_seq:05d}", rid, "confirmed", day_s, eta_min, "Auto-confirmed", sub_ts, sub_ts, "history"))
                ev_seq += 1
                if is_cancelled:
                    cancel_ts = _myt(day - timedelta(days=1), 11, 0)
                    ev_rows.append((f"EV-{ev_seq:05d}", rid, "cancelled", None, None, "Client cancelled", cancel_ts, cancel_ts, "history"))
                    ev_seq += 1
                    continue

                # Physical arrival & service completion inside shift (disjoint single-bay windows)
                start_hour = 8 if slot_idx == 0 else 13
                unload_dur_h = 2 if veh == "container" else 1
                gate_ts = _myt(day, start_hour, 0)
                rec_gate_ts = _myt(day, start_hour, 5 if rng.random() < 0.15 else 0)  # occasional delayed recording
                arr_rows.append((rid, bid, gate_ts, rec_gate_ts, "history"))

                unload_end_h = min(15 if day.weekday() == 5 else 17, start_hour + unload_dur_h)
                unload_end_ts = _myt(day, unload_end_h, 0)
                iv_rows.append((
                    f"IV-{iv_seq:05d}", rid, bid, day_s, "unloading",
                    json.dumps(["W01", "W02", "W03", "W04"]), "D1",
                    gate_ts, unload_end_ts, "shift_plan", gate_ts, unload_end_ts, "history",
                ))
                iv_seq += 1

                actual_q = est_q if est_q is not None else (900 if unit == "cartons" else 10)
                actual_q = max(1, int(actual_q + int(rng.integers(-40, 60) if unit == "cartons" else rng.integers(-1, 2))))
                out_rows.append((
                    f"OUT-{out_seq:05d}", rid, bid, "unloading_finish", unload_end_ts, unload_end_ts,
                    actual_q, unit, "history",
                ))
                out_seq += 1
                qty_rows.append((f"QTY-{qty_seq:05d}", rid, "actual", actual_q, unit, "manager_unloading", unload_end_ts, unload_end_ts))
                qty_seq += 1

                if veh == "container":
                    vis_ts = _myt(day, min(15 if day.weekday() == 5 else 17, unload_end_h), 45)
                    iv_rows.append((
                        f"IV-{iv_seq:05d}", rid, bid, day_s, "checking",
                        json.dumps(["W05", "W06"]), None,
                        unload_end_ts, vis_ts, "stage_handoff", unload_end_ts, vis_ts, "history",
                    ))
                    iv_seq += 1
                    out_rows.append((
                        f"OUT-{out_seq:05d}", rid, bid, "stock_visible", vis_ts, vis_ts,
                        None, None, "history",
                    ))
                    out_seq += 1
                else:
                    out_rows.append((
                        f"OUT-{out_seq:05d}", rid, bid, "driver_departure", unload_end_ts, unload_end_ts,
                        None, None, "history",
                    ))
                    out_seq += 1

        # One representative historical staffing decision per month (first open day)
        d0 = open_days[0]
        d0_s = d0.isoformat()
        prev_d = d0 - timedelta(days=1 if d0.weekday() != 0 else 2)
        dec_rows.append((
            f"SD-{d0_s}-C", d0_s, "COMMIT", 7, 5, 5, 5, None, None, None, None, None,
            "historical-fixed", "Synthetic historical commit", _myt(prev_d, 16, 0), _myt(prev_d, 16, 0), "history",
        ))
        dec_rows.append((
            f"SD-{d0_s}-R", d0_s, "REVISE", 7, 0, 0, 5, 5, 0, 2, 0, 5,
            "historical-fixed", "Synthetic historical revise", _myt(d0, 8, 0), _myt(d0, 8, 0), "history",
        ))

    # --- Worked Example 1: 21 December 2026 (1,200 est -> 1,350 actual at 12:00, 08:12 absence, 6-worker dynamic crew split) ---
    d21 = "2026-12-21"
    req_rows.extend([
        (
            "REQ-20261221-EX1", "BK-20261221-EX1", "C014", "ABC Trading Sdn. Bhd.", "OMS-20261221-EX1", 1, "inbound",
            "2026-12-18T10:00:00+08:00", d21, 480, "morning", "container", "40ft", "loose",
            14, "yes", 0, 0, 1200, "cartons", "2026-12-18T10:00:00+08:00", "history",
        ),
        (
            "REQ-20261221-EX2", "BK-20261221-EX2", "C020", "Apex Bulk Logistics Sdn Bhd", "OMS-20261221-EX2", 1, "inbound",
            "2026-12-18T11:30:00+08:00", d21, 720, "afternoon", "container", "40ft", "loose",
            10, "no", 0, 0, 950, "cartons", "2026-12-18T11:30:00+08:00", "history",
        ),
        # Ambiguous company name booking (leaves customer_id NULL pending manager review)
        (
            "REQ-20261221-AMB", "BK-20261221-AMB", None, "ABC Trading", "OMS-20261221-AMB", 1, "inbound",
            "2026-12-19T09:00:00+08:00", "2026-12-22", 540, "morning", "lorry", "truck_lorry", "palletised",
            4, "no", 0, 0, 8, "pallets", "2026-12-19T09:00:00+08:00", "history",
        ),
        # Flagged legacy outbound row (must be flagged by validator and excluded from inbound queues)
        (
            "REQ-OUTBOUND-01", "BK-OUTBOUND-01", "C001", "Pacific Retail Distributors Sdn Bhd", "OMS-OUT-001", 1, "outbound",
            "2026-12-18T14:00:00+08:00", d21, 600, "morning", "lorry", "truck_lorry", "palletised",
            2, "no", 0, 0, 6, "pallets", "2026-12-18T14:00:00+08:00", "history",
        ),
        # Two waitlisted requests on 2026-12-24 (09:10 before 09:20)
        (
            "REQ-20261224-WL1", None, "C002", "Klang Valley Manufacturing Bhd", "OMS-20261224-WL1", 1, "inbound",
            "2026-12-20T09:10:00+08:00", "2026-12-24", 540, "morning", "container", "20ft", "loose",
            6, "no", 0, 0, 500, "cartons", "2026-12-20T09:10:00+08:00", "history",
        ),
        (
            "REQ-20261224-WL2", None, "C003", "Selangor Wholesale Supply Sdn Bhd", "OMS-20261224-WL2", 1, "inbound",
            "2026-12-20T09:20:00+08:00", "2026-12-24", 540, "morning", "container", "20ft", "loose",
            5, "no", 0, 0, 480, "cartons", "2026-12-20T09:20:00+08:00", "history",
        ),
        # Open tail container arrived on 2027-01-29 (unfinished at cutoff)
        (
            "REQ-20270129-TAIL", "BK-20270129-TAIL", "C014", "ABC Trading Sdn Bhd", "OMS-20270129-TAIL", 1, "inbound",
            "2027-01-25T10:00:00+08:00", "2027-01-29", 600, "morning", "container", "40ft", "loose",
            8, "no", 0, 0, 1100, "cartons", "2027-01-25T10:00:00+08:00", "history",
        ),
    ])
    ev_rows.extend([
        ("EV-EX1-1", "REQ-20261221-EX1", "submitted", d21, 480, "Submitted", "2026-12-18T10:00:00+08:00", "2026-12-18T10:00:00+08:00", "history"),
        ("EV-EX1-2", "REQ-20261221-EX1", "confirmed", d21, 480, "Auto-confirmed", "2026-12-18T10:00:00+08:00", "2026-12-18T10:00:00+08:00", "history"),
        ("EV-EX2-1", "REQ-20261221-EX2", "submitted", d21, 720, "Submitted", "2026-12-18T11:30:00+08:00", "2026-12-18T11:30:00+08:00", "history"),
        ("EV-EX2-2", "REQ-20261221-EX2", "confirmed", d21, 720, "Auto-confirmed", "2026-12-18T11:30:00+08:00", "2026-12-18T11:30:00+08:00", "history"),
        ("EV-AMB-1", "REQ-20261221-AMB", "submitted", "2026-12-22", 540, "Submitted", "2026-12-19T09:00:00+08:00", "2026-12-19T09:00:00+08:00", "history"),
        ("EV-AMB-2", "REQ-20261221-AMB", "confirmed", "2026-12-22", 540, "Auto-confirmed", "2026-12-19T09:00:00+08:00", "2026-12-19T09:00:00+08:00", "history"),
        ("EV-OUT-1", "REQ-OUTBOUND-01", "submitted", d21, 600, "Legacy outbound", "2026-12-18T14:00:00+08:00", "2026-12-18T14:00:00+08:00", "history"),
        ("EV-WL1-1", "REQ-20261224-WL1", "submitted", "2026-12-24", 540, "Submitted", "2026-12-20T09:10:00+08:00", "2026-12-20T09:10:00+08:00", "history"),
        ("EV-WL1-2", "REQ-20261224-WL1", "waitlisted", None, None, "Legacy waitlist", "2026-12-20T09:10:00+08:00", "2026-12-20T09:10:00+08:00", "history"),
        ("EV-WL2-1", "REQ-20261224-WL2", "submitted", "2026-12-24", 540, "Submitted", "2026-12-20T09:20:00+08:00", "2026-12-20T09:20:00+08:00", "history"),
        ("EV-WL2-2", "REQ-20261224-WL2", "waitlisted", None, None, "Legacy waitlist", "2026-12-20T09:20:00+08:00", "2026-12-20T09:20:00+08:00", "history"),
        ("EV-TAIL-1", "REQ-20270129-TAIL", "submitted", "2027-01-29", 600, "Submitted", "2027-01-25T10:00:00+08:00", "2027-01-25T10:00:00+08:00", "history"),
        ("EV-TAIL-2", "REQ-20270129-TAIL", "confirmed", "2027-01-29", 600, "Auto-confirmed", "2027-01-25T10:00:00+08:00", "2027-01-25T10:00:00+08:00", "history"),
    ])
    qty_rows.extend([
        ("QTY-EX1-EST", "REQ-20261221-EX1", "estimate", 1200, "cartons", "customer_booking", "2026-12-18T10:00:00+08:00", "2026-12-18T10:00:00+08:00"),
        ("QTY-EX1-ACT", "REQ-20261221-EX1", "actual", 1350, "cartons", "manager_unloading", "2026-12-21T12:00:00+08:00", "2026-12-21T12:00:00+08:00"),
        ("QTY-EX2-EST", "REQ-20261221-EX2", "estimate", 950, "cartons", "customer_booking", "2026-12-18T11:30:00+08:00", "2026-12-18T11:30:00+08:00"),
    ])
    arr_rows.extend([
        ("REQ-20261221-EX1", "BK-20261221-EX1", "2026-12-21T08:00:00+08:00", "2026-12-21T08:00:00+08:00", "history"),
        ("REQ-20261221-EX2", "BK-20261221-EX2", "2026-12-21T12:00:00+08:00", "2026-12-21T12:00:00+08:00", "history"),
        ("REQ-20270129-TAIL", "BK-20270129-TAIL", "2027-01-29T15:30:00+08:00", "2027-01-29T15:30:00+08:00", "history"),
    ])
    att_rows.extend([
        ("ATT-20261221-ABS", d21, "W07", "regular", "absent", None, None, "2026-12-21T08:00:00+08:00", "2026-12-21T08:12:00+08:00", "history"),
        *[
            (f"ATT-20261221-W{i:02d}", d21, f"W{i:02d}", "regular", "present", "2026-12-21T08:00:00+08:00", "2026-12-21T18:00:00+08:00",
             "2026-12-21T08:00:00+08:00", "2026-12-21T08:00:00+08:00", "history")
            for i in range(1, 7)
        ],
    ])
    iv_rows.extend([
        # Container A: 6 workers 08:00-12:00 unloading, 2 workers (W05,W06) 12:00-14:00 checking/putaway
        ("IV-EX1-UNL", "REQ-20261221-EX1", "BK-20261221-EX1", d21, "unloading",
         json.dumps(["W01", "W02", "W03", "W04", "W05", "W06"]), "D1",
         "2026-12-21T08:00:00+08:00", "2026-12-21T12:00:00+08:00", "opening_plan",
         "2026-12-21T08:00:00+08:00", "2026-12-21T12:00:00+08:00", "history"),
        ("IV-EX1-BUF", "REQ-20261221-EX1", "BK-20261221-EX1", d21, "buffer",
         json.dumps([]), "D1",
         "2026-12-21T12:00:00+08:00", "2026-12-21T12:30:00+08:00", "unloading_finish",
         "2026-12-21T12:00:00+08:00", "2026-12-21T12:00:00+08:00", "history"),
        ("IV-EX1-CHK", "REQ-20261221-EX1", "BK-20261221-EX1", d21, "checking",
         json.dumps(["W05", "W06"]), None,
         "2026-12-21T12:00:00+08:00", "2026-12-21T14:00:00+08:00", "unloading_finish",
         "2026-12-21T12:00:00+08:00", "2026-12-21T14:00:00+08:00", "history"),
        # Container B: 4 workers (W01-W04) 12:30-14:00, then all 6 workers 14:00-15:30 after A completes stock visible
        ("IV-EX2-UNL1", "REQ-20261221-EX2", "BK-20261221-EX2", d21, "unloading",
         json.dumps(["W01", "W02", "W03", "W04"]), "D1",
         "2026-12-21T12:30:00+08:00", "2026-12-21T14:00:00+08:00", "buffer_release",
         "2026-12-21T12:30:00+08:00", "2026-12-21T14:00:00+08:00", "history"),
        ("IV-EX2-UNL2", "REQ-20261221-EX2", "BK-20261221-EX2", d21, "unloading",
         json.dumps(["W01", "W02", "W03", "W04", "W05", "W06"]), "D1",
         "2026-12-21T14:00:00+08:00", "2026-12-21T15:30:00+08:00", "crew_reassignment",
         "2026-12-21T14:00:00+08:00", "2026-12-21T15:30:00+08:00", "history"),
    ])
    out_rows.extend([
        ("OUT-EX1-UNL", "REQ-20261221-EX1", "BK-20261221-EX1", "unloading_finish",
         "2026-12-21T12:00:00+08:00", "2026-12-21T12:00:00+08:00", 1350, "cartons", "history"),
        ("OUT-EX1-VIS", "REQ-20261221-EX1", "BK-20261221-EX1", "stock_visible",
         "2026-12-21T14:15:00+08:00", "2026-12-21T14:15:00+08:00", None, None, "history"),
        ("OUT-EX2-UNL", "REQ-20261221-EX2", "BK-20261221-EX2", "unloading_finish",
         "2026-12-21T15:30:00+08:00", "2026-12-21T15:30:00+08:00", 960, "cartons", "history"),
        ("OUT-EX2-VIS", "REQ-20261221-EX2", "BK-20261221-EX2", "stock_visible",
         "2026-12-21T17:15:00+08:00", "2026-12-21T17:15:00+08:00", None, None, "history"),
    ])

    with closing(sqlite3.connect(target)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        with conn:
            conn.execute("UPDATE metadata SET value='synthetic-fixture' WHERE key='synthetic_label'")
            conn.executemany("INSERT INTO customers VALUES (?,?,?,?,?)", customers)
            conn.executemany("INSERT INTO customer_aliases VALUES (?,?,?,?,?,?)", aliases)
            conn.executemany("INSERT INTO customer_preferences VALUES (?,?,?,?,?,?,?,?,?,?)", preferences)
            conn.executemany("INSERT INTO worker_profiles VALUES (?,?,?,?,?)", workers)
            conn.executemany("INSERT INTO weekly_roster_defaults VALUES (?,?,?,?,?,?)", weekly_defaults)
            conn.executemany("INSERT INTO roster_overrides VALUES (?,?,?,?,?,?)", roster_overrides)
            conn.executemany("INSERT INTO calendar_events VALUES (?,?,?,?,?,?,?,?,?,?,?)", cal_events)
            conn.executemany("INSERT INTO reserve_pools VALUES (?,?,?,?,?)", reserve_pools)
            conn.executemany("INSERT INTO staffing_decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", dec_rows)
            conn.executemany("INSERT INTO requests VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", req_rows)
            conn.executemany("INSERT INTO request_events VALUES (?,?,?,?,?,?,?,?,?)", ev_rows)
            conn.executemany("INSERT INTO arrivals VALUES (?,?,?,?,?)", arr_rows)
            conn.executemany("INSERT INTO cargo_quantities VALUES (?,?,?,?,?,?,?,?)", qty_rows)
            conn.executemany("INSERT INTO workforce_attendance VALUES (?,?,?,?,?,?,?,?,?,?)", att_rows)
            conn.executemany("INSERT INTO crew_intervals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", iv_rows)
            conn.executemany("INSERT INTO yard_outcomes VALUES (?,?,?,?,?,?,?,?,?)", out_rows)
        if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Generated fixture failed integrity_check")
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("Generated fixture failed foreign_key_check")

    return {
        "path": str(target),
        "dataset_id": dataset_id,
        "seed": seed,
        "months": months,
        "requests": len(req_rows),
        "sha256": file_sha256(target),
    }
