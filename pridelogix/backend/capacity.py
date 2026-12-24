"""Admission and rescheduling evaluate the same disclosed commitments and bay constraints."""
from __future__ import annotations

import json
from calendar import monthrange
from contextlib import closing
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

from website_deployment.simulation_rules import SimulationRules
from .crew_scheduler import ScheduleResult, ShiftJob, job_from_vehicle, solve_shift_schedule
from .database import connect
from .history import snapshot_as_of
from .transactions import day_revision
from .working_day import roster_limit, shift_jobs, shift_minutes

RESERVATION_LIMITS = {"container": 3, "lorry": 5}


def notice_surcharge_percent(today: date, target_day: date, rules: SimulationRules) -> int:
    """Count open working dates after `today` through `target_day`: 50/30/20/10/0% guidance."""
    if target_day <= today:
        return 50
    open_count = 0
    cur = today
    while cur < target_day:
        cur += timedelta(days=1)
        if rules.is_open(cur):
            open_count += 1
            if open_count == 5:
                return 0
    if open_count <= 1:
        return 50
    if open_count == 2:
        return 30
    if open_count == 3:
        return 20
    if open_count == 4:
        return 10
    return 0


def _count_places(
    jobs: list[ShiftJob], cap: int, minutes: int, vehicle_type: str,
    vehicle_format: str, cargo_type: str, earliest: int, remaining: int,
) -> tuple[int, bool, str]:
    """Each successful solve proves one more simultaneous commitment can be accepted."""
    candidates = list(jobs)
    for index in range(remaining):
        candidates.append(job_from_vehicle(
            f"CAND-{index}", vehicle_type, vehicle_format, cargo_type,
            earliest_min=earliest, deadline_min=minutes, submitted_order=1000 + index,
        ))
        # Admission needs one verified placement, not an optimal sequence.
        result = solve_shift_schedule(
            candidates, cap, shift_minutes=minutes, time_budget_s=0.5, feasibility_only=True,
        )
        if not result.verified or not result.feasible:
            return index, result.verified, result.reason
    return remaining, True, "Available"


@lru_cache(maxsize=256)
def _empty_day_places(cap: int, minutes: int, vehicle_type: str, vehicle_format: str,
                      cargo_type: str, earliest: int, remaining: int) -> tuple[int, bool, str]:
    # Only an empty shift is independent of the booking ledger.
    return _count_places([], cap, minutes, vehicle_type, vehicle_format, cargo_type, earliest, remaining)


def day_capacity_and_places(
    conn, day: date, now_myt: datetime, *,
    vehicle_type: str, vehicle_format: str, cargo_type: str, arrival_preference: str = "not_sure",
    snapshot: dict[str, Any] | None = None, exclude_booking_id: str | None = None,
) -> dict[str, Any]:
    snap = snapshot if snapshot is not None else snapshot_as_of(conn, now_myt)
    rules = SimulationRules(closed_dates={date.fromisoformat(d) for d in snap["closed_days"]})
    today = now_myt.date()
    day_s = day.isoformat()
    base = {
        "day": day_s, "revision": day_revision(conn, day_s),
        "notice_surcharge_pct": notice_surcharge_percent(today, day, rules),
        "places_left": 0, "internal_feasible_places": 0, "verified": True,
    }
    if not rules.is_open(day):
        return dict(base, state="closed", reason="Warehouse closed")
    if day < today:
        return dict(base, state="past", reason="Past date")

    cap, _ = roster_limit(snap, day)
    jobs = shift_jobs(snap, day, include_onsite=day == today)
    if exclude_booking_id:
        jobs = [j for j in jobs if j.booking_id != exclude_booking_id]
    reserved = sum(
        r["vehicle_type"] == vehicle_type and r["service_day"] == day_s
        and r["status"] == "confirmed" and r["booking_id"] != exclude_booking_id
        for r in snap["requests"]
    )
    remaining = RESERVATION_LIMITS[vehicle_type] - reserved
    if cap <= 0 or remaining <= 0:
        reason = "Zero workers rostered" if cap <= 0 else f"Daily {vehicle_type} reservation limit reached"
        return dict(base, state="today" if day == today else "full", reason=reason)

    args = (cap, shift_minutes(day), vehicle_type, vehicle_format, cargo_type,
            300 if arrival_preference == "afternoon" else 0, remaining)
    places, verified, reason = _count_places(jobs, *args) if jobs else _empty_day_places(*args)
    state = "available" if places else ("full" if verified else "unverified")
    return dict(
        base, state="today" if day == today else state, verified=verified,
        places_left=0 if day == today else places, internal_feasible_places=places,
        reason=f"{places} place(s) available" if places else reason,
    )


