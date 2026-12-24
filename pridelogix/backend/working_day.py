"""Shared staffing limits and remaining inbound work on a disclosed business day."""
from datetime import date
from typing import Any

from .crew_scheduler import ShiftJob, job_from_vehicle

DEFAULT_STAFF = (7, 7, 7, 7, 7, 5, 0)


def shift_minutes(day: date) -> int:
    return 480 if day.weekday() == 5 else 600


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


def preferred_time(preference: str) -> str:
    return "13:00" if preference == "afternoon" else "08:00"


def is_completed(order: dict[str, Any]) -> bool:
    milestone = "unloading_finish" if order["vehicle_type"] == "lorry" else "stock_visible"
    return milestone in order["yard_events"]


def shift_jobs(
    snapshot: dict[str, Any], day: date, *, include_onsite: bool, not_before: int = 0,
) -> list[ShiftJob]:
    """Include physical backlog for the current shift or the next staff decision once."""
    jobs = []
    for idx, order in enumerate(snapshot["requests"]):
        if order["status"] != "confirmed" or is_completed(order):
            continue
        onsite = order.get("arrival") is not None
        if order["service_day"] != day.isoformat() and not (include_onsite and onsite):
            continue
        vehicle = order["vehicle_type"] or "container"
        eta = order.get("eta") or preferred_time(order["arrival_preference"])
        hour, minute = map(int, eta.split(":"))
        jobs.append(job_from_vehicle(
            order["booking_id"] or order["request_id"],
            vehicle,
            order["vehicle_format"] or ("truck_lorry" if vehicle == "lorry" else "40ft"),
            order["cargo_type"] or "loose",
            earliest_min=max(not_before, 0 if onsite else 60 * hour + minute - 480),
            deadline_min=shift_minutes(day),
            urgent=order["urgent"],
            submitted_order=idx,
            already_unloaded="unloading_finish" in order["yard_events"],
        ))
    return jobs
