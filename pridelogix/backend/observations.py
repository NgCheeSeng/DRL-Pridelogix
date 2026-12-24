"""Shared public features for transfer inference, offline previews and the live clock."""
from calendar import monthrange
from datetime import date, datetime
from typing import Any

from pridelogix.inbound import estimate as ref_estimate
from pridelogix.pilot import due_at, lorry_outcome, weighted_hours
from website_deployment.simulation_rules import SimulationRules
from .history.schema import LOCAL_TZ, parse_aware_ts


def _next_open_days(start: date, count: int, rules: SimulationRules) -> list[date]:
    result: list[date] = []
    cur = start
    while len(result) < count:
        nxt = rules.next_working_day(cur)
        if not nxt:
            break
        cur = date.fromisoformat(nxt)
        result.append(cur)
    return result


def build_observation(
    snap: dict[str, Any],
    day: date,
    as_of: datetime,
    cap: int,
    limit: int,
    phase: str,
    committed: int,
    absent: int,
    offered: int,
    pool: int,
    monthly_fc: dict[str, Any],
    rules: SimulationRules,
    obs_names: list[str],
    k_scale: float,
    yard_capacity: int = 3,
    alpha: float = 0.65,
    min_bound: int = 0,
) -> tuple[dict[str, float], dict[str, Any]]:
    """Build strictly causal public observation vector (43- or 45-feature contracts) from `as_of` state."""
    day_s = day.isoformat()
    next_open = _next_open_days(day, 2, rules)
    through_s = next_open[-1].isoformat() if next_open else day_s
    morning = phase == "REVISE"
    shift_h = 8 if day.weekday() == 5 else 10

    p: dict[str, float] = dict.fromkeys(obs_names, 0.0)
    p.update(
        phase=float(int(morning)),
        cap=float(cap),
        limit=float(limit),
        weekday=float(day.weekday()),
        month=float(day.month),
        hours=float(shift_h),
        disclosed=float(int(morning)),
        committed=float(committed),
        attending=float(max(0, committed - absent)),
        absent=float(absent),
        offered=float(min(offered, pool)),
        monthly_containers=float(monthly_fc["containers"]),
        monthly_lorries=float(monthly_fc["lorries"]),
        monthly_p50=float(monthly_fc["p50"]),
        monthly_p90=float(monthly_fc["p90"]),
        oldest_slack=2880.0,
        busy=float(int(monthly_fc["regime"] == "busy")),
        quiet=float(int(monthly_fc["regime"] == "quiet")),
        remaining_days=float(
            sum(rules.is_open(day.replace(day=i)) for i in range(day.day, monthrange(day.year, day.month)[1] + 1))
        ),
    )
    if "min_bound" in p:
        p["min_bound"] = float(min_bound)
    if "reserve_pool" in p:
        p["reserve_pool"] = float(pool)

    confirmed_today_c = 0
    confirmed_today_l = 0
    backlog_orders = 0
    accrued = 0.0

    for req in snap["requests"]:
        if req["status"] != "confirmed":
            continue
        sday = req["service_day"]
        if sday > through_s:
            continue
        truck = req["vehicle_type"] == "lorry"
        vfmt = req["vehicle_format"] or ("truck_lorry" if truck else "40ft")
        fixed, work = ref_estimate(vfmt, req["cargo_type"] or "loose")
        total_h = (fixed + work) / 60.0

        arr = req.get("arrival")
        if not arr:
            if sday == day_s:
                group = "today"
                if truck:
                    confirmed_today_l += 1
                else:
                    confirmed_today_c += 1
            elif sday > day_s:
                group = "next"
            else:
                group = "delayed"
            p[group + ("_lorries" if truck else "_containers")] += 1.0
            p[group + "_hours"] += total_h
            if group == "today":
                p["est_fixed"] += fixed
                p["est_work"] += work
            continue

        gate = parse_aware_ts(arr["occurred_at"]).astimezone(LOCAL_TZ)
        if gate.strftime("%Y-%m") == day_s[:7]:
            p["month_to_date"] += total_h
        yev = req.get("yard_events") or {}
        if truck:
            unl = parse_aware_ts(yev["unloading_finish"]["occurred_at"]).astimezone(LOCAL_TZ) if "unloading_finish" in yev else None
            outcome = lorry_outcome(gate, unl, as_of)
            accrued += outcome["driver_minutes"]
            if outcome["assumed"] or unl is not None:
                continue
            p["oldest_lorry"] = max(p["oldest_lorry"], outcome["driver_minutes"])
        else:
            if "empty_collection" not in yev:
                p["yard"] += 1.0
            if "stock_visible" in yev:
                continue
            slack = (due_at(gate, "container", rules) - as_of).total_seconds() / 60.0
            p["oldest_slack"] = min(slack, p["oldest_slack"])
            if slack < 0:
                p["overdue"] += 1.0
            elif slack <= 2880:
                p["due24" if slack <= 1440 else "due48"] += 1.0

        backlog_orders += 1
        setup_done = 0.0
        work_done = 0.0
        for iv in req.get("crew_intervals", ()):
            if iv["stage"] == "buffer":
                continue
            w_cnt = len(iv["worker_ids"])
            dur = (parse_aware_ts(iv["end_at"]) - parse_aware_ts(iv["start_at"])).total_seconds() / 60.0
            if iv["stage"] == "setup":
                setup_done += dur
            elif w_cnt > 0:
                work_done += dur * ((w_cnt / 4.0) ** alpha)
        if "unloading_finish" in yev:
            setup_done = fixed
            work_done = max(work_done, work * 0.72)
        p["backlog_fixed"] += max(0.0, fixed - setup_done)
        p["backlog_work"] += max(1.0, work - work_done)

    p["outside"] = max(0.0, p["yard"] - yard_capacity)
    p["yard"] = min(p["yard"], float(yard_capacity))

    for sd in snap["staffing_decisions"]:
        if sd["phase"] == "REVISE" and sd["service_day"] <= as_of.astimezone(LOCAL_TZ).date().isoformat():
            if sd["attending"] is not None and sd["called"] is not None:
                d_sd = date.fromisoformat(sd["service_day"])
                accrued += 6.0 * weighted_hours(8 if d_sd.weekday() == 5 else 10, sd["attending"], sd["called"])
    p["accrued"] = accrued / (accrued + k_scale)

    summary = {
        "confirmed_containers": confirmed_today_c,
        "confirmed_lorries": confirmed_today_l,
        "backlog_orders": backlog_orders,
        "today_ref_hours": round(p["today_hours"], 2),
        "backlog_ref_hours": round((p["backlog_fixed"] + p["backlog_work"]) / 60.0, 2),
        "fixed_minutes": p["est_fixed"] + p["backlog_fixed"],
        "work_minutes": p["est_work"] + p["backlog_work"],
    }
    return p, summary
