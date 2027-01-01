"""Rolling 7-day operational outlook and next-calendar-month customer & warehouse summary.

Guarantees:
- Rolling 7 days covers tomorrow..+7 in Asia/Kuala_Lumpur (including closed Sundays/holidays).
- Never double-counts confirmed bookings against expected arrivals (`expected_additions = max(0, total - confirmed)`).
- Includes carried physical backlog exactly once (never counted both as expected arrival and backlog).
- Keeps next-month summary strictly scoped to 1..end of next calendar month without repeating overlapping 7-day totals.
- Separates stated customer preferences from observed behaviour.
- Accepts a Stage 3 CP-SAT feasibility callback when wired; otherwise labels staffing counts explicitly provisional.
"""
from __future__ import annotations

from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Callable

import numpy as np

from model.staffing.config import digest
from pridelogix.calendar import SimulationRules
from pridelogix.history.schema import LOCAL_TZ, parse_aware_ts
from pridelogix.inbound import estimate as ref_estimate, target_crew
from pridelogix.pilot import MINIMUM

DEFAULT_STAFF = (7, 7, 7, 7, 7, 5, 0)


def roster_limit(snapshot: dict[str, Any], day: date) -> tuple[int, str]:
    """A zero override is a deliberate limit. Never look up a newer roster during replay."""
    key = day.isoformat()
    if key in snapshot["roster_overrides"]:
        return int(snapshot["roster_overrides"][key]["headcount"]), "date_override"
    daily = snapshot.get("day_rosters", {}).get(key)
    if daily is not None:
        return daily, "day_roster"
    weekday = day.weekday()
    weekly = snapshot["weekly_defaults"].get(weekday)
    if weekly is not None:
        return (0 if weekly["closed"] else int(weekly["headcount"])), "weekly_default"
    return DEFAULT_STAFF[weekday], "warehouse_default"


def shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    y, m0 = divmod(total, 12)
    return y, m0 + 1


def _historical_weekday_arrival_rate(snap: dict[str, Any], as_of: datetime) -> tuple[dict[int, float], dict[int, float], int]:
    """Past-only average daily arrival count & reference hours by weekday from arrivals strictly before `as_of.date()`."""
    as_of_d = as_of.astimezone(LOCAL_TZ).date()
    by_day: dict[date, list[float]] = defaultdict(lambda: [0.0, 0.0])  # arrivals, ref_hours
    months_seen: set[str] = set()
    for req in snap["requests"]:
        arr = req.get("arrival")
        if not arr:
            continue
        occ = parse_aware_ts(arr["occurred_at"]).astimezone(LOCAL_TZ)
        if occ.date() >= as_of_d:
            continue
        months_seen.add(occ.strftime("%Y-%m"))
        vfmt = req["vehicle_format"] or ("truck_lorry" if req["vehicle_type"] == "lorry" else "40ft")
        fixed, work = ref_estimate(vfmt, req["cargo_type"] or "loose")
        by_day[occ.date()][0] += 1.0
        by_day[occ.date()][1] += (fixed + work) / 60.0

    if not by_day:
        return {wd: 0.0 for wd in range(7)}, {wd: 0.0 for wd in range(7)}, 0

    first_d = min(by_day)
    last_d = as_of_d - timedelta(days=1)
    closed_days = set(snap["closed_days"])
    wd_counts: dict[int, list[float]] = defaultdict(list)
    wd_hours: dict[int, list[float]] = defaultdict(list)
    cur = first_d
    while cur <= last_d:
        if cur.weekday() != 6 and cur.isoformat() not in closed_days:
            vals = by_day.get(cur, [0.0, 0.0])
            wd_counts[cur.weekday()].append(vals[0])
            wd_hours[cur.weekday()].append(vals[1])
        cur += timedelta(days=1)

    avg_cnt = {wd: (float(np.mean(wd_counts[wd])) if wd_counts[wd] else 0.0) for wd in range(7)}
    avg_hrs = {wd: (float(np.mean(wd_hours[wd])) if wd_hours[wd] else 0.0) for wd in range(7)}
    return avg_cnt, avg_hrs, len(months_seen)


