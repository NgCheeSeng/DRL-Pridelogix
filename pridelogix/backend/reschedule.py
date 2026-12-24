"""A reschedule moves the existing booking and rechecks the old date in one transaction."""
import json
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pridelogix.domain import Booking
from website_deployment.manager_service import ManagerError
from .capacity import day_capacity_and_places, find_next_alternatives
from .history.runtime import bump_change_version
from .contracts import RescheduleCommand
from .database import connect, digest, encode
from .history.schema import to_utc_iso
from .operations import promote_waitlist_for_day
from .transactions import advance_day, day_revision, remember, replay, write_transaction
from .working_day import preferred_time


def preview_reschedule_options(db_path: Path, booking_id: str, now_myt: datetime) -> dict[str, Any]:
    with closing(connect(db_path, readonly=True)) as conn:
        row = conn.execute(
            """SELECT b.day, r.id, r.vehicle_type, r.vehicle_format, r.cargo_type, r.payload
               FROM bookings b JOIN manager_requests r ON r.booking_id=b.id WHERE b.id=?""",
            (booking_id,),
        ).fetchone()
        if not row:
            raise ManagerError("not_found", f"Booking {booking_id!r} not found", 404)
        bday, rid, vtype, vfmt, cargo, raw_p = row
        payload = json.loads(raw_p)
        vtype = vtype or payload.get("vehicle_type") or "container"
        vfmt = vfmt or payload.get("vehicle_format") or ("truck_lorry" if vtype == "lorry" else "40ft")
        cargo = cargo or (payload.get("load") or {}).get("cargo") or "loose"
        alts = find_next_alternatives(
            conn, date.fromisoformat(bday), now_myt,
            vehicle_type=vtype, vehicle_format=vfmt, cargo_type=cargo,
            arrival_preference="morning", exclude_booking_id=booking_id,
        )
        return {
            "booking_id": booking_id,
            "request_id": rid,
            "original_day": bday,
            "original_eta": payload.get("eta"),
            "source_revision": day_revision(conn, bday),
            "alternatives": alts,
        }


def commit_reschedule(
    db_path: Path,
    booking_id: str,
    body: RescheduleCommand,
    idempotency_key: str,
    now_myt: datetime,
) -> dict[str, Any]:
    """Atomically move an unarrived booking across dates after customer agreement, promoting vacated waitlist."""
    now_utc = to_utc_iso(now_myt)
    fp = digest(body.model_dump(mode="json"))
    new_day_s = body.new_day.isoformat()

    scope = f"reschedule:{booking_id}"
    with write_transaction(db_path) as conn:
        prior = replay(conn, scope, idempotency_key, fp)
        if prior is not None:
            return prior

        row = conn.execute(
            """SELECT b.day, b.vehicle, b.payload, r.id, r.vehicle_type, r.vehicle_format, r.cargo_type, r.payload
               FROM bookings b JOIN manager_requests r ON r.booking_id=b.id WHERE b.id=?""",
            (booking_id,),
        ).fetchone()
        if not row:
            raise ManagerError("not_found", f"Booking {booking_id!r} not found", 404)
        old_day_s, b_veh, b_raw, req_id, vtype, vfmt, cargo, r_raw = row
        if conn.execute("SELECT 1 FROM manager_events WHERE booking_id=? AND event='arrival'", (booking_id,)).fetchone():
            raise ManagerError("invalid_transition", "Cannot reschedule a booking that has already arrived onsite", 409)

        src_rev = day_revision(conn, old_day_s)
        tgt_rev = day_revision(conn, new_day_s)
        if src_rev != body.expected_source_revision or tgt_rev != body.expected_target_revision:
            raise ManagerError(
                "stale_revision",
                "Source or target day changed; original booking preserved",
                409,
                source_day=old_day_s, source_revision=src_rev,
                target_day=new_day_s, target_revision=tgt_rev,
            )

        r_payload = json.loads(r_raw)
        vtype = vtype or r_payload.get("vehicle_type") or "container"
        vfmt = vfmt or r_payload.get("vehicle_format") or ("truck_lorry" if vtype == "lorry" else "40ft")
        cargo = cargo or (r_payload.get("load") or {}).get("cargo") or "loose"

        cap_info = day_capacity_and_places(
            conn, body.new_day, now_myt,
            vehicle_type=vtype, vehicle_format=vfmt, cargo_type=cargo,
            arrival_preference=body.arrival_preference,
            exclude_booking_id=booking_id,
        )
        if cap_info["internal_feasible_places"] < 1:
            alts = find_next_alternatives(
                conn, body.new_day, now_myt,
                vehicle_type=vtype, vehicle_format=vfmt, cargo_type=cargo,
                arrival_preference="morning", exclude_booking_id=booking_id,
            )
            raise ManagerError(
                "capacity_unavailable",
                f"Suggested date {new_day_s} is no longer available; original booking on {old_day_s} preserved.",
                409,
                alternatives=alts,
            )

        # Move booking cleanly (delete any appointment claims on old day first so FK(booking_id, day) stays valid)
        conn.execute("DELETE FROM manager_claims WHERE booking_id=?", (booking_id,))
        new_eta = preferred_time(body.arrival_preference)
        bk_obj = Booking.model_validate_json(b_raw).model_copy(update={"day": body.new_day, "eta": new_eta})
        conn.execute("UPDATE bookings SET day=?, payload=? WHERE id=?", (new_day_s, bk_obj.model_dump_json(), booking_id))

        r_payload["eta"] = new_eta
        r_payload["arrival_preference"] = body.arrival_preference
        conn.execute(
            "UPDATE manager_requests SET payload=?, revision=revision+1, handover_at=COALESCE(handover_at, ?) WHERE id=?",
            (encode(r_payload), now_utc, req_id),
        )
        conn.execute(
            """INSERT INTO manager_request_outcomes
               (request_id, outcome, target_day, reason_code, reason, recorded_at, effective_at)
               VALUES (?, 'postponed', ?, 'manager_reschedule', ?, ?, ?)""",
            (req_id, new_day_s, body.reason, now_utc, now_utc),
        )
        conn.execute(
            """INSERT INTO request_revisions(request_id, revision, kind, snapshot, effective_at, recorded_at)
               SELECT ?, COALESCE(MAX(revision), 0) + 1, 'rescheduled', ?, ?, ? FROM request_revisions WHERE request_id=?""",
            (req_id, encode({"from_day": old_day_s, "to_day": new_day_s, "eta": new_eta, "reason": body.reason}), now_utc, now_utc, req_id),
        )
        advance_day(conn, old_day_s)
        new_tgt_rev = advance_day(conn, new_day_s)
        promoted = promote_waitlist_for_day(conn, date.fromisoformat(old_day_s), now_myt)
        cv = bump_change_version(conn, now_myt, f"rescheduled:{booking_id}:{old_day_s}->{new_day_s}")
        resp = {
            "booking_id": booking_id,
            "request_id": req_id,
            "original_day": old_day_s,
            "new_day": new_day_s,
            "eta": new_eta,
            "arrival_preference": body.arrival_preference,
            "source_revision": day_revision(conn, old_day_s),
            "target_revision": new_tgt_rev,
            "promoted_waitlist_on_source": promoted,
            "change_version": cv,
        }
        remember(conn, scope, idempotency_key, fp, resp)
        return resp
