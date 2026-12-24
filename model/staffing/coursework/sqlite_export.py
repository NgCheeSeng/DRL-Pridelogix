"""Export research worlds to validated PrideLogix importable operations-log SQLite files.

Converts any synthetic coursework world (normal, delay-enriched, delay-storm, or compound-shock)
into a 100%-validated `pridelogix.history.1` SQLite exchange file that can be directly uploaded into
the PrideLogix visual manager workspace or PrideLogix App for live demonstrations.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
from typing import Any

from model.staffing.config import MYT, W, day_at, days, hours, instant, minute, month, neighbor, read
from model.staffing.data.projection import Ledger
from model.staffing.simulation.warehouse import Warehouse
from pridelogix.backend.history.schema import LOCAL_TZ, file_sha256
from pridelogix.backend.history.template import create_blank_template
from pridelogix.backend.history.validator import validate_history_source
from pridelogix.inbound import target_crew

from .worlds import load_coursework_world


def _to_myt_iso(ts_str: str) -> str:
    return datetime.fromisoformat(ts_str).astimezone(LOCAL_TZ).isoformat(timespec="seconds")


def _ord_min_to_myt(t: float) -> datetime:
    d = day_at(t)
    rem = float(t) - d.toordinal() * 1440.0
    secs = int(round(rem * 60.0))
    return datetime(d.year, d.month, d.day, tzinfo=LOCAL_TZ) + timedelta(seconds=secs)


def _ord_min_iso(t: float) -> str:
    return _ord_min_to_myt(t).isoformat(timespec="seconds")


def export_world_to_importable_sqlite(
    tables: dict[str, list[dict[str, Any]]],
    out_path: Path,
    *,
    dataset_id: str,
    seed: int,
    regime: str,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Simulate 24 full months (2025-01..2026-12) and write a validated `pridelogix.history.1` SQLite."""
    ledger = Ledger(tables)
    truth = {r["request_id"]: r for r in tables["simulator_truth"]}

    sim_start = minute(month(0))
    sim_end = hours(neighbor(month(24), -1, W), W)[1]
    gates = tuple(e for e in ledger.gates if sim_start <= e[0] <= sim_end)
    sim = Warehouse(ledger.orders, truth, gates, sim_start, W, rule="priority", trace=True)

    # Simulate 2 full years (2025-01 through 2026-12) with a causal workload-aware staffing schedule
    # so every imported world has realistic non-overlapping crew intervals, yard outcomes & decisions.
    staffing_decs: list[tuple[Any, ...]] = []
    attendance_rows: list[tuple[Any, ...]] = []
    dec_seq = 1
    att_seq = 1

    sim_days = [d for d in days(month(0), month(24)) if hours(d, W)]
    for d in sim_days:
        sup = ledger.supply[d]
        cap = int(sup["cap"])
        absent_raw = int(sup["absences"])
        offered = int(sup["offered"])
        pub_ts = _to_myt_iso(sup["published_at"])
        disc_ts = _to_myt_iso(sup["disclosed_at"])

        # Advance to prior close for COMMIT decision
        prev_close = hours(neighbor(d, -1, W), W)[1]
        if prev_close > sim.now:
            sim.advance(prev_close)

        # Estimate workload from currently open backlog + confirmed jobs for day d
        bf = bw = 0.0
        for j in sim.open.values():
            if j.reveal <= sim.now:
                f_rem, w_rem = j.public_remaining()
                bf += f_rem
                bw += w_rem
        op, cl = hours(d, W)
        shift_m = cl - op
        est_target = target_crew(max(1, cap), shift_m, bf, max(bw, 180.0), alpha=W.alpha)
        committed = max(min(2, cap), min(cap, max(4, est_target)))
        absent = min(committed, absent_raw)
        attending = committed - absent
        max_call = max(0, min(offered, cap - attending))
        needed_rev = max(0, min(max_call, max(2, est_target) - attending))
        final_n = attending + needed_rev

        staffing_decs.append((
            f"SD-{dec_seq:05d}", d.isoformat(), "COMMIT", cap, committed, committed,
            committed, None, None, None, None, None, "workload-reference",
            f"Simulated {regime} commit", pub_ts, pub_ts, "history",
        ))
        dec_seq += 1
        staffing_decs.append((
            f"SD-{dec_seq:05d}", d.isoformat(), "REVISE", cap, needed_rev, needed_rev,
            committed, attending, absent, offered, needed_rev, final_n, "workload-reference",
            f"Simulated {regime} opening check", disc_ts, disc_ts, "history",
        ))
        dec_seq += 1

        # Record workforce attendance rows for opening disclosure
        for idx in range(1, committed + 1):
            st = "present" if idx <= attending else "absent"
            attendance_rows.append((
                f"ATT-{att_seq:05d}", d.isoformat(), f"W{idx:02d}", "regular", st,
                None, None, disc_ts, disc_ts, "history",
            ))
            att_seq += 1
        for idx in range(1, needed_rev + 1):
            wid = f"W{min(10, attending + idx):02d}"
            attendance_rows.append((
                f"ATT-{att_seq:05d}", d.isoformat(), wid, "reserve", "called",
                None, None, disc_ts, disc_ts, "history",
            ))
            att_seq += 1

        sim.shift(d, final_n)

    # Create clean template SQLite using official schema
    info = create_blank_template(
        out_path,
        dataset_id=dataset_id,
        version="1.0.0",
        seed=seed,
        overwrite=overwrite,
    )
    target = Path(info["path"])

    # Customers (anonymised synthetic names — PDPA 2010 compliant, zero PII)
    seg_labels = {"0": "high_volume", "1": "regular", "2": "moderate", "3": "occasional"}
    cust_rows = [
        (
            c["id"],
            f"Synthetic Client {c['id']} ({seg_labels.get(str(c['segment']), 'general').replace('_', ' ').title()})",
            _to_myt_iso(c["created_at"]),
            seg_labels.get(str(c["segment"]), "general"),
            "central",
        )
        for c in tables["customers"]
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
        (
            w["day"],
            int(w["cap"]),
            f"Roster cap ({regime})",
            _to_myt_iso(w["published_at"]),
            _to_myt_iso(w["published_at"]),
            "history",
        )
        for w in tables["workforce"]
        if "2025-01-01" <= w["day"] <= "2027-01-31"
    ]

    # Weekly reserve pool entries covering 2025-01 through 2027-01
    reserve_pools = []
    cur_mon = date(2024, 12, 30)
    while cur_mon <= date(2027, 1, 25):
        pub_d = cur_mon - timedelta(days=3)
        ts = datetime(pub_d.year, pub_d.month, pub_d.day, 16, 0, tzinfo=LOCAL_TZ).isoformat()
        reserve_pools.append((cur_mon.isoformat(), 4, ts, ts, "history"))
        cur_mon += timedelta(days=7)

    # Track confirmed/rejected status per request to assign booking_id cleanly
    ev_by_req: dict[str, list[dict[str, Any]]] = {}
    for ev in tables["request_events"]:
        ev_by_req.setdefault(ev["request_id"], []).append(ev)

    cust_name_map = {c[0]: c[1] for c in cust_rows}
    req_rows = []
    ev_rows = []
    qty_rows = []
    bid_by_req: dict[str, str] = {}
    req_meta: dict[str, dict[str, Any]] = {}
    qty_seq = 1

    for r in tables["requests"]:
        rid = r["id"]
        req_meta[rid] = r
        revs = ev_by_req.get(rid, [])
        kinds = {e["kind"] for e in revs}
        accepted = bool(kinds & {"confirmed", "postponed"})
        bid = f"BK-{rid}" if accepted else None
        if bid:
            bid_by_req[rid] = bid
        sub_ts = _to_myt_iso(r["submitted_at"])
        eta_min = int(r["eta"]) % 1440
        arr_pref = "morning" if eta_min < 720 else "afternoon"
        cid = r["customer_id"]
        req_rows.append((
            rid, bid, cid, cust_name_map.get(cid, "Synthetic Client"), f"SYN-{rid}", 1, "inbound",
            sub_ts, r["requested_day"], eta_min, arr_pref, r["vehicle"], r["size"], r["cargo"],
            None, "unknown", 0, int(r["urgent"]), int(r["quantity"]), r["unit"], sub_ts, "history",
        ))
        qty_rows.append((
            f"QTY-{qty_seq:06d}", rid, "estimate", int(r["quantity"]), r["unit"], "customer_booking", sub_ts, sub_ts,
        ))
        qty_seq += 1

        for ev in revs:
            ev_eta = (int(ev["eta"]) % 1440) if ev["eta"] is not None else None
            ev_rows.append((
                ev["id"], rid, ev["kind"], ev["service_day"], ev_eta,
                f"{regime} synthetic event", _to_myt_iso(ev["effective_at"]), _to_myt_iso(ev["recorded_at"]), "history",
            ))

    # Arrivals (only for requests that arrived inside the simulated 24-month window)
    arr_rows = []
    arrived_dt: dict[str, datetime] = {}
    for a in tables["arrivals"]:
        rid = a["request_id"]
        if rid not in bid_by_req:
            continue
        if instant(a["occurred_at"]) > sim_end:
            continue
        occ_iso = _to_myt_iso(a["occurred_at"])
        rec_iso = _to_myt_iso(a["recorded_at"])
        arr_rows.append((rid, bid_by_req[rid], occ_iso, rec_iso, "history"))
        arrived_dt[rid] = datetime.fromisoformat(occ_iso)

    # Convert physical Warehouse events -> crew_intervals & yard_outcomes (guaranteed valid chronology!)
    stage_map = {"setup": "setup", "unload": "unloading", "checking": "checking", "putaway": "putaway"}
    iv_rows = []
    out_rows = []
    seen_outcome: set[tuple[str, str]] = set()
    iv_seq = 1
    out_seq = 1
    delay_days_counter: dict[str, int] = {}

    # Identify delayed arrivals (> 6 hours after scheduled day 08:00) for calendar_events visibility
    for a in tables["arrivals"]:
        rid = a["request_id"]
        if rid not in arrived_dt:
            continue
        r = req_meta[rid]
        req_d = date.fromisoformat(r["requested_day"])
        if (arrived_dt[rid].date() - req_d).days >= 2:
            ds = arrived_dt[rid].date().isoformat()
            delay_days_counter[ds] = delay_days_counter.get(ds, 0) + 1

    cal_events = []
    for ds, cnt in sorted(delay_days_counter.items()):
        if cnt >= 2:
            ts = f"{ds}T08:00:00+08:00"
            cal_events.append((
                f"CAL-DELAY-{ds.replace('-', '')}", ds, "delay",
                f"Customs/Port Delay Bunching ({cnt} delayed arrivals)",
                "warehouse", None, 1.0, 0, ts, ts, "history",
            ))

    for ev in sim.events:
        rid = ev["request_id"]
        if rid not in arrived_dt or rid not in bid_by_req:
            continue
        bid = bid_by_req[rid]
        r = req_meta[rid]
        kind = ev["kind"]

        if kind == "segment":
            start_dt = _ord_min_to_myt(ev["start"])
            end_dt = _ord_min_to_myt(ev["at"])
            if end_dt <= start_dt:
                continue
            st_name = stage_map[ev["stage"]]
            n_w = max(1, min(10, int(ev["workers"])))
            wids = json.dumps([f"W{i:02d}" for i in range(1, n_w + 1)])
            bay = "D1" if st_name in ("setup", "unloading") else None
            s_iso = start_dt.isoformat(timespec="seconds")
            e_iso = end_dt.isoformat(timespec="seconds")
            iv_rows.append((
                f"IV-{iv_seq:06d}", rid, bid, start_dt.date().isoformat(), st_name,
                wids, bay, s_iso, e_iso, "shift_plan", s_iso, e_iso, "history",
            ))
            iv_seq += 1
        elif kind in ("dropoff", "unloading_finish", "stock_visible", "driver_departure", "pickup"):
            ev_name_map = {
                "dropoff": "container_dropoff",
                "unloading_finish": "unloading_finish",
                "stock_visible": "stock_visible",
                "driver_departure": "driver_departure",
                "pickup": "empty_collection",
            }
            out_name = ev_name_map[kind]
            if out_name == "stock_visible" and r["vehicle"] == "lorry":
                continue
            if (rid, out_name) in seen_outcome:
                continue
            occ_dt = _ord_min_to_myt(ev["at"])
            if occ_dt < arrived_dt[rid]:
                occ_dt = arrived_dt[rid]
            occ_iso = occ_dt.isoformat(timespec="seconds")
            act_q = int(r["quantity"]) if out_name == "unloading_finish" else None
            act_u = r["unit"] if out_name == "unloading_finish" else None
            out_rows.append((
                f"OUT-{out_seq:06d}", rid, bid, out_name, occ_iso, occ_iso, act_q, act_u, "history",
            ))
            out_seq += 1
            seen_outcome.add((rid, out_name))
            if out_name == "unloading_finish":
                qty_rows.append((
                    f"QTY-{qty_seq:06d}", rid, "actual", int(r["quantity"]), r["unit"], "manager_unloading", occ_iso, occ_iso,
                ))
                qty_seq += 1

    with closing(sqlite3.connect(target)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        with conn:
            conn.executemany(
                "INSERT INTO customers(id, display_name, created_at, segment, group_name) VALUES (?,?,?,?,?)",
                cust_rows,
            )
            conn.executemany(
                "INSERT INTO worker_profiles(id, display_name, qualifications, active, created_at) VALUES (?,?,?,?,?)",
                workers,
            )
            conn.executemany(
                "INSERT INTO weekly_roster_defaults(weekday, headcount, shift_start, shift_end, closed, updated_at) VALUES (?,?,?,?,?,?)",
                weekly_defaults,
            )
            conn.executemany(
                "INSERT INTO roster_overrides(day, headcount, reason, effective_at, recorded_at, origin) VALUES (?,?,?,?,?,?)",
                roster_overrides,
            )
            conn.executemany(
                "INSERT INTO reserve_pools(week_start, workers, effective_at, recorded_at, origin) VALUES (?,?,?,?,?)",
                reserve_pools,
            )
            if cal_events:
                conn.executemany(
                    "INSERT INTO calendar_events(id, day, kind, label, scope, customer_id, demand_factor, closed, effective_at, recorded_at, origin) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    cal_events,
                )
            conn.executemany(
                "INSERT INTO workforce_attendance(id, day, worker_id, role, status, start_at, end_at, effective_at, recorded_at, origin) VALUES (?,?,?,?,?,?,?,?,?,?)",
                attendance_rows,
            )
            conn.executemany(
                "INSERT INTO staffing_decisions(id, service_day, phase, cap, recommended, applied, committed, attending, absent, offered, called, final, policy, reason, effective_at, recorded_at, origin) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                staffing_decs,
            )
            conn.executemany(
                "INSERT INTO requests(id, booking_id, customer_id, client_name, reference, oms_declared, direction, submitted_at, requested_day, eta_minute, arrival_preference, vehicle_type, vehicle_format, cargo_type, sku_count, mixed_load, special_handling, urgent, estimated_quantity, estimated_unit, recorded_at, origin) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                req_rows,
            )
            conn.executemany(
                "INSERT INTO request_events(id, request_id, kind, service_day, eta_minute, reason, effective_at, recorded_at, origin) VALUES (?,?,?,?,?,?,?,?,?)",
                ev_rows,
            )
            conn.executemany(
                "INSERT INTO cargo_quantities(id, request_id, kind, quantity, unit, source, effective_at, recorded_at) VALUES (?,?,?,?,?,?,?,?)",
                qty_rows,
            )
            conn.executemany(
                "INSERT INTO arrivals(request_id, booking_id, occurred_at, recorded_at, origin) VALUES (?,?,?,?,?)",
                arr_rows,
            )
            conn.executemany(
                "INSERT INTO crew_intervals(id, request_id, booking_id, shift_date, stage, worker_ids, bay_id, start_at, end_at, trigger_code, effective_at, recorded_at, origin) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                iv_rows,
            )
            conn.executemany(
                "INSERT INTO yard_outcomes(id, request_id, booking_id, event, occurred_at, recorded_at, actual_quantity, actual_unit, origin) VALUES (?,?,?,?,?,?,?,?,?)",
                out_rows,
            )

    report = validate_history_source(target)
    if not report["valid"]:
        sample_errs = report["errors"][:5]
        raise ValueError(f"Exported SQLite failed PrideLogix history validation ({len(report['errors'])} errors): {sample_errs}")
    return {
        "path": str(target),
        "dataset_id": dataset_id,
        "regime": regime,
        "seed": seed,
        "sha256": file_sha256(target),
        "valid": True,
        "requests_inbound": report["totals"]["requests_inbound"],
        "arrivals": report["totals"]["arrivals"],
        "crew_intervals": report["totals"]["crew_intervals"],
        "yard_outcomes": report["totals"]["yard_outcomes"],
        "disruptions": report["totals"]["disruptions"],
        "months": report["coverage"]["month_count"],
    }


def export_training_and_demo_sqlites(dataset_dir: Path, out_dir: Path) -> dict[str, Any]:
    """Export all 10 training worlds (8 normal + 2 delay-enriched) plus 2 stress demo worlds."""
    ds = Path(dataset_dir).resolve(strict=True)
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    catalog = read(ds / "bundle.json")
    splits = catalog["config"]["splits"]

    jobs: list[tuple[str, int, str, str]] = []
    for idx, sd in enumerate(splits["training_normal"], start=1):
        jobs.append(("training_normal", int(sd), "normal", f"train_{idx:02d}_normal_{sd}.sqlite"))
    for idx, sd in enumerate(splits["training_delay"], start=9):
        jobs.append(("training_delay", int(sd), "delay_enriched", f"train_{idx:02d}_delay_enriched_{sd}.sqlite"))
    # Include 2 held-out stress worlds for live management demonstration
    jobs.append(("delay_storm", int(splits["delay_storm"][0]), "delay_storm", f"demo_delay_storm_{splits['delay_storm'][0]}.sqlite"))
    jobs.append(("compound_shock", int(splits["compound_shock"][0]), "compound_shock", f"demo_compound_shock_{splits['compound_shock'][0]}.sqlite"))

    exported = []
    for split, sd, regime, fname in jobs:
        tables = load_coursework_world(ds, split, sd)
        info = export_world_to_importable_sqlite(
            tables,
            out / fname,
            dataset_id=f"drl-pridelogix-{regime}-s{sd}",
            seed=sd,
            regime=regime,
            overwrite=True,
        )
        exported.append(info)
        print(
            f"[sqlite-export] {fname}: VALID ({info['requests_inbound']} inbound reqs, "
            f"{info['arrivals']} arrivals, {info['crew_intervals']} crew intervals, "
            f"{info['disruptions']} delay events)",
            flush=True,
        )

    manifest = {
        "contract": "pridelogix.history.1",
        "source_dataset": str(ds),
        "exported_count": len(exported),
        "files": exported,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m model.staffing.coursework.sqlite_export")
    parser.add_argument("--dataset", type=Path, default=Path("data/synthetic/coursework-v4"))
    parser.add_argument("--out", type=Path, default=Path("data/importable_sqlite"))
    args = parser.parse_args(argv)
    res = export_training_and_demo_sqlites(args.dataset, args.out)
    print(json.dumps({"exported_count": res["exported_count"], "out": str(args.out)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