def build_seven_day_outlook(
    snap: dict[str, Any],
    as_of: datetime,
    *,
    horizon_days: int = 7,
    feasibility_fn: Callable[[date, int, float, float, int], dict[str, Any]] | None = None,
    rules: SimulationRules | None = None,
) -> dict[str, Any]:
    """Produce rolling 7 calendar days starting tomorrow in MYT without double counting."""
    as_of_myt = as_of.astimezone(LOCAL_TZ)

    closed_set = {date.fromisoformat(d) for d in snap["closed_days"]}
    eff_rules = rules or SimulationRules(closed_dates=closed_set)
    wd_avg_cnt, wd_avg_hrs, history_months = _historical_weekday_arrival_rate(snap, as_of_myt)

    # Physical carried backlog onsite as of `as_of_myt` (counted ONCE on the first open day!)
    carried_ids: list[str] = []
    carried_fixed = 0.0
    carried_work = 0.0
    for req in snap["requests"]:
        if req["status"] != "confirmed":
            continue
        arr = req.get("arrival")
        if not arr:
            continue
        yev = req.get("yard_events") or {}
        if req["vehicle_type"] == "lorry":
            if "unloading_finish" in yev:
                continue
        else:
            if "stock_visible" in yev:
                continue
        carried_ids.append(req["request_id"])
        vfmt = req["vehicle_format"] or ("truck_lorry" if req["vehicle_type"] == "lorry" else "40ft")
        fixed, work = ref_estimate(vfmt, req["cargo_type"] or "loose")
        done_f = done_w = 0.0
        for iv in req.get("crew_intervals", ()):
            if iv["stage"] == "buffer":
                continue
            w = len(iv["worker_ids"])
            dur = (parse_aware_ts(iv["end_at"]) - parse_aware_ts(iv["start_at"])).total_seconds() / 60.0
            if iv["stage"] == "setup":
                done_f += dur
            elif w > 0:
                done_w += dur * ((w / 4.0) ** 0.65)
        if "unloading_finish" in yev:
            done_f, done_w = fixed, max(done_w, work * 0.72)
        carried_fixed += max(0.0, fixed - done_f)
        carried_work += max(1.0, work - done_w)

    # Confirmed unarrived bookings by service_day (an order that already arrived is in carried backlog, never here!)
    confirmed_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    delayed_unarrived: list[dict[str, Any]] = []
    today_s = as_of_myt.date().isoformat()
    for req in snap["requests"]:
        if req["status"] != "confirmed" or req.get("arrival") is not None:
            continue
        if req["service_day"] <= today_s:
            delayed_unarrived.append(req)
        else:
            confirmed_by_day[req["service_day"]].append(req)

    # Delayed unarrived orders (carried over midnight before arrival) attach ONCE to the first open day
    first_open_assigned = False
    days_out: list[dict[str, Any]] = []
    start_d = as_of_myt.date()

    for offset in range(1, horizon_days + 1):
        day = start_d + timedelta(days=offset)
        day_s = day.isoformat()
        is_closed = not eff_rules.is_open(day)
        cap, cap_source = roster_limit(snap, day)
        shift_h = 0 if is_closed else (8 if day.weekday() == 5 else 10)

        if is_closed:
            days_out.append({
                "day": day_s,
                "weekday": day.strftime("%a"),
                "closed": True,
                "confirmed_bookings": 0,
                "expected_additions": 0.0,
                "expected_total_arrivals": 0.0,
                "carried_backlog_orders": 0,
                "carried_workload_hours": 0.0,
                "confirmed_workload_hours": 0.0,
                "expected_workload_hours": 0.0,
                "roster_cap": 0,
                "roster_source": "closed",
                "workers_needed": 0,
                "shortfall": 0,
                "bay_conflict": False,
                "peak_reason": "Closed day",
                "estimate_mode": "closed",
            })
            continue

        day_bookings = list(confirmed_by_day.get(day_s, []))
        carried_here = 0
        c_fixed = 0.0
        c_work = 0.0
        if not first_open_assigned:
            first_open_assigned = True
            carried_here = len(carried_ids) + len(delayed_unarrived)
            c_fixed = carried_fixed
            c_work = carried_work
            for dreq in delayed_unarrived:
                vfmt = dreq["vehicle_format"] or ("truck_lorry" if dreq["vehicle_type"] == "lorry" else "40ft")
                f, w = ref_estimate(vfmt, dreq["cargo_type"] or "loose")
                c_fixed += f
                c_work += w

        b_fixed = 0.0
        b_work = 0.0
        for req in day_bookings:
            vfmt = req["vehicle_format"] or ("truck_lorry" if req["vehicle_type"] == "lorry" else "40ft")
            f, w = ref_estimate(vfmt, req["cargo_type"] or "loose")
            b_fixed += f
            b_work += w

        confirmed_cnt = len(day_bookings)
        forecast_total_cnt = wd_avg_cnt[day.weekday()]
        # Never double-count confirmed bookings against expected total arrivals!
        expected_total_cnt = max(float(confirmed_cnt), forecast_total_cnt)
        expected_additions = max(0.0, expected_total_cnt - float(confirmed_cnt))

        confirmed_hours = (b_fixed + b_work) / 60.0
        carried_hours = (c_fixed + c_work) / 60.0
        avg_unit_hours = (wd_avg_hrs[day.weekday()] / wd_avg_cnt[day.weekday()]) if wd_avg_cnt[day.weekday()] > 0 else 4.0
        add_hours = expected_additions * avg_unit_hours
        # Total expected workload = max(confirmed, forecast_total) + distinct physical backlog once
        expected_hours = max(confirmed_hours, confirmed_hours + add_hours) + carried_hours

        total_fixed = b_fixed + c_fixed + expected_additions * 12.0
        total_work = b_work + c_work + max(0.0, add_hours * 60.0 - expected_additions * 12.0)

        if feasibility_fn is not None:
            feas = feasibility_fn(day, cap, total_fixed, total_work, shift_h * 60)
            workers_needed = int(feas["workers_needed"])
            bay_conflict = bool(feas.get("bay_conflict", False))
            estimate_mode = str(feas.get("mode", "cp_sat_verified"))
            shortfall = 0 if bay_conflict else max(0, workers_needed - cap)
        else:
            max_search = max(10, cap)
            raw_needed = target_crew(max_search, shift_h * 60, total_fixed, total_work) if (total_fixed + total_work) > 0 else 0
            # Detect pure single-bay serial saturation (even max crew cannot fit within shift)
            min_possible = total_fixed + total_work * ((4.0 / max_search) ** 0.65)
            bay_conflict = min_possible > shift_h * 60
            workers_needed = max(MINIMUM, raw_needed) if (total_fixed + total_work) > 0 else 0
            shortfall = 0 if bay_conflict else max(0, workers_needed - cap)
            estimate_mode = "provisional_workload"

        reasons = []
        if bay_conflict:
            reasons.append("Single-bay time conflict (adding staff cannot resolve bay bottleneck)")
        elif shortfall > 0:
            reasons.append(f"Staffing shortfall of {shortfall} worker(s) vs {cap_source} ({cap})")
        if carried_here > 0:
            reasons.append(f"{carried_here} carried order(s)")
        if confirmed_cnt > 0:
            reasons.append(f"{confirmed_cnt} confirmed booking(s)")
        if expected_additions >= 0.5:
            reasons.append(f"+{expected_additions:.1f} expected unbooked arrival(s)")
        if not reasons:
            reasons.append("Quiet expected workload")

        days_out.append({
            "day": day_s,
            "weekday": day.strftime("%a"),
            "closed": False,
            "confirmed_bookings": confirmed_cnt,
            "expected_additions": round(expected_additions, 2),
            "expected_total_arrivals": round(expected_total_cnt, 2),
            "carried_backlog_orders": carried_here,
            "carried_workload_hours": round(carried_hours, 2),
            "confirmed_workload_hours": round(confirmed_hours, 2),
            "expected_workload_hours": round(expected_hours, 2),
            "roster_cap": cap,
            "roster_source": cap_source,
            "workers_needed": workers_needed,
            "shortfall": shortfall,
            "bay_conflict": bay_conflict,
            "peak_reason": "; ".join(reasons),
            "estimate_mode": estimate_mode,
        })

    return {
        "as_of": as_of_myt.isoformat(),
        "timezone": "Asia/Kuala_Lumpur",
        "window_start": (start_d + timedelta(days=1)).isoformat(),
        "window_end": (start_d + timedelta(days=horizon_days)).isoformat(),
        "history_months": history_months,
        "fallback_label": "sparse_history_booking_based" if history_months < 3 else "historical_weekday_model",
        "days": days_out,
        "source_digest": digest({"as_of": as_of_myt.isoformat(), "days": days_out}),
    }


