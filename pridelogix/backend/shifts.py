"""Manager daily and weekly views of disclosed inbound orders and shift completeness."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from pridelogix.pilot import monday
from website_deployment.simulation_rules import SimulationRules

from .capacity import assess_shift
from .crew_scheduler import ScheduleResult
from .database import connect
from .history import snapshot_as_of
from .history.runtime import get_state
from .history.schema import LOCAL_TZ
from .transactions import day_revision
from .working_day import is_completed, roster_limit, shift_minutes


def _roster_estimates(day: date, plan: ScheduleResult) -> dict[str, list[dict]]:
    """Reuse the independently checked roster plan. A preview never records attendance or work."""
    estimates = defaultdict(list)
    if plan.verified and plan.feasible:
        opening = datetime.combine(day, time(8), tzinfo=LOCAL_TZ)
        for interval in plan.intervals:
            if interval.stage == "buffer":
                continue
            estimates[interval.booking_id].append({
                "stage": interval.stage,
                "workers": len(interval.worker_ids),
                "start_at": (opening + timedelta(minutes=interval.start_min)).isoformat(),
                "finish_at": (opening + timedelta(minutes=interval.end_min)).isoformat(),
            })
    return estimates


def _order_stage(order: dict[str, Any]) -> tuple[str, list[str], str | None]:
    arrival = order["arrival"]
    yard = order["yard_events"]
    unload = yard.get("unloading_finish")
    if is_completed(order):
        return "completed", [], None
    if unload:
        return "checking_putaway", ["completed"], "stock_visible"
    if arrival:
        return "arrived", ["completed"], "unloading_finish"
    return "expected", ["arrived", "reschedule", "cancelled"], None


def _shift_order(order: dict[str, Any], risk: dict | None, estimate: list[dict]) -> dict[str, Any]:
    arrival = order["arrival"]
    yard = order["yard_events"]
    unload = yard.get("unloading_finish")
    stage, actions, milestone = _order_stage(order)

    fields = (
        "booking_id", "request_id", "reference", "client_name", "customer_id", "vehicle_type",
        "vehicle_format", "cargo_type", "arrival_preference", "eta", "urgent",
        "estimated_quantity", "estimated_unit", "actual_quantity", "actual_unit",
    )
    return {
        **{key: order[key] for key in fields},
        "stage": stage, "permitted_actions": actions, "next_complete_stage": milestone,
        "arrived_at": arrival["occurred_at"] if arrival else None,
        "unloading_finished_at": unload["occurred_at"] if unload else None,
        "stock_visible_at": yard.get("stock_visible", {}).get("occurred_at"),
        "roster_estimate": estimate,
        "at_risk": risk,
    }


def shift_work_projection(db_path: Path, day: date, now_myt: datetime) -> dict[str, Any]:
    """Side-effect-free, strictly causal manager Shift Work view showing orders, stages, risks, and 4 actions."""
    day_s = day.isoformat()
    wk_s = monday(day).isoformat()
    with closing(connect(db_path, readonly=True)) as conn:
        conn.execute("BEGIN")
        snap = snapshot_as_of(conn, now_myt)
        cap, cap_source = roster_limit(snap, day)
        rev = day_revision(conn, day_s)
        plan, at_risk = assess_shift(conn, day, now_myt, snapshot=snap)
        estimates = _roster_estimates(day, plan) if day >= now_myt.date() else {}
        at_risk_by_bk = {r["booking_id"]: r for r in at_risk}
        cv = get_state(conn, "change_version", {"version": 0})["version"]
        opening_status = get_state(conn, f"opening_status:{day_s}")
        counts = Counter((a["role"], a["status"]) for a in snap["attendance"] if a["day"] == day_s)
        attendance = {
            "regular_present": counts["regular", "present"],
            "regular_absent": counts["regular", "absent"],
            "reserves_offered": counts["reserve", "offered"],
        }
        reserve_pool = int(snap["reserve_pools"][wk_s]["workers"]) if wk_s in snap["reserve_pools"] else 0
        orders = [
            _shift_order(order, at_risk_by_bk.get(order["booking_id"]), estimates.get(order["booking_id"], []))
            for order in snap["requests"] if order["status"] == "confirmed"
            and order["booking_id"] and order["service_day"] == day_s
        ]
        staffing_rows = [
            {**{k: decision[k] for k in ("phase", "revision", "cap", "final", "absent", "offered",
                                          "policy", "reason", "recorded_at")},
             "recommended": decision["recommendation"], "applied": decision["approved"]}
            for decision in snap["staffing_decisions"] if decision["service_day"] == day_s
        ]

    return {
        "day": day_s,
        "as_of": now_myt.isoformat(),
        "business_day": now_myt.date().isoformat(),
        "revision": rev,
        "change_version": cv,
        "roster": {
            "headcount": cap,
            "source": cap_source,
            "shift_minutes": shift_minutes(day),
            "reserve_pool": reserve_pool,
        },
        "attendance": attendance,
        "opening_status": opening_status,
        "orders": orders,
        "at_risk_count": len(at_risk),
        "staffing_decisions": staffing_rows,
    }


def week_shift_projection(db_path: Path, anchor: date, now_myt: datetime) -> dict[str, Any]:
    """Side-effect-free Mon-Sun weekly completeness calendar view in one causal snapshot."""
    week_start = monday(anchor)
    week_end = week_start + timedelta(days=6)
    today = now_myt.date()

    with closing(connect(db_path, readonly=True)) as conn:
        conn.execute("BEGIN")
        snap = snapshot_as_of(conn, now_myt)
        closed_dates = {date.fromisoformat(d) for d in snap["closed_days"]}
        rules = SimulationRules(closed_dates=closed_dates)

        orders_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for req in snap["requests"]:
            if req["status"] == "confirmed" and req["booking_id"]:
                orders_by_day[req["service_day"]].append(req)

        decisions_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for sd in snap["staffing_decisions"]:
            decisions_by_day[sd["service_day"]].append(sd)

        days_out: list[dict[str, Any]] = []
        for offset in range(7):
            d = week_start + timedelta(days=offset)
            d_s = d.isoformat()
            is_closed = not rules.is_open(d)
            cap, _ = roster_limit(snap, d)
            day_orders = orders_by_day.get(d_s, [])
            at_risk_ids: set[str] = set()
            if not is_closed and day_orders and d >= today:
                _, risks = assess_shift(conn, d, now_myt, snapshot=snap)
                at_risk_ids = {r["booking_id"] for r in risks}

            latest_sd = decisions_by_day[d_s][-1] if decisions_by_day.get(d_s) else None
            applied = (
                latest_sd["final"] if latest_sd and latest_sd["final"] is not None
                else (latest_sd["approved"] if latest_sd else None)
            )
            policy = latest_sd["policy"] if latest_sd else None

            completed = active = expected = 0
            compact_orders = []
            for o in day_orders:
                stage, _, _ = _order_stage(o)
                if stage == "completed":
                    completed += 1
                elif stage in ("arrived", "checking_putaway"):
                    active += 1
                else:
                    expected += 1
                compact_orders.append({
                    "booking_id": o["booking_id"],
                    "reference": o["reference"] or o["booking_id"],
                    "client_name": o["client_name"] or "Unidentified",
                    "vehicle_format": o["vehicle_format"] or ("truck_lorry" if o["vehicle_type"] == "lorry" else "40ft"),
                    "cargo_type": o["cargo_type"] or "loose",
                    "stage": stage,
                    "at_risk": o["booking_id"] in at_risk_ids,
                    "urgent": bool(o["urgent"]),
                })

            days_out.append({
                "day": d_s,
                "weekday": d.strftime("%a"),
                "closed": is_closed,
                "is_today": d == today,
                "roster_headcount": 0 if is_closed else cap,
                "applied_workers": applied,
                "policy": policy,
                "completeness": {
                    "total": len(compact_orders),
                    "completed": completed,
                    "active": active,
                    "expected": expected,
                    "at_risk": len(at_risk_ids),
                },
                "orders": compact_orders,
            })

    return {
        "week_start": week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "business_day": today.isoformat(),
        "days": days_out,
    }
