"""Single time-filtered read model shared by calendar, forecasts, and staffing planner.

Every entity is filtered strictly by disclosure time (`recorded_at <= as_of`).
Future appointments already disclosed by `as_of` remain visible for future capacity planning,
while undisclosed arrivals, actual cargo counts, absences, disruptions, and customer link edits
remain strictly hidden. Outbound records are excluded from all inbound views.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from website_deployment.database import connect

from .schema import LOCAL_TZ, parse_aware_ts, to_utc_iso


def _iso_le(ts: str | None, cutoff_utc: str) -> bool:
    if not ts:
        return False
    return to_utc_iso(parse_aware_ts(ts)) <= cutoff_utc


def snapshot_as_of(db_or_conn: Path | Any, as_of: datetime) -> dict[str, Any]:
    """Return a strictly causal inbound operational snapshot as known at `as_of`."""
    cutoff_utc = to_utc_iso(as_of)
    business_day = as_of.astimezone(LOCAL_TZ).date().isoformat()
    owned = isinstance(db_or_conn, (str, Path))
    conn = connect(Path(db_or_conn), readonly=True) if owned else db_or_conn

    try:
        # 1. Customers known at cutoff
        customers = {}
        for cid, created_at, segment, meta in conn.execute(
            "SELECT id, created_at, segment, metadata FROM customers ORDER BY id"
        ):
            if _iso_le(created_at, cutoff_utc):
                customers[cid] = {
                    "customer_id": cid,
                    "created_at": created_at,
                    "segment": segment,
                    "metadata": json.loads(meta),
                }

        # 2. Customer aliases & preferences disclosed by cutoff
        aliases = []
        for aid, cid, raw_name, norm_name, approved, decided_at in conn.execute(
            "SELECT id, customer_id, raw_name, normalized_name, approved, decided_at FROM customer_aliases ORDER BY id"
        ):
            if approved and _iso_le(decided_at, cutoff_utc):
                aliases.append({
                    "id": aid, "customer_id": cid, "raw_name": raw_name,
                    "normalized_name": norm_name, "decided_at": decided_at,
                })

        preferences: dict[str, dict[str, Any]] = {}
        for row in conn.execute(
            """SELECT customer_id, revision, effective_at, recorded_at, preferred_weekday,
                      arrival_preference, typical_vehicle, typical_cargo, lead_days, source
               FROM customer_preferences ORDER BY customer_id, revision"""
        ):
            if _iso_le(row[3], cutoff_utc):
                preferences[row[0]] = {
                    "customer_id": row[0],
                    "revision": row[1],
                    "effective_at": row[2],
                    "recorded_at": row[3],
                    "preferred_weekday": row[4],
                    "arrival_preference": row[5],
                    "typical_vehicle": row[6],
                    "typical_cargo": row[7],
                    "lead_days": row[8],
                    "source": row[9],
                }

        # 3. Customer identity match links reconstructed as known at cutoff
        identity_override: dict[str, str | None] = {}
        for req_id, status, prev_cid, res_cid, reviewed_at, recorded_at in conn.execute(
            """SELECT request_id, status, previous_customer_id, resolved_customer_id, reviewed_at, recorded_at
               FROM customer_match_reviews ORDER BY COALESCE(reviewed_at, recorded_at), id"""
        ):
            effective_known = reviewed_at or recorded_at
            if status in ("linked", "new_customer") and _iso_le(effective_known, cutoff_utc):
                identity_override[req_id] = res_cid
            elif status == "unresolved" and _iso_le(effective_known, cutoff_utc):
                identity_override[req_id] = None

        # 4. Calendar disruptions disclosed by cutoff
        disruptions = []
        closed_days: set[str] = set()
        for row in conn.execute(
            """SELECT id, day, kind, label, scope, customer_id, demand_factor, closed, effective_at, recorded_at, origin
               FROM calendar_disruptions ORDER BY day, id"""
        ):
            if _iso_le(row[9], cutoff_utc):
                item = {
                    "id": row[0], "day": row[1], "kind": row[2], "label": row[3],
                    "scope": row[4], "customer_id": row[5], "demand_factor": row[6],
                    "closed": bool(row[7]), "effective_at": row[8], "recorded_at": row[9], "origin": row[10],
                }
                disruptions.append(item)
                if item["scope"] == "warehouse" and item["closed"]:
                    closed_days.add(item["day"])

        # 5. Weekly defaults, overrides, reserve pools, attendance disclosed by cutoff
        weekly_defaults = {
            row[0]: {
                "weekday": row[0], "headcount": row[1], "shift_start": row[2],
                "shift_end": row[3], "closed": bool(row[4]), "updated_at": row[5],
            }
            for row in conn.execute(
                "SELECT weekday, headcount, shift_start, shift_end, closed, updated_at FROM weekly_roster_defaults ORDER BY weekday"
            )
            if _iso_le(row[5], cutoff_utc)
        }
        roster_overrides = {
            row[0]: {
                "day": row[0], "headcount": row[1], "reason": row[2],
                "effective_at": row[3], "recorded_at": row[4], "actor": row[5],
            }
            for row in conn.execute(
                "SELECT day, headcount, reason, effective_at, recorded_at, actor FROM roster_overrides ORDER BY day"
            )
            if _iso_le(row[4], cutoff_utc)
        }
        # Read legacy capacity with the same snapshot as the overrides. Older
        # scenario imports may have only manager_days and no revision log.
        day_rosters = dict(conn.execute(
            """WITH revisions AS (
                 SELECT day, observed_at, json_extract(payload, '$.roster.headcount') AS cap,
                        ROW_NUMBER() OVER (PARTITION BY day ORDER BY revision DESC) AS priority
                 FROM manager_inputs WHERE julianday(observed_at) <= julianday(:cutoff)
               )
               SELECT day, cap FROM revisions WHERE priority=1 AND cap IS NOT NULL
               UNION ALL
               SELECT d.day, json_extract(d.roster, '$.headcount') FROM manager_days d
               WHERE d.roster IS NOT NULL
                 AND NOT EXISTS (SELECT 1 FROM manager_inputs i WHERE i.day=d.day)""",
            {"cutoff": cutoff_utc},
        ))
        reserve_pools = {
            row[0]: {"week_start": row[0], "workers": row[1], "effective_at": row[2], "recorded_at": row[3]}
            for row in conn.execute(
                "SELECT week_start, workers, effective_at, recorded_at FROM reserve_pools ORDER BY week_start"
            )
            if _iso_le(row[3], cutoff_utc)
        }
        attendance = [
            {
                "id": row[0], "day": row[1], "worker_id": row[2], "role": row[3],
                "status": row[4], "start_at": row[5], "end_at": row[6],
                "effective_at": row[7], "recorded_at": row[8], "origin": row[9],
            }
            for row in conn.execute(
                """SELECT id, day, worker_id, role, status, start_at, end_at, effective_at, recorded_at, origin
                   FROM workforce_attendance ORDER BY day, recorded_at, id"""
            )
            if _iso_le(row[8], cutoff_utc) and _iso_le(row[7], cutoff_utc)
        ]
        # A manager's roll call replaces the imported scenario for that day.
        local_days = {a["day"] for a in attendance if a["origin"] == "local"}
        attendance = [a for a in attendance if a["origin"] == "local" or a["day"] not in local_days]

        # 6. Cargo quantities disclosed by cutoff (keep estimate & actual separate!)
        quantities_by_req: dict[str, dict[str, Any]] = {}
        for row in conn.execute(
            """SELECT id, request_id, kind, quantity, unit, source, effective_at, recorded_at
               FROM cargo_quantities ORDER BY recorded_at, id"""
        ):
            if not _iso_le(row[7], cutoff_utc):
                continue
            bucket = quantities_by_req.setdefault(row[1], {"estimate": None, "actual": None, "revisions": []})
            entry = {
                "id": row[0], "kind": row[2], "quantity": row[3], "unit": row[4],
                "source": row[5], "effective_at": row[6], "recorded_at": row[7],
            }
            bucket["revisions"].append(entry)
            if row[2] == "estimate" and bucket["estimate"] is None:
                bucket["estimate"] = entry
            elif row[2] in ("actual", "correction"):
                bucket["actual"] = entry

        # 7. Gate arrivals, yard milestones, and crew intervals disclosed by cutoff
        arrivals_by_booking: dict[str, dict[str, Any]] = {}
        for bid, occ, written, payload in conn.execute(
            "SELECT booking_id, occurred_at, written_at, payload FROM manager_events WHERE event='arrival' ORDER BY id"
        ):
            if _iso_le(written, cutoff_utc) and _iso_le(occ, cutoff_utc):
                arrivals_by_booking[bid] = {"occurred_at": occ, "recorded_at": written, **json.loads(payload)}

        yard_by_booking: dict[str, dict[str, Any]] = {}
        for bid, event, occ, written, payload in conn.execute(
            "SELECT booking_id, event, occurred_at, written_at, payload FROM yard_events ORDER BY id"
        ):
            if _iso_le(written, cutoff_utc) and _iso_le(occ, cutoff_utc):
                yard_by_booking.setdefault(bid, {})[event] = {
                    "occurred_at": occ, "recorded_at": written, **json.loads(payload),
                }

        intervals_by_booking: dict[str, list[dict[str, Any]]] = {}
        for row in conn.execute(
            """SELECT id, booking_id, shift_date, stage, worker_ids, bay_id, start_at, end_at,
                      planned, trigger_code, effective_at, recorded_at, origin
               FROM crew_assignment_intervals ORDER BY start_at, id"""
        ):
            if _iso_le(row[11], cutoff_utc):
                intervals_by_booking.setdefault(row[1], []).append({
                    "id": row[0], "booking_id": row[1], "shift_date": row[2], "stage": row[3],
                    "worker_ids": json.loads(row[4]), "bay_id": row[5], "start_at": row[6],
                    "end_at": row[7], "planned": bool(row[8]), "trigger_code": row[9],
                    "effective_at": row[10], "recorded_at": row[11], "origin": row[12],
                })

        # 8. Request outcomes disclosed by cutoff
        outcomes_by_req: dict[str, list[dict[str, Any]]] = {}
        for row in conn.execute(
            """SELECT id, request_id, outcome, target_day, reason_code, reason, recorded_at, effective_at
               FROM manager_request_outcomes ORDER BY id"""
        ):
            # Distinguish a future first decision from a legacy request with no event history.
            sequence = outcomes_by_req.setdefault(row[1], [])
            if _iso_le(row[6], cutoff_utc):
                sequence.append({
                    "id": row[0], "outcome": row[2], "target_day": row[3],
                    "reason_code": row[4], "reason": row[5], "recorded_at": row[6], "effective_at": row[7],
                })

        # 9. Inbound requests disclosed by cutoff (strictly excludes outbound!)
        requests = []
        for row in conn.execute(
            """SELECT r.id, r.requested_day, r.status, r.created_at, r.payload, r.booking_id,
                      r.customer_id, r.vehicle_type, r.vehicle_format, r.cargo_type,
                      r.quantity, r.quantity_unit, r.urgent, r.client_name, r.oms_declared, r.origin,
                      b.day AS confirmed_day
               FROM manager_requests r
               LEFT JOIN bookings b ON b.id = r.booking_id
               ORDER BY r.requested_day, COALESCE(r.created_at, ''), r.id"""
        ):
            payload = json.loads(row[4])
            if payload.get("direction", "inbound") != "inbound":
                continue
            if row[3] and not _iso_le(row[3], cutoff_utc):
                continue
            rid = row[0]
            bid = row[5]
            req_outcomes = outcomes_by_req.get(rid, [])
            status_as_of = "pending"
            service_day = row[1]
            for oc in req_outcomes:
                if oc["outcome"] in ("confirmed", "postponed"):
                    status_as_of = "confirmed"
                    service_day = oc["target_day"] or service_day
                elif oc["outcome"] == "waitlisted" and status_as_of != "confirmed":
                    status_as_of = "waitlisted"
                elif oc["outcome"] == "rejected":
                    status_as_of = "declined"
                elif oc["outcome"] == "cancelled":
                    status_as_of = "cancelled"
            if rid not in outcomes_by_req:
                status_as_of = row[2]
                if row[16]:
                    service_day = row[16]
            if status_as_of != "confirmed":
                bid = None

            # Causal customer ID: use match review override if recorded by cutoff, else original customer_id if created by cutoff
            resolved_cid = identity_override[rid] if rid in identity_override else row[6]
            if resolved_cid is not None and resolved_cid not in customers:
                resolved_cid = None

            q_info = quantities_by_req.get(rid, {"estimate": None, "actual": None, "revisions": []})
            est = q_info["estimate"] or (
                {"quantity": row[10], "unit": row[11], "source": "request_column"} if row[10] is not None else None
            )
            act = q_info["actual"]
            if act is None and bid and bid in yard_by_booking:
                unl = yard_by_booking[bid].get("unloading_finish")
                if unl and unl.get("actual_quantity") is not None:
                    act = {
                        "quantity": unl["actual_quantity"],
                        "unit": unl.get("actual_unit"),
                        "source": "yard_event",
                        "effective_at": unl["occurred_at"],
                        "recorded_at": unl["recorded_at"],
                    }

            requests.append({
                "request_id": rid,
                "booking_id": bid if status_as_of == "confirmed" else None,
                "customer_id": resolved_cid,
                "client_name": row[13] or payload.get("client_name") or "",
                "reference": payload.get("reference", ""),
                "oms_declared": bool(row[14]),
                "requested_day": row[1],
                "service_day": service_day,
                "status": status_as_of,
                "created_at": row[3],
                "vehicle_type": row[7] or payload.get("vehicle_type"),
                "vehicle_format": row[8] or payload.get("vehicle_format"),
                "cargo_type": row[9] or (payload.get("load") or {}).get("cargo"),
                "eta": payload.get("eta"),
                "arrival_preference": payload.get("arrival_preference", "not_sure"),
                "urgent": bool(row[12]),
                "estimated_quantity": est["quantity"] if est else None,
                "estimated_unit": est["unit"] if est else None,
                "actual_quantity": act["quantity"] if act else None,
                "actual_unit": act["unit"] if act else None,
                "quantity_revisions": q_info["revisions"],
                "arrival": arrivals_by_booking.get(bid) if bid else None,
                "yard_events": yard_by_booking.get(bid, {}) if bid else {},
                "crew_intervals": intervals_by_booking.get(bid, []) if bid else [],
                "outcomes": req_outcomes,
                "origin": row[15],
            })

        # 10. Staffing decisions disclosed by cutoff
        staffing_decisions = [
            {
                "service_day": r[0], "phase": r[1], "revision": r[2], "cutoff": r[3],
                "recorded_at": r[4], "cap": r[5], "recommendation": r[6], "approved": r[7],
                "committed": r[8], "attending": r[9], "absent": r[10], "offered": r[11],
                "called": r[12], "final": r[13], "forecast_id": r[14], "policy": r[15], "reason": r[16],
            }
            for r in conn.execute(
                """SELECT service_day, phase, revision, cutoff, recorded_at, cap, recommendation,
                          approved, committed, attending, absent, offered, called, final,
                          forecast_id, policy, reason
                   FROM staffing_decisions ORDER BY service_day, revision"""
            )
            if _iso_le(r[4], cutoff_utc)
        ]

        return {
            "as_of": as_of.isoformat(),
            "as_of_utc": cutoff_utc,
            "business_day": business_day,
            "customers": customers,
            "aliases": aliases,
            "preferences": preferences,
            "disruptions": disruptions,
            "closed_days": sorted(closed_days),
            "weekly_defaults": weekly_defaults,
            "day_rosters": day_rosters,
            "roster_overrides": roster_overrides,
            "reserve_pools": reserve_pools,
            "attendance": attendance,
            "requests": requests,
            "staffing_decisions": staffing_decisions,
        }
    finally:
        if owned:
            conn.close()
