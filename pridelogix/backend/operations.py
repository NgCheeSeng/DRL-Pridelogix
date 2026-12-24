"""Admission of new inbound bookings and eligible requests on the existing waitlist."""
from __future__ import annotations

import json
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from website_deployment.manager_service import ManagerError
from .clock_engine import drain_due_events
from .history.runtime import bump_change_version
from .database import connect, digest, encode
from .history.schema import to_utc_iso
from pridelogix.domain import Booking
from pridelogix.manager import legacy_vehicle
from .capacity import day_capacity_and_places, find_next_alternatives
from .contracts import CustomerBookingRequest
from .customers import resolve_customer_by_name
from .history import normalize_company_name
from .transactions import advance_day, remember, replay, write_transaction
from .working_day import preferred_time


def submit_customer_booking(
    db_path: Path, body: CustomerBookingRequest, idempotency_key: str, now_myt: datetime,
) -> dict[str, Any]:
    """Admit once. A lost response can be recovered even after the appointment date."""
    fingerprint = digest(body.model_dump(mode="json"))
    scope = "public_booking"
    with closing(connect(db_path, readonly=True)) as reader:
        prior = replay(reader, scope, idempotency_key, fingerprint)
        if prior is not None:
            return prior

    if body.requested_day <= now_myt.date():
        raise ManagerError("invalid_date", "Booking starts tomorrow. Call for same-day arrivals.", 422)

    drain_due_events(db_path, now_myt)
    with write_transaction(db_path) as conn:
        prior = replay(conn, scope, idempotency_key, fingerprint)
        if prior is not None:
            return prior
        day_s = body.requested_day.isoformat()
        details = dict(
            vehicle_type=body.vehicle_type, vehicle_format=body.vehicle_format,
            cargo_type=body.cargo_type, arrival_preference=body.arrival_preference,
        )
        capacity = day_capacity_and_places(conn, body.requested_day, now_myt, **details)
        if not capacity["places_left"]:
            raise ManagerError(
                "capacity_unavailable", f"{day_s} is no longer available. Please choose another date.",
                409, day=day_s, state=capacity["state"],
                alternatives=find_next_alternatives(conn, body.requested_day, now_myt, **details),
            )
        response = _confirm_booking(conn, body, now_myt, capacity["notice_surcharge_pct"])
        remember(conn, scope, idempotency_key, fingerprint, response)
        return response


