"""Map a dated inbound request and its event history to the operational schema."""
from collections import defaultdict
from sqlite3 import Connection
from typing import Any

from pridelogix.domain import Booking
from pridelogix.manager import legacy_vehicle

from ..database import encode
from .schema import normalize_company_name, parse_aware_ts, to_utc_iso
from .validator import HistoryRows, Row


def _minute_to_clock(minute: int) -> str:
    h, m = divmod(int(minute), 60)
    return f"{h:02d}:{m:02d}"


def _size_bucket(vehicle: str, fmt: str) -> str:
    if vehicle == "lorry":
        return "medium"
    return {"20ft": "small", "40ft": "medium", "40ft_high_cube": "large"}.get(fmt, "medium")


def _request_payload(req: Row) -> Row:
    load_dict: dict[str, Any] = {
        "size": _size_bucket(req["vehicle_type"], req["vehicle_format"]),
        "cargo": req["cargo_type"],
        "sku_count": req["sku_count"],
        "mixed_load": req["mixed_load"],
        "special_handling": bool(req["special_handling"]),
        "notes": "",
    }
    if req["estimated_quantity"] is not None:
        if req["estimated_unit"] == "pallets":
            load_dict["pallets"] = int(req["estimated_quantity"])
        else:
            load_dict["cartons"] = int(req["estimated_quantity"])

    return {
        "requested_day": req["requested_day"],
        "direction": "inbound",
        "vehicle_type": req["vehicle_type"],
        "vehicle_format": req["vehicle_format"],
        "eta": _minute_to_clock(req["eta_minute"]),
        "arrival_preference": req["arrival_preference"],
        "reference": req["reference"],
        "client_name": req["client_name"],
        "oms_declared": bool(req["oms_declared"]),
        "customer_id": req["customer_id"],
        "urgent": bool(req["urgent"]),
        "load": load_dict,
        "origin": req["origin"],
    }


def _record_events(conn: Connection, rid: str, rday: str, evs: list[Row]) -> None:
    for rev_no, ev in enumerate(evs, start=1):
        eff_utc = to_utc_iso(parse_aware_ts(ev["effective_at"]))
        rec_utc = to_utc_iso(parse_aware_ts(ev["recorded_at"]))
        conn.execute(
            """INSERT INTO request_revisions(request_id, revision, kind, snapshot, effective_at, recorded_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                rid,
                rev_no,
                ev["kind"],
                encode({
                    "event_id": ev["id"],
                    "service_day": ev["service_day"],
                    "eta": _minute_to_clock(ev["eta_minute"]) if ev["eta_minute"] is not None else None,
                    "reason": ev["reason"],
                    "origin": ev["origin"],
                }),
                eff_utc,
                rec_utc,
            ),
        )
        # Operational history represents a move to a different day as a postponement.
        outcome = "postponed" if ev["kind"] == "rescheduled" else ev["kind"]
        if outcome in {"confirmed", "postponed", "waitlisted", "rejected", "cancelled"}:
            conn.execute(
                """INSERT INTO manager_request_outcomes
                   (request_id, outcome, target_day, reason_code, reason, recorded_at, effective_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    rid,
                    outcome,
                    ev["service_day"] or rday,
                    f"history_{ev['kind']}",
                    ev["reason"] or f"Imported {ev['kind']}",
                    rec_utc,
                    eff_utc,
                ),
            )


def import_requests(conn: Connection, rows: HistoryRows, counts: dict[str, int]) -> dict[str, str | None]:
    """Return a booking ID (possibly None) for each inbound request. Exclude outbound IDs."""
    events_by_req: dict[str, list[Row]] = defaultdict(list)
    for ev in rows.req_events:
        events_by_req[ev["request_id"]].append(ev)

    booking_by_req: dict[str, str | None] = {}
    for req in rows.requests:
        if req["direction"] == "outbound":
            counts["outbound_skipped"] += 1
            continue

        rid = req["id"]
        rday = req["requested_day"]
        conn.execute("INSERT OR IGNORE INTO manager_days(day) VALUES (?)", (rday,))

        evs = events_by_req.get(rid, [])
        final_status = "pending"
        confirmed_day = None
        for ev in evs:
            k = ev["kind"]
            if k in ("confirmed", "postponed", "rescheduled"):
                final_status = "confirmed"
                confirmed_day = ev["service_day"] or rday
            elif k == "waitlisted" and final_status != "confirmed":
                final_status = "waitlisted"
            elif k == "rejected":
                final_status = "declined"

        bid = req["booking_id"] or rid
        if final_status == "confirmed":
            confirmed_day = confirmed_day or rday
            conn.execute("INSERT OR IGNORE INTO manager_days(day) VALUES (?)", (confirmed_day,))
        else:
            bid = None
        booking_by_req[rid] = bid
        payload = _request_payload(req)
        load_dict = payload["load"]
        payload_json = encode(payload)

        existing_req = conn.execute(
            "SELECT payload, booking_id FROM manager_requests WHERE id=?", (rid,)
        ).fetchone()
        if existing_req:
            if tuple(existing_req) != (payload_json, bid):
                raise ValueError(
                    f"Conflicting request ID {rid!r} already exists with different payload or booking. An explicit correction is required"
                )
            continue

        if bid is not None:
            booking = Booking(
                id=bid,
                day=confirmed_day,
                direction="inbound",
                vehicle=legacy_vehicle(req["vehicle_type"]),
                eta=_minute_to_clock(req["eta_minute"]),
                urgent=bool(req["urgent"]),
                customer=req["reference"],
                workload={
                    "pallets": load_dict.get("pallets"),
                    "cartons": load_dict.get("cartons"),
                    "notes": "",
                },
            )
            conn.execute(
                "INSERT INTO bookings(id, day, vehicle, payload) VALUES (?, ?, ?, ?)",
                (booking.id, confirmed_day, booking.vehicle, booking.model_dump_json()),
            )
            counts["bookings"] += 1

        created_utc = to_utc_iso(parse_aware_ts(req["recorded_at"]))
        conn.execute(
            """INSERT INTO manager_requests(
                   id, requested_day, status, revision, created_at, payload, booking_id,
                   customer_id, vehicle_type, vehicle_format, cargo_type, quantity, urgent,
                   quantity_unit, client_name, oms_declared, origin
               ) VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                rid,
                rday,
                final_status,
                created_utc,
                payload_json,
                bid,
                req["customer_id"],
                req["vehicle_type"],
                req["vehicle_format"],
                req["cargo_type"],
                req["estimated_quantity"],
                int(req["urgent"]),
                req["estimated_unit"],
                req["client_name"],
                int(req["oms_declared"]),
                req["origin"],
            ),
        )
        counts["inbound_requests"] += 1

        # Queue customer review when client_name exists but customer_id is NULL
        if req["customer_id"] is None and (req["client_name"] or "").strip():
            conn.execute(
                """INSERT OR IGNORE INTO customer_match_reviews
                   (id, request_id, entered_name, normalized_name, status, recorded_at)
                   VALUES (?, ?, ?, ?, 'pending', ?)""",
                (
                    f"CMR-{rid}",
                    rid,
                    req["client_name"],
                    normalize_company_name(req["client_name"]),
                    created_utc,
                ),
            )
            counts["match_reviews_queued"] += 1

        _record_events(conn, rid, rday, evs)
    return booking_by_req
