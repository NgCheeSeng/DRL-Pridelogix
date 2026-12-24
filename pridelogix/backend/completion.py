"""Record observed milestones atomically. Estimated times never become physical events."""
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from website_deployment.manager_service import ManagerError
from .history.runtime import bump_change_version
from .contracts import CompleteStageCommand, EXPECTED_UNIT
from .database import digest, encode
from .history.schema import LOCAL_TZ, parse_aware_ts, to_utc_iso
from .transactions import advance_day, day_revision, remember, replay, write_transaction


def complete_booking_stage(
    db_path: Path,
    booking_id: str,
    body: CompleteStageCommand,
    idempotency_key: str,
    now_myt: datetime,
) -> dict[str, Any]:
    """Two-stage completion for containers (`unloading_finish` -> `stock_visible`) and one-stage for lorries."""
    occ = (body.occurred_at or now_myt).astimezone(LOCAL_TZ)
    if occ > now_myt:
        raise ManagerError("invalid_event", "Completion timestamp cannot be in the future", 422)
    occ_utc = to_utc_iso(occ)
    now_utc = to_utc_iso(now_myt)
    fp = digest(body.model_dump(mode="json"))

    scope = f"complete:{booking_id}"
    with write_transaction(db_path) as conn:
        prior = replay(conn, scope, idempotency_key, fp)
        if prior is not None:
            return prior

        row = conn.execute(
            """SELECT b.day, r.id, r.vehicle_type, r.cargo_type, r.quantity, r.quantity_unit
               FROM bookings b JOIN manager_requests r ON r.booking_id=b.id WHERE b.id=?""",
            (booking_id,),
        ).fetchone()
        if not row:
            raise ManagerError("not_found", f"Booking {booking_id!r} not found", 404)
        bday, req_id, vtype, cargo, est_q, est_u = row
        cur_rev = day_revision(conn, bday)
        if cur_rev != body.expected_revision:
            raise ManagerError("stale_revision", "Refresh shift day before recording completion", 409, day=bday, revision=cur_rev)

        arr_row = conn.execute(
            "SELECT occurred_at FROM manager_events WHERE booking_id=? AND event='arrival' AND julianday(written_at)<=julianday(?)", (booking_id, now_utc)
        ).fetchone()
        if not arr_row:
            raise ManagerError("invalid_transition", "Record gate arrival before completion", 409)
        if parse_aware_ts(arr_row[0]) > occ:
            raise ManagerError("invalid_sequence", "Completion cannot precede gate arrival", 422)

        existing_yard = {
            r[0]: r[1]
            for r in conn.execute(
                """SELECT event, occurred_at FROM yard_events
                   WHERE booking_id=? AND julianday(written_at)<=julianday(?) AND julianday(occurred_at)<=julianday(?)""",
                (booking_id, now_utc, now_utc),
            )
        }

        def _archive_future_historical_yard(ev_name: str) -> None:
            fut = conn.execute(
                """SELECT occurred_at, written_at, payload FROM yard_events
                   WHERE booking_id=? AND event=? AND (julianday(written_at)>julianday(?) OR julianday(occurred_at)>julianday(?))""",
                (booking_id, ev_name, now_utc, now_utc),
            ).fetchone()
            if fut:
                conn.execute(
                    """INSERT INTO request_revisions(request_id, revision, kind, snapshot, effective_at, recorded_at)
                       SELECT ?, COALESCE(MAX(revision), 0) + 1, 'historical_outcome_archived', ?, ?, ?
                       FROM request_revisions WHERE request_id=?""",
                    (req_id, encode({"event": ev_name, "historical_occurred_at": fut[0], "historical_written_at": fut[1], "payload": fut[2]}), now_utc, now_utc, req_id),
                )
                conn.execute("DELETE FROM yard_events WHERE booking_id=? AND event=?", (booking_id, ev_name))

        unloading = body.expected_stage == "unloading_finish"
        order_closed = not unloading or vtype == "lorry"
        details = {}
        if unloading:
            if "unloading_finish" in existing_yard:
                raise ManagerError("duplicate_event", "Unloading completion already recorded; use stock_visible for the second container milestone", 409)
            _archive_future_historical_yard("unloading_finish")
            # Validate optional actual quantity/unit
            exp_unit = EXPECTED_UNIT.get(cargo)
            act_q = body.actual_quantity
            act_u = body.actual_unit
            if body.quantity_confirmed and act_q is None and est_q is not None:
                act_q, act_u = est_q, est_u
            if act_q is not None:
                if act_u is None:
                    act_u = exp_unit
                elif exp_unit and act_u != exp_unit:
                    raise ManagerError("contradictory_unit", f"{cargo} cargo requires unit {exp_unit!r}", 422)

            y_payload: dict[str, Any] = {"stage": "unloading_finish", "origin": "local"}
            if act_q is not None:
                y_payload["actual_quantity"] = act_q
                y_payload["actual_unit"] = act_u
                conn.execute(
                    """INSERT INTO cargo_quantities
                       (id, request_id, booking_id, kind, quantity, unit, source, effective_at, recorded_at)
                       VALUES (?, ?, ?, 'actual', ?, ?, 'manager_unloading', ?, ?)""",
                    (f"QTY-ACT-{uuid4().hex[:8]}", req_id, booking_id, act_q, act_u, occ_utc, now_utc),
                )
            conn.execute(
                "INSERT INTO yard_events(booking_id, event, occurred_at, written_at, payload) VALUES (?, 'unloading_finish', ?, ?, ?)",
                (booking_id, occ_utc, now_utc, encode(y_payload)),
            )
            # Start 30-minute bay release buffer ONCE on unloading_finish
            buf_end = occ + timedelta(minutes=30)
            conn.execute(
                """INSERT OR REPLACE INTO crew_assignment_intervals
                   (id, booking_id, shift_date, stage, worker_ids, bay_id, start_at, end_at,
                    planned, trigger_code, effective_at, recorded_at, origin)
                   VALUES (?, ?, ?, 'buffer', '[]', 'D1', ?, ?, 0, 'unloading_finish', ?, ?, 'local')""",
                (f"BUF-{booking_id}", booking_id, occ.date().isoformat(), occ_utc, to_utc_iso(buf_end), occ_utc, now_utc),
            )
            details = {
                "bay_release_at": buf_end.isoformat(),
                "estimated_quantity": est_q, "actual_quantity": act_q, "actual_unit": act_u,
            }
        else:
            if vtype == "lorry":
                raise ManagerError("invalid_event", "Lorries complete on unloading_finish and have no stock_visible milestone", 422)
            if "unloading_finish" not in existing_yard:
                raise ManagerError("invalid_sequence", "Record unloading_finish before stock_visible", 409)
            if "stock_visible" in existing_yard:
                raise ManagerError("duplicate_event", "stock_visible already recorded", 409)
            if parse_aware_ts(existing_yard["unloading_finish"]) > occ:
                raise ManagerError("invalid_sequence", "stock_visible cannot precede unloading_finish", 422)

            _archive_future_historical_yard("stock_visible")
            conn.execute(
                "INSERT INTO yard_events(booking_id, event, occurred_at, written_at, payload) VALUES (?, 'stock_visible', ?, ?, ?)",
                (booking_id, occ_utc, now_utc, encode({"origin": "local"})),
            )

        # A lorry's unloading closes its order. Departure requires separate evidence.
        if order_closed:
            conn.execute(
                "INSERT OR IGNORE INTO manager_events(booking_id, event, occurred_at, written_at, payload) VALUES (?, 'complete', ?, ?, '{}')",
                (booking_id, occ_utc, now_utc),
            )
        conn.execute("UPDATE manager_requests SET handover_at=COALESCE(handover_at, ?) WHERE id=?", (now_utc, req_id))
        response = {
            "booking_id": booking_id, "milestone": body.expected_stage, "occurred_at": occ.isoformat(),
            "buffer_started": unloading, "order_closed": order_closed,
            "next_milestone": None if order_closed else "stock_visible",
            "revision": advance_day(conn, bday),
            "change_version": bump_change_version(conn, now_myt, f"{body.expected_stage}:{booking_id}"),
            **details,
        }
        remember(conn, scope, idempotency_key, fp, response)
        return response