def _confirm_booking(conn, body: CustomerBookingRequest, now_myt: datetime, surcharge: int) -> dict[str, Any]:
    now_utc = to_utc_iso(now_myt)
    day_s = body.requested_day.isoformat()
    new_rev = advance_day(conn, day_s)
    customer_id, needs_review = resolve_customer_by_name(conn, body.client_name, now_utc)
    uid = uuid4().hex[:10].upper()
    req_id = f"REQ-{body.requested_day.strftime('%Y%m%d')}-{uid}"
    booking_id = f"BK-{body.requested_day.strftime('%Y%m%d')}-{uid}"
    eta_clock = preferred_time(body.arrival_preference)

    load_dict: dict[str, Any] = {
        "size": "medium" if body.vehicle_type == "lorry" else {"20ft": "small", "40ft": "medium", "40ft_high_cube": "large"}[body.vehicle_format],
        "cargo": body.cargo_type,
        "sku_count": body.sku_count,
        "mixed_load": body.mixed_load,
        "special_handling": body.special_handling,
        "notes": body.notes,
    }
    if body.estimated_quantity is not None:
        load_dict["pallets" if body.estimated_unit == "pallets" else "cartons"] = body.estimated_quantity

    req_payload = {
        "requested_day": day_s,
        "direction": "inbound",
        "vehicle_type": body.vehicle_type,
        "vehicle_format": body.vehicle_format,
        "eta": eta_clock,
        "arrival_preference": body.arrival_preference,
        "reference": body.reference.strip(),
        "oms_declared": True,
        "oms_label": "Customer declared",
        "client_name": body.client_name.strip(),
        "phone": body.phone.strip(),
        "email": body.email.strip(),
        "additional_emails": [a.strip() for a in body.additional_emails],
        "haulier": body.haulier.strip(),
        "lorry_plate": body.lorry_plate.strip(),
        "driver_name": body.driver_name.strip(),
        "customer_id": customer_id,
        "urgent": body.urgent,
        "load": load_dict,
        "origin": "local",
    }
    booking = Booking(
        id=booking_id,
        day=day_s,
        direction="inbound",
        vehicle=legacy_vehicle(body.vehicle_type),
        eta=eta_clock,
        urgent=body.urgent,
        customer=body.reference.strip(),
        workload={"pallets": load_dict.get("pallets"), "cartons": load_dict.get("cartons"), "notes": body.notes},
    )
    conn.execute(
        "INSERT INTO bookings(id, day, vehicle, payload) VALUES (?, ?, ?, ?)",
        (booking.id, day_s, booking.vehicle, booking.model_dump_json()),
    )
    conn.execute(
        """INSERT INTO manager_requests(
               id, requested_day, status, revision, created_at, payload, booking_id,
               customer_id, vehicle_type, vehicle_format, cargo_type, quantity, urgent,
               quantity_unit, client_name, oms_declared, origin, handover_at
           ) VALUES (?, ?, 'confirmed', 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'local', ?)""",
        (
            req_id, day_s, now_utc, encode(req_payload), booking_id,
            customer_id, body.vehicle_type, body.vehicle_format, body.cargo_type,
            body.estimated_quantity, int(body.urgent), body.estimated_unit,
            body.client_name.strip(), now_utc,
        ),
    )
    if body.estimated_quantity is not None:
        conn.execute(
            """INSERT INTO cargo_quantities
               (id, request_id, booking_id, kind, quantity, unit, source, effective_at, recorded_at)
               VALUES (?, ?, ?, 'estimate', ?, ?, 'customer_booking', ?, ?)""",
            (f"QTY-EST-{uid}", req_id, booking_id, body.estimated_quantity, body.estimated_unit, now_utc, now_utc),
        )
    if needs_review:
        conn.execute(
            """INSERT INTO customer_match_reviews
               (id, request_id, entered_name, normalized_name, status, recorded_at)
               VALUES (?, ?, ?, ?, 'pending', ?)""",
            (f"CMR-{req_id}", req_id, body.client_name.strip(), normalize_company_name(body.client_name), now_utc),
        )
    conn.execute(
        """INSERT INTO manager_request_outcomes
           (request_id, outcome, target_day, reason_code, reason, recorded_at, effective_at)
           VALUES (?, 'confirmed', ?, 'auto_confirmed', 'Automatically confirmed within verified capacity', ?, ?)""",
        (req_id, day_s, now_utc, now_utc),
    )
    conn.execute(
        """INSERT INTO request_revisions(request_id, revision, kind, snapshot, effective_at, recorded_at)
           VALUES (?, 1, 'confirmed', ?, ?, ?)""",
        (req_id, encode({"service_day": day_s, "arrival_preference": body.arrival_preference}), now_utc, now_utc),
    )
    notice_id = f"NTC-{uid}"
    conn.execute(
        """INSERT INTO local_notices
           (id, request_id, booking_id, kind, recipient, subject, body, status, created_at, dedupe_key)
           VALUES (?, ?, ?, 'booking_confirmation', ?, ?, ?, 'simulated', ?, ?)""",
        (
            notice_id, req_id, booking_id, body.email.strip(),
            f"Booking confirmed: {body.reference.strip()} ({day_s})",
            f"Inbound {body.vehicle_format} ({body.cargo_type}) confirmed for {day_s} ({body.arrival_preference}). Local simulation preview only.",
            now_utc, f"confirm:{req_id}",
        ),
    )

    conn.execute(
        "INSERT INTO manager_audit(day, revision, operation, actor, written_at, payload) VALUES (?, ?, 'public_booking', 'customer-self-service', ?, ?)",
        (day_s, new_rev, now_utc, encode({"request_id": req_id, "booking_id": booking_id})),
    )
    change_v = bump_change_version(conn, now_myt, f"booking_confirmed:{booking_id}")
    return {
        "booking_id": booking_id,
        "request_id": req_id,
        "reference": body.reference.strip(),
        "oms_status": "Customer declared",
        "accepted_day": day_s,
        "arrival_preference": body.arrival_preference,
        "vehicle_type": body.vehicle_type,
        "vehicle_format": body.vehicle_format,
        "cargo_type": body.cargo_type,
        "estimated_quantity": body.estimated_quantity,
        "estimated_unit": body.estimated_unit,
        "notice_surcharge_pct": surcharge,
        "status": "confirmed",
        "revision": new_rev,
        "change_version": change_v,
        "confirmation_preview": {
            "notice_id": notice_id,
            "status": "simulated",
            "recipient": body.email.strip(),
            "message": f"Confirmed for {day_s} ({body.arrival_preference}). Offline local demonstration only.",
        },
    }


