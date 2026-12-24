"""Calendar-dated strictly causal forecasting panel builder (demand vs. arrivals).

Reads either a PrideLogix history exchange file (`pridelogix.history.1`) or an active working
database read-only. Strictly filters every input by `recorded_at <= cutoff` and excludes outbound
rows, contact details, OMS references, free-text notes, and hidden simulator workloads.
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from pridelogix.backend.history.schema import HISTORY_CONTRACT, LOCAL_TZ, parse_aware_ts, to_utc_iso
from pridelogix.inbound import estimate as ref_estimate

METRICS = ("containers", "lorries", "pallets", "cartons", "hours")
TARGETS = ("request", "arrival")


def shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    y, m0 = divmod(total, 12)
    return y, m0 + 1


def month_cutoff(year: int, month: int, closed_days: set[str] | None = None) -> datetime:
    """Formal monthly issue cutoff: closing instant of the last open day before `year-month-01`."""
    closed = closed_days or set()
    d = date(year, month, 1) - timedelta(days=1)
    while d.weekday() == 6 or d.isoformat() in closed:
        d -= timedelta(days=1)
    close_h = 16 if d.weekday() == 5 else 18
    return datetime(d.year, d.month, d.day, close_h, 0, tzinfo=LOCAL_TZ)


def _is_exchange_db(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT name FROM sqlite_schema WHERE type='table' AND name='metadata'"
    ).fetchone()
    if not row:
        return False
    val = conn.execute("SELECT value FROM metadata WHERE key='contract'").fetchone()
    return bool(val and val[0] == HISTORY_CONTRACT)


def load_canonical_events(source: Path) -> dict[str, Any]:
    """Load strictly public, non-PII inbound records from either an exchange DB or working app DB."""
    src = Path(source).resolve(strict=True)
    with closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        if _is_exchange_db(conn):
            customers = {
                r["id"]: {
                    "customer_id": r["id"],
                    "created_at_utc": to_utc_iso(parse_aware_ts(r["created_at"])),
                    "segment": r["segment"],
                }
                for r in conn.execute("SELECT id, created_at, segment FROM customers ORDER BY id")
            }
            preferences = [
                {
                    "customer_id": r["customer_id"],
                    "revision": int(r["revision"]),
                    "recorded_at_utc": to_utc_iso(parse_aware_ts(r["recorded_at"])),
                    "preferred_weekday": r["preferred_weekday"],
                    "arrival_preference": r["arrival_preference"],
                    "typical_vehicle": r["typical_vehicle"],
                    "typical_cargo": r["typical_cargo"],
                    "lead_days": r["lead_days"],
                }
                for r in conn.execute("SELECT * FROM customer_preferences ORDER BY customer_id, revision")
            ]
            disruptions = [
                {
                    "day": r["day"],
                    "kind": r["kind"],
                    "scope": r["scope"],
                    "customer_id": r["customer_id"],
                    "demand_factor": float(r["demand_factor"]),
                    "closed": bool(r["closed"]),
                    "recorded_at_utc": to_utc_iso(parse_aware_ts(r["recorded_at"])),
                }
                for r in conn.execute("SELECT * FROM calendar_events ORDER BY day, id")
            ]
            weekly_defaults = {
                int(r["weekday"]): (0 if r["closed"] else int(r["headcount"]))
                for r in conn.execute("SELECT weekday, headcount, closed FROM weekly_roster_defaults")
            }
            roster_overrides = {
                r["day"]: {
                    "headcount": int(r["headcount"]),
                    "recorded_at_utc": to_utc_iso(parse_aware_ts(r["recorded_at"])),
                }
                for r in conn.execute("SELECT day, headcount, recorded_at FROM roster_overrides")
            }
            events_by_req: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for r in conn.execute("SELECT * FROM request_events ORDER BY recorded_at, id"):
                events_by_req[r["request_id"]].append({
                    "kind": r["kind"],
                    "service_day": r["service_day"],
                    "recorded_at_utc": to_utc_iso(parse_aware_ts(r["recorded_at"])),
                    "effective_at_utc": to_utc_iso(parse_aware_ts(r["effective_at"])),
                })
            arrivals_by_req = {
                r["request_id"]: {
                    "occurred_at": parse_aware_ts(r["occurred_at"]).astimezone(LOCAL_TZ),
                    "occurred_at_utc": to_utc_iso(parse_aware_ts(r["occurred_at"])),
                    "recorded_at_utc": to_utc_iso(parse_aware_ts(r["recorded_at"])),
                }
                for r in conn.execute("SELECT request_id, occurred_at, recorded_at FROM arrivals")
            }
            quants_by_req: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for r in conn.execute("SELECT * FROM cargo_quantities ORDER BY recorded_at, id"):
                quants_by_req[r["request_id"]].append({
                    "kind": r["kind"],
                    "quantity": r["quantity"],
                    "unit": r["unit"],
                    "recorded_at_utc": to_utc_iso(parse_aware_ts(r["recorded_at"])),
                })
            crew_dur_by_req: dict[str, float] = defaultdict(float)
            for r in conn.execute("SELECT request_id, stage, worker_ids, start_at, end_at FROM crew_intervals"):
                if r["stage"] == "buffer":
                    continue
                w = len(json.loads(r["worker_ids"]))
                dur_min = (parse_aware_ts(r["end_at"]) - parse_aware_ts(r["start_at"])).total_seconds() / 60.0
                if w > 0 and dur_min > 0:
                    crew_dur_by_req[r["request_id"]] += dur_min * ((w / 4.0) ** 0.65)
            requests = []
            for r in conn.execute("SELECT * FROM requests ORDER BY submitted_at, id"):
                if r["direction"] != "inbound":
                    continue
                rid = r["id"]
                fixed, work = ref_estimate(r["vehicle_format"], r["cargo_type"])
                sub_dt = parse_aware_ts(r["submitted_at"]).astimezone(LOCAL_TZ)
                requests.append({
                    "request_id": rid,
                    "customer_id": r["customer_id"],
                    "match_links": [],
                    "requested_day": r["requested_day"],
                    "submitted_at_utc": to_utc_iso(sub_dt),
                    "recorded_at_utc": to_utc_iso(parse_aware_ts(r["recorded_at"])),
                    "lead_days": max(0, (date.fromisoformat(r["requested_day"]) - sub_dt.date()).days),
                    "vehicle_type": r["vehicle_type"],
                    "vehicle_format": r["vehicle_format"],
                    "cargo_type": r["cargo_type"],
                    "arrival_preference": r["arrival_preference"],
                    "estimated_quantity": r["estimated_quantity"],
                    "estimated_unit": r["estimated_unit"],
                    "ref_hours": (fixed + work) / 60.0,
                    "events": events_by_req.get(rid, []),
                    "arrival": arrivals_by_req.get(rid),
                    "quantities": quants_by_req.get(rid, []),
                    "observed_4w_minutes": crew_dur_by_req.get(rid),
                })
        else:
            customers = {
                r["id"]: {
                    "customer_id": r["id"],
                    "created_at_utc": to_utc_iso(parse_aware_ts(r["created_at"])),
                    "segment": r["segment"],
                }
                for r in conn.execute("SELECT id, created_at, segment FROM customers ORDER BY id")
            }
            preferences = [
                {
                    "customer_id": r["customer_id"],
                    "revision": int(r["revision"]),
                    "recorded_at_utc": to_utc_iso(parse_aware_ts(r["recorded_at"])),
                    "preferred_weekday": r["preferred_weekday"],
                    "arrival_preference": r["arrival_preference"],
                    "typical_vehicle": r["typical_vehicle"],
                    "typical_cargo": r["typical_cargo"],
                    "lead_days": r["lead_days"],
                }
                for r in conn.execute("SELECT * FROM customer_preferences ORDER BY customer_id, revision")
            ]
            disruptions = [
                {
                    "day": r["day"],
                    "kind": r["kind"],
                    "scope": r["scope"],
                    "customer_id": r["customer_id"],
                    "demand_factor": float(r["demand_factor"]),
                    "closed": bool(r["closed"]),
                    "recorded_at_utc": to_utc_iso(parse_aware_ts(r["recorded_at"])),
                }
                for r in conn.execute("SELECT * FROM calendar_disruptions ORDER BY day, id")
            ]
            weekly_defaults = {
                int(r["weekday"]): (0 if r["closed"] else int(r["headcount"]))
                for r in conn.execute("SELECT weekday, headcount, closed FROM weekly_roster_defaults")
            }
            roster_overrides = {
                r["day"]: {
                    "headcount": int(r["headcount"]),
                    "recorded_at_utc": to_utc_iso(parse_aware_ts(r["recorded_at"])),
                }
                for r in conn.execute("SELECT day, headcount, recorded_at FROM roster_overrides")
            }
            links_by_req: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for r in conn.execute(
                "SELECT request_id, status, resolved_customer_id, reviewed_at, recorded_at FROM customer_match_reviews ORDER BY COALESCE(reviewed_at, recorded_at), id"
            ):
                links_by_req[r["request_id"]].append({
                    "status": r["status"],
                    "resolved_customer_id": r["resolved_customer_id"],
                    "known_utc": to_utc_iso(parse_aware_ts(r["reviewed_at"] or r["recorded_at"])),
                })
            outcomes_by_req: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for r in conn.execute(
                "SELECT request_id, outcome, target_day, recorded_at, effective_at FROM manager_request_outcomes ORDER BY id"
            ):
                outcomes_by_req[r["request_id"]].append({
                    "kind": r["outcome"],
                    "service_day": r["target_day"],
                    "recorded_at_utc": to_utc_iso(parse_aware_ts(r["recorded_at"])),
                    "effective_at_utc": to_utc_iso(parse_aware_ts(r["effective_at"] or r["recorded_at"])),
                })
            arrivals_by_bk = {
                r["booking_id"]: {
                    "occurred_at": parse_aware_ts(r["occurred_at"]).astimezone(LOCAL_TZ),
                    "occurred_at_utc": to_utc_iso(parse_aware_ts(r["occurred_at"])),
                    "recorded_at_utc": to_utc_iso(parse_aware_ts(r["written_at"])),
                }
                for r in conn.execute("SELECT booking_id, occurred_at, written_at FROM manager_events WHERE event='arrival'")
            }
            quants_by_req = defaultdict(list)
            for r in conn.execute("SELECT request_id, kind, quantity, unit, recorded_at FROM cargo_quantities ORDER BY recorded_at, id"):
                quants_by_req[r["request_id"]].append({
                    "kind": r["kind"],
                    "quantity": r["quantity"],
                    "unit": r["unit"],
                    "recorded_at_utc": to_utc_iso(parse_aware_ts(r["recorded_at"])),
                })
            crew_dur_by_bk: dict[str, float] = defaultdict(float)
            for r in conn.execute("SELECT booking_id, stage, worker_ids, start_at, end_at FROM crew_assignment_intervals WHERE planned=0"):
                if r["stage"] == "buffer":
                    continue
                w = len(json.loads(r["worker_ids"]))
                dur_min = (parse_aware_ts(r["end_at"]) - parse_aware_ts(r["start_at"])).total_seconds() / 60.0
                if w > 0 and dur_min > 0:
                    crew_dur_by_bk[r["booking_id"]] += dur_min * ((w / 4.0) ** 0.65)
            requests = []
            for r in conn.execute(
                """SELECT id, requested_day, status, created_at, payload, booking_id, customer_id,
                          vehicle_type, vehicle_format, cargo_type, quantity, quantity_unit
                   FROM manager_requests ORDER BY requested_day, id"""
            ):
                payload = json.loads(r["payload"])
                if payload.get("direction", "inbound") != "inbound":
                    continue
                rid = r["id"]
                vtype = r["vehicle_type"] or payload.get("vehicle_type") or "container"
                vfmt = r["vehicle_format"] or payload.get("vehicle_format") or ("truck_lorry" if vtype == "lorry" else "40ft")
                cargo = r["cargo_type"] or (payload.get("load") or {}).get("cargo") or "loose"
                fixed, work = ref_estimate(vfmt, cargo)
                rec_ts = r["created_at"] or f"{r['requested_day']}T08:00:00+08:00"
                sub_dt = parse_aware_ts(rec_ts).astimezone(LOCAL_TZ)
                requests.append({
                    "request_id": rid,
                    "customer_id": r["customer_id"],
                    "match_links": links_by_req.get(rid, []),
                    "requested_day": r["requested_day"],
                    "submitted_at_utc": to_utc_iso(sub_dt),
                    "recorded_at_utc": to_utc_iso(sub_dt),
                    "lead_days": max(0, (date.fromisoformat(r["requested_day"]) - sub_dt.date()).days),
                    "vehicle_type": vtype,
                    "vehicle_format": vfmt,
                    "cargo_type": cargo,
                    "arrival_preference": payload.get("arrival_preference", "not_sure"),
                    "estimated_quantity": r["quantity"],
                    "estimated_unit": r["quantity_unit"],
                    "ref_hours": (fixed + work) / 60.0,
                    "events": outcomes_by_req.get(rid, []),
                    "arrival": arrivals_by_bk.get(r["booking_id"]) if r["booking_id"] else None,
                    "quantities": quants_by_req.get(rid, []),
                    "observed_4w_minutes": crew_dur_by_bk.get(r["booking_id"]) if r["booking_id"] else None,
                })

    return {
        "customers": customers,
        "preferences": preferences,
        "disruptions": disruptions,
        "weekly_defaults": weekly_defaults,
        "roster_overrides": roster_overrides,
        "requests": requests,
    }


def _customer_at_cutoff(req: dict[str, Any], cutoff_utc: str, known_customers: set[str]) -> str:
    cid = req["customer_id"]
    for ml in req.get("match_links", ()):
        if ml["known_utc"] <= cutoff_utc:
            if ml["status"] in ("linked", "new_customer"):
                cid = ml["resolved_customer_id"]
            elif ml["status"] == "unresolved":
                cid = None
    return cid if (cid is not None and cid in known_customers) else "NEW"


def _quantity_at_cutoff(req: dict[str, Any], cutoff_utc: str) -> tuple[float, str | None, bool]:
    actual = None
    estimate = None
    for q in req["quantities"]:
        if q["recorded_at_utc"] <= cutoff_utc and q["quantity"] is not None:
            if q["kind"] in ("actual", "correction"):
                actual = (float(q["quantity"]), q["unit"], True)
            elif q["kind"] == "estimate" and estimate is None:
                estimate = (float(q["quantity"]), q["unit"], False)
    if actual is not None:
        return actual
    if estimate is not None:
        return estimate
    if req["estimated_quantity"] is not None and req["recorded_at_utc"] <= cutoff_utc:
        return float(req["estimated_quantity"]), req["estimated_unit"], False
    return 0.0, None, False


def _status_and_service_at_cutoff(req: dict[str, Any], cutoff_utc: str) -> tuple[str, str]:
    status = "pending"
    service_day = req["requested_day"]
    for ev in req["events"]:
        if ev["recorded_at_utc"] > cutoff_utc:
            continue
        k = ev["kind"]
        if k in ("confirmed", "postponed", "rescheduled"):
            status = "confirmed"
            if ev.get("service_day"):
                service_day = ev["service_day"]
        elif k == "waitlisted" and status != "confirmed":
            status = "waitlisted"
        elif k == "rejected":
            status = "rejected"
        elif k == "cancelled":
            status = "cancelled"
        elif k == "no_show":
            status = "no_show"
    return status, service_day


def build_monthly_panel(
    canonical: dict[str, Any],
    *,
    months: list[str] | None = None,
    min_history: int = 3,
    as_of_override: dict[str, datetime] | None = None,
) -> pd.DataFrame:
    """Build strictly causal calendar-dated customer & warehouse panel for `request` and `arrival` targets."""
    reqs = canonical["requests"]
    if months is None:
        all_months = sorted({r["requested_day"][:7] for r in reqs})
        if not all_months:
            return pd.DataFrame()
        y0, m0 = map(int, all_months[0].split("-"))
        y1, m1 = map(int, all_months[-1].split("-"))
        months = []
        cur_y, cur_m = y0, m0
        while (cur_y, cur_m) <= (y1, m1):
            months.append(f"{cur_y:04d}-{cur_m:02d}")
            cur_y, cur_m = shift_month(cur_y, cur_m, 1)

    closed_all = {d["day"] for d in canonical["disruptions"] if d["scope"] == "warehouse" and d["closed"]}
    far_future_utc = "9999-12-31T23:59:59+00:00"
    all_cids = set(canonical["customers"].keys())

    def aggregate_buckets(cutoff_utc: str, target: str, known_cids: set[str]):
        buckets = defaultdict(lambda: np.zeros(5, dtype=float))
        rejected_days_by_m: dict[str, set[str]] = defaultdict(set)
        for r in reqs:
            if r["recorded_at_utc"] > cutoff_utc:
                continue
            status, _ = _status_and_service_at_cutoff(r, cutoff_utc)
            if status in ("rejected", "waitlisted"):
                rejected_days_by_m[r["requested_day"][:7]].add(r["requested_day"])
            if target == "arrival":
                arr = r["arrival"]
                if arr is None or arr["recorded_at_utc"] > cutoff_utc or arr["occurred_at_utc"] > cutoff_utc:
                    continue
                m_str = arr["occurred_at"].strftime("%Y-%m")
            else:
                m_str = r["requested_day"][:7]
            qty, unit, _ = _quantity_at_cutoff(r, cutoff_utc)
            entity = _customer_at_cutoff(r, cutoff_utc, known_cids)
            for key in ("ALL", entity):
                a = buckets[key, m_str]
                a[0 if r["vehicle_type"] == "container" else 1] += 1.0
                if unit == "pallets":
                    a[2] += qty
                elif unit == "cartons":
                    a[3] += qty
                a[4] += r["ref_hours"]
        return buckets, rejected_days_by_m

    rows: list[dict[str, Any]] = []
    for m_idx, m_str in enumerate(months):
        yr, mo = map(int, m_str.split("-"))
        cutoff_dt = (as_of_override or {}).get(m_str) or month_cutoff(yr, mo, closed_all)
        cutoff_utc = to_utc_iso(cutoff_dt)
        known_cids = {cid for cid, c in canonical["customers"].items() if c["created_at_utc"] <= cutoff_utc}

        announced_closures = sum(
            1 for d in canonical["disruptions"]
            if d["day"].startswith(m_str) and d["scope"] == "warehouse" and d["closed"] and d["recorded_at_utc"] <= cutoff_utc
        )
        prev_y, prev_m = shift_month(yr, mo, -1)
        prev_str = f"{prev_y:04d}-{prev_m:02d}"
        ly_str = f"{yr - 1:04d}-{mo:02d}"
        prior_3 = [f"{shift_month(yr, mo, -k)[0]:04d}-{shift_month(yr, mo, -k)[1]:02d}" for k in (1, 2, 3)]
        prior_months = months[:m_idx]

        pref_by_cust: dict[str, dict[str, Any]] = {}
        for pr in canonical["preferences"]:
            if pr["recorded_at_utc"] <= cutoff_utc:
                pref_by_cust[pr["customer_id"]] = pr

        for target in TARGETS:
            past, rej_days = aggregate_buckets(cutoff_utc, target, known_cids)
            actual, _ = aggregate_buckets(far_future_utc, target, all_cids)

            adv = defaultdict(lambda: np.zeros(3, dtype=float))
            for r in reqs:
                if r["recorded_at_utc"] > cutoff_utc:
                    continue
                st, sday = _status_and_service_at_cutoff(r, cutoff_utc)
                if target == "request":
                    if r["requested_day"][:7] != m_str:
                        continue
                else:
                    if st != "confirmed" or sday[:7] != m_str:
                        continue
                entity = _customer_at_cutoff(r, cutoff_utc, known_cids)
                for key in ("ALL", entity):
                    a = adv[key]
                    a[0 if r["vehicle_type"] == "container" else 1] += 1.0
                    a[2] += r["ref_hours"]

            for key in ["ALL", "NEW", *sorted(known_cids)]:
                if key in canonical["customers"]:
                    c_created_m = parse_aware_ts(canonical["customers"][key]["created_at_utc"]).astimezone(LOCAL_TZ).strftime("%Y-%m")
                    hist_months = [pm for pm in prior_months if pm >= c_created_m]
                else:
                    hist_months = prior_months
                history_vals = [past[key, pm] for pm in hist_months]
                positive = [i for i, v in enumerate(history_vals) if (v[0] + v[1]) > 0]
                prev_v = past[key, prev_str]
                avg3 = (
                    np.mean([past[key, pm] for pm in prior_3 if pm in hist_months], axis=0)
                    if any(pm in hist_months for pm in prior_3)
                    else np.zeros(5)
                )
                hist_mean = np.mean(history_vals, axis=0) if history_vals else np.zeros(5)
                ly_v = past[key, ly_str]
                obs = actual[key, m_str]
                pref = pref_by_cust.get(key, {})

                row: dict[str, Any] = {
                    "target": target,
                    "entity": key,
                    "month": m_str,
                    "month_index": m_idx,
                    "cutoff": cutoff_dt.isoformat(),
                    "cutoff_utc": cutoff_utc,
                    "segment": (
                        "warehouse" if key == "ALL"
                        else ("cold" if key == "NEW" or len(hist_months) < min_history else "established")
                    ),
                    "x_month": mo,
                    "x_month_sin": float(np.sin(2 * np.pi * mo / 12.0)),
                    "x_month_cos": float(np.cos(2 * np.pi * mo / 12.0)),
                    "x_age": len(hist_months),
                    "x_pool": int(key == "NEW"),
                    "x_frequency": len(positive) / max(1, len(hist_months)),
                    "x_recency": (len(hist_months) - positive[-1]) if positive else 25,
                    "x_advance_containers": adv[key][0],
                    "x_advance_lorries": adv[key][1],
                    "x_advance_hours": adv[key][2],
                    "x_announced_closures": announced_closures,
                    "x_full_days_prev": len(rej_days.get(prev_str, set())),
                    "x_pref_lead_days": float(pref.get("lead_days") or 0),
                    "x_pref_container": int(pref.get("typical_vehicle") == "container"),
                    "y_any": int((obs[0] + obs[1]) > 0),
                }
                for prefix, vec in (
                    ("x_lag", prev_v),
                    ("x_avg3", avg3),
                    ("x_mean", hist_mean),
                    ("x_year", ly_v),
                    ("y", obs),
                ):
                    for m_name, val in zip(METRICS, vec):
                        row[f"{prefix}_{m_name}"] = float(val)
                rows.append(row)

    return pd.DataFrame(rows)