def get_month_availability(
    db_path: Path,
    now_myt: datetime,
    *,
    month: str,
    vehicle_type: str,
    vehicle_format: str,
    cargo_type: str,
    arrival_preference: str = "not_sure",
) -> dict[str, Any]:
    """Customer-safe monthly availability projection (zero PII, zero internal IDs, side-effect free)."""
    yr, mo = map(int, month.split("-"))
    last_dom = monthrange(yr, mo)[1]
    with closing(connect(db_path, readonly=True)) as conn:
        conn.execute("BEGIN")
        snapshot = snapshot_as_of(conn, now_myt)
        cv_row = conn.execute("SELECT value FROM runtime_state WHERE key='change_version'").fetchone()
        version = int(json.loads(cv_row[0]).get("version", 0)) if cv_row else 0
        days = []
        next_opts = []
        for dom in range(1, last_dom + 1):
            d = date(yr, mo, dom)
            info = day_capacity_and_places(
                conn, d, now_myt,
                vehicle_type=vehicle_type,
                vehicle_format=vehicle_format,
                cargo_type=cargo_type,
                arrival_preference=arrival_preference,
                snapshot=snapshot,
            )
            # Strip roster details for public customer page
            pub = {
                "day": info["day"],
                "state": info["state"],
                "places_left": info["places_left"],
                "notice_surcharge_pct": info["notice_surcharge_pct"],
                "revision": info["revision"],
            }
            days.append(pub)
            if info["state"] == "available" and len(next_opts) < 5:
                next_opts.append({"day": info["day"], "places_left": info["places_left"], "notice_surcharge_pct": info["notice_surcharge_pct"]})
    return {
        "month": month,
        "as_of": now_myt.isoformat(),
        "business_day": now_myt.date().isoformat(),
        "availability_version": version,
        "vehicle_type": vehicle_type,
        "vehicle_format": vehicle_format,
        "cargo_type": cargo_type,
        "arrival_preference": arrival_preference,
        "daily_limit": RESERVATION_LIMITS[vehicle_type],
        "days": days,
        "next_available_dates": next_opts,
    }


def find_next_alternatives(
    conn,
    start_after: date,
    now_myt: datetime,
    *,
    vehicle_type: str,
    vehicle_format: str,
    cargo_type: str,
    arrival_preference: str = "morning",
    search_days: int = 14,
    limit: int = 4,
    exclude_booking_id: str | None = None,
    snapshot: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if snapshot is None:
        snapshot = snapshot_as_of(conn, now_myt)
    opts: list[dict[str, Any]] = []
    cur = start_after
    for _ in range(search_days):
        cur += timedelta(days=1)
        if cur <= now_myt.date():
            continue
        preferences = ("afternoon", "morning") if arrival_preference == "afternoon" else ("morning", "afternoon")
        for pref in preferences:
            info = day_capacity_and_places(
                conn, cur, now_myt,
                vehicle_type=vehicle_type,
                vehicle_format=vehicle_format,
                cargo_type=cargo_type,
                arrival_preference=pref,
                snapshot=snapshot,
                exclude_booking_id=exclude_booking_id,
            )
            if info["internal_feasible_places"] >= 1:
                opts.append({
                    "day": cur.isoformat(),
                    "arrival_preference": pref,
                    "places_left": info["places_left"],
                    "revision": info["revision"],
                    "notice_surcharge_pct": info["notice_surcharge_pct"],
                })
                break
        if len(opts) >= limit:
            break
    return opts


class ShiftAssessment(NamedTuple):
    plan: ScheduleResult
    risks: list[dict[str, Any]]


def assess_shift(conn, day: date, now_myt: datetime, *, snapshot=None) -> ShiftAssessment:
    """Offer moves for unarrived orders, latest first. Keep all original bookings."""
    snap = snapshot if snapshot is not None else snapshot_as_of(conn, now_myt)
    cap, _ = roster_limit(snap, day)
    day_s = day.isoformat()
    minutes = shift_minutes(day)
    today = day == now_myt.date()
    elapsed = (now_myt.hour - 8) * 60 + now_myt.minute + int(bool(now_myt.second or now_myt.microsecond))
    jobs = shift_jobs(snap, day, include_onsite=today, not_before=max(0, elapsed) if today else 0)
    result = solve_shift_schedule(jobs, cap, shift_minutes=minutes, time_budget_s=0.5)
    if result.feasible:
        return ShiftAssessment(result, [])
    candidates = sorted(
        (r for r in snap["requests"] if r["service_day"] == day_s and r["status"] == "confirmed"
         and r["booking_id"] and not r["arrival"]),
        key=lambda r: (r["created_at"] or "", r["booking_id"]), reverse=True,
    )
    risks = []
    for order in candidates:
        bid = order["booking_id"]
        options = find_next_alternatives(
            conn, day, now_myt, vehicle_type=order["vehicle_type"],
            vehicle_format=order["vehicle_format"], cargo_type=order["cargo_type"],
            exclude_booking_id=bid, snapshot=snap,
        )
        risks.append({
            "booking_id": bid, "request_id": order["request_id"], "original_day": day_s,
            "original_eta": order["eta"], "reason": result.reason,
            "earliest_alternative": options[0] if options else None, "alternatives": options,
        })
        jobs = [j for j in jobs if j.booking_id != bid]
        if not jobs or solve_shift_schedule(
            jobs, cap, shift_minutes=minutes, time_budget_s=0.4, feasibility_only=True,
        ).feasible:
            break
    return ShiftAssessment(result, risks)