def promote_waitlist_for_day(conn, day: date, now_myt: datetime) -> list[dict[str, Any]]:
    """Auto-confirm eligible disclosed waitlisted requests for `day` in FIFO (created_at, id) order."""
    day_s = day.isoformat()
    now_utc = to_utc_iso(now_myt)
    promoted: list[dict[str, Any]] = []

    candidates = conn.execute(
        """SELECT id, created_at, payload, customer_id, vehicle_type, vehicle_format, cargo_type, quantity, quantity_unit, urgent
           FROM manager_requests
           WHERE requested_day=? AND status='waitlisted'
             AND (created_at IS NULL OR created_at = '' OR julianday(created_at) <= julianday(?))
             AND json_extract(payload, '$.direction') = 'inbound'
             AND NOT EXISTS (
                 SELECT 1 FROM manager_request_outcomes o
                 WHERE o.request_id=manager_requests.id AND o.outcome='cancelled'
                   AND julianday(o.recorded_at)<=julianday(?)
             )
           ORDER BY COALESCE(created_at, ''), id""",
        (day_s, now_utc, now_utc),
    ).fetchall()

    for req_id, created_at, raw_p, cid, vtype, vfmt, cargo, qty, qunit, urgent in candidates:
        payload = json.loads(raw_p)
        vtype = vtype or payload.get("vehicle_type") or "container"
        vfmt = vfmt or payload.get("vehicle_format") or ("truck_lorry" if vtype == "lorry" else "40ft")
        cargo = cargo or (payload.get("load") or {}).get("cargo") or "loose"
        pref = payload.get("arrival_preference", "not_sure")

        cap_info = day_capacity_and_places(
            conn, day, now_myt,
            vehicle_type=vtype,
            vehicle_format=vfmt,
            cargo_type=cargo,
            arrival_preference=pref,
        )
        if cap_info["internal_feasible_places"] < 1:
            # Skip incompatible window/load without removing from waitlist
            continue

        bid = f"BK-WL-{req_id}"
        eta_clock = payload.get("eta") or preferred_time(pref)
        load_d = payload.get("load") or {}
        booking = Booking(
            id=bid,
            day=day_s,
            direction="inbound",
            vehicle=legacy_vehicle(vtype),
            eta=eta_clock,
            urgent=bool(urgent),
            customer=payload.get("reference", req_id),
            workload={"pallets": load_d.get("pallets"), "cartons": load_d.get("cartons"), "notes": load_d.get("notes", "")},
        )
        conn.execute("INSERT INTO bookings(id, day, vehicle, payload) VALUES (?, ?, ?, ?)", (bid, day_s, booking.vehicle, booking.model_dump_json()))
        conn.execute(
            "UPDATE manager_requests SET status='confirmed', booking_id=?, revision=revision+1, handover_at=COALESCE(handover_at, ?) WHERE id=?",
            (bid, now_utc, req_id),
        )
        conn.execute(
            """INSERT INTO manager_request_outcomes
               (request_id, outcome, target_day, reason_code, reason, recorded_at, effective_at)
               VALUES (?, 'confirmed', ?, 'waitlist_auto_promoted', 'Capacity returned; earliest eligible waitlisted request confirmed', ?, ?)""",
            (req_id, day_s, now_utc, now_utc),
        )
        conn.execute(
            """INSERT OR IGNORE INTO local_notices
               (id, request_id, booking_id, kind, recipient, subject, body, status, created_at, dedupe_key)
               VALUES (?, ?, ?, 'waitlist_promotion', ?, ?, ?, 'simulated', ?, ?)""",
            (
                f"NTC-WL-{req_id}", req_id, bid, payload.get("email", ""),
                f"Waitlisted booking confirmed: {payload.get('reference', req_id)} ({day_s})",
                f"Capacity reopened on {day_s}; waitlisted request {req_id} automatically confirmed (simulated preview).",
                now_utc, f"waitlist-confirm:{req_id}",
            ),
        )
        advance_day(conn, day_s)
        promoted.append({"request_id": req_id, "booking_id": bid, "day": day_s, "arrival_preference": pref})

    return promoted