def build_next_month_outlook(
    snap: dict[str, Any],
    as_of: datetime,
    *,
    is_formal_issue: bool = False,
) -> dict[str, Any]:
    """Summarise the next calendar month (1..end) by customer and warehouse without repeating 7-day rows."""
    as_of_myt = as_of.astimezone(LOCAL_TZ)

    cur_d = as_of_myt.date()
    ny, nm = shift_month(cur_d.year, cur_d.month, 1)
    target_month = f"{ny:04d}-{nm:02d}"
    last_dom = monthrange(ny, nm)[1]
    period_start = f"{target_month}-01"
    period_end = f"{target_month}-{last_dom:02d}"

    # Aggregate strictly past completed months (< cur_d's month or <= as_of) per customer & warehouse
    # Note: strictly count each request ONCE by its arrival/requested month; never add 7-day outlook!
    prior_months_set: set[str] = set()
    cust_month_arr: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0.0])  # c, l, pal, ctn, h
    cust_obs_windows: dict[str, list[str]] = defaultdict(list)
    wh_month_hours: dict[str, float] = defaultdict(float)

    # Known already-confirmed advance bookings specifically inside target_month (1..last_dom)
    adv_by_cust: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0.0])
    for req in snap["requests"]:
        cid = req["customer_id"] or "UNIDENTIFIED"
        vfmt = req["vehicle_format"] or ("truck_lorry" if req["vehicle_type"] == "lorry" else "40ft")
        fixed, work = ref_estimate(vfmt, req["cargo_type"] or "loose")
        ref_h = (fixed + work) / 60.0
        qty = float(req["actual_quantity"] if req["actual_quantity"] is not None else (req["estimated_quantity"] or 0))
        unit = req["actual_unit"] or req["estimated_unit"]

        arr = req.get("arrival")
        if arr is not None:
            occ = parse_aware_ts(arr["occurred_at"]).astimezone(LOCAL_TZ)
            m_k = occ.strftime("%Y-%m")
            if m_k < target_month:
                prior_months_set.add(m_k)
                b = cust_month_arr[cid, m_k]
                b[0 if req["vehicle_type"] == "container" else 1] += 1.0
                if unit == "pallets":
                    b[2] += qty
                elif unit == "cartons":
                    b[3] += qty
                b[4] += ref_h
                wh_month_hours[m_k] += ref_h
                cust_obs_windows[cid].append("morning" if occ.hour < 12 else "afternoon")
        elif req["status"] == "confirmed" and req["service_day"][:7] == target_month:
            ab = adv_by_cust[cid]
            ab[0 if req["vehicle_type"] == "container" else 1] += 1.0
            if unit == "pallets":
                ab[2] += qty
            elif unit == "cartons":
                ab[3] += qty
            ab[4] += ref_h

    prior_months = sorted(prior_months_set)
    n_months = len(prior_months)

    all_entities = sorted(set(snap["customers"].keys()) | {"UNIDENTIFIED"})
    customer_rows: list[dict[str, Any]] = []
    tot_c = tot_l = tot_pal = tot_ctn = tot_h = 0.0

    for cid in all_entities:
        # Customer history across months since creation (include 0-delivery months!)
        if cid in snap["customers"]:
            c_start = parse_aware_ts(snap["customers"][cid]["created_at"]).astimezone(LOCAL_TZ).strftime("%Y-%m")
            c_months = [m for m in prior_months if m >= c_start]
            display_name = snap["customers"][cid]["metadata"].get("display_name", cid)
        else:
            c_months = prior_months
            display_name = "Unidentified / Anonymous"

        hist_vecs = [cust_month_arr[cid, m] for m in c_months]
        obs_m = len(c_months)
        cold_start = (cid == "UNIDENTIFIED") or (obs_m < 3)
        adv = adv_by_cust[cid]

        if hist_vecs:
            arr_mat = np.array(hist_vecs, dtype=float)
            pos_rate = float(np.mean((arr_mat[:, 0] + arr_mat[:, 1]) > 0))
            same_mo_vecs = [cust_month_arr[cid, m] for m in c_months if m.endswith(f"-{nm:02d}")]
            if same_mo_vecs:
                exp = 0.55 * np.mean(same_mo_vecs, axis=0) + 0.45 * np.mean(arr_mat, axis=0)
            else:
                exp = np.mean(arr_mat, axis=0)
        else:
            pos_rate = 1.0 if (adv[0] + adv[1]) > 0 else 0.15
            exp = np.zeros(5, dtype=float)

        # Never forecast below already-confirmed bookings in target_month (avoids double counting!)
        exp_c = max(float(exp[0]), float(adv[0]))
        exp_l = max(float(exp[1]), float(adv[1]))
        exp_pal = max(float(exp[2]), float(adv[2]))
        exp_ctn = max(float(exp[3]), float(adv[3]))
        exp_h = max(float(exp[4]), float(adv[4]))
        prob = max(pos_rate, 1.0 if (adv[0] + adv[1]) > 0 else 0.0)

        tot_c += exp_c
        tot_l += exp_l
        tot_pal += exp_pal
        tot_ctn += exp_ctn
        tot_h += exp_h

        pref = snap["preferences"].get(cid)
        obs_wins = cust_obs_windows.get(cid, [])
        obs_window_mode = (
            ("morning" if obs_wins.count("morning") >= obs_wins.count("afternoon") else "afternoon")
            if obs_wins else "insufficient_history"
        )

        customer_rows.append({
            "customer_id": cid,
            "display_name": display_name,
            "cold_start": cold_start,
            "history_months": obs_m,
            "delivery_probability": round(min(1.0, max(0.0, prob)), 3),
            "delivery_likelihood": "high" if prob >= 2 / 3 else ("medium" if prob >= 1 / 3 else "low"),
            "confirmed_in_month_containers": int(adv[0]),
            "confirmed_in_month_lorries": int(adv[1]),
            "expected_containers": round(exp_c, 2),
            "expected_lorries": round(exp_l, 2),
            "expected_pallets": round(exp_pal, 1),
            "expected_cartons": round(exp_ctn, 1),
            "expected_workload_hours": round(exp_h, 2),
            "stated_preference": {
                "preferred_weekday": pref["preferred_weekday"] if pref else None,
                "arrival_preference": pref["arrival_preference"] if pref else "not_sure",
                "typical_vehicle": pref["typical_vehicle"] if pref else None,
            },
            "observed_pattern": {
                "dominant_arrival_window": obs_window_mode,
                "observed_arrivals": len(obs_wins),
            },
        })

    customer_rows.sort(key=lambda r: (-r["expected_workload_hours"], -r["delivery_probability"], r["customer_id"]))

    wh_vals = np.array([wh_month_hours[m] for m in prior_months], dtype=float) if prior_months else np.array([tot_h])
    if len(wh_vals) >= 4:
        spread_low = max(0.5, float(np.quantile(wh_vals, 0.1) / max(1.0, float(np.median(wh_vals)))))
        spread_high = max(1.05, float(np.quantile(wh_vals, 0.9) / max(1.0, float(np.median(wh_vals)))))
        p10, p50, p90 = sorted((round(tot_h * spread_low, 2), round(tot_h, 2), round(tot_h * spread_high, 2)))
        q25, q75 = float(np.quantile(wh_vals, 0.25)), float(np.quantile(wh_vals, 0.75))
        regime = "busy" if tot_h > q75 else ("quiet" if tot_h < q25 else "normal")
        uncertainty_supported = True
    else:
        p10, p50, p90 = round(tot_h * 0.8, 2), round(tot_h, 2), round(tot_h * 1.25, 2)
        regime = "normal"
        uncertainty_supported = False

    # Count open days and announced disruptions inside target_month
    closed_in_month = sorted(
        d for d in snap["closed_days"] if d.startswith(target_month)
    )
    open_days_in_month = sum(
        1 for dom in range(1, last_dom + 1)
        if date(ny, nm, dom).weekday() != 6 and f"{target_month}-{dom:02d}" not in snap["closed_days"]
    )
    avg_daily_hours = round(tot_h / max(1, open_days_in_month), 2)

    v4_warehouse_arrival = {
        "scope": "warehouse",
        "target": "arrival",
        "entity_key": "ALL",
        "probability": 1.0 if (tot_c + tot_l) > 0 else 0.0,
        "containers": round(tot_c, 2),
        "lorries": round(tot_l, 2),
        "pallets": round(tot_pal, 1),
        "cartons": round(tot_ctn, 1),
        "hours": round(tot_h, 2),
        "p10": p10,
        "p50": p50,
        "p90": p90,
        "regime": regime,
    }

    return {
        "as_of": as_of_myt.isoformat(),
        "timezone": "Asia/Kuala_Lumpur",
        "target_month": target_month,
        "period_start": period_start,
        "period_end": period_end,
        "open_days": open_days_in_month,
        "announced_closures": closed_in_month,
        "history_months": n_months,
        "is_formal_issue": is_formal_issue,
        "issue_label": "formal_monthly_issue" if is_formal_issue else "provisional_preview",
        "uncertainty_supported": uncertainty_supported,
        "warehouse": {
            "expected_containers": round(tot_c, 2),
            "expected_lorries": round(tot_l, 2),
            "expected_pallets": round(tot_pal, 1),
            "expected_cartons": round(tot_ctn, 1),
            "reference_workload_hours": round(tot_h, 2),
            "avg_daily_reference_hours": avg_daily_hours,
            "p10_hours": p10,
            "p50_hours": p50,
            "p90_hours": p90,
            "regime": regime,
            "staffing_pressure": "high" if regime == "busy" else ("low" if regime == "quiet" else "moderate"),
        },
        "v4_monthly_arrival": v4_warehouse_arrival,
        "customers": customer_rows,
        "source_digest": digest({"as_of": as_of_myt.isoformat(), "target_month": target_month, "warehouse": v4_warehouse_arrival}),
    }
