"""Private manager readers retain OMS fields. Use export_inbound for research extracts."""
import csv
import json
from contextlib import closing
from pathlib import Path

from sqlalchemy import text

from .database import connect, digest, engine


def read_customers(path: Path) -> list[dict]:
    with closing(connect(path, readonly=True)) as conn:
        rows = conn.execute(
            "SELECT id, created_at, segment, metadata FROM customers ORDER BY id"
        ).fetchall()
    return [
        {"customer_id": cid, "created_at": created_at, "segment": segment, "metadata": json.loads(meta)}
        for cid, created_at, segment, meta in rows
    ]


def read_request_history(path: Path) -> list[dict]:
    """Return every incoming request, including rejected and waitlisted entries."""
    with closing(connect(path, readonly=True)) as conn:
        rows = conn.execute(
            """SELECT r.id, r.customer_id, r.requested_day, r.status, r.created_at, r.booking_id,
                      r.vehicle_type, r.vehicle_format, r.cargo_type, r.quantity, r.urgent, r.payload,
                      b.day AS confirmed_day
               FROM manager_requests r
               LEFT JOIN bookings b ON b.id = r.booking_id
               ORDER BY r.requested_day, COALESCE(r.created_at, ''), r.id"""
        ).fetchall()
        outcomes = {}
        for req_id, outcome, target_day, reason_code, recorded_at in conn.execute(
            """SELECT request_id, outcome, target_day, reason_code, recorded_at
               FROM manager_request_outcomes ORDER BY id"""
        ):
            outcomes.setdefault(req_id, []).append({
                "outcome": outcome, "target_day": target_day,
                "reason_code": reason_code, "recorded_at": recorded_at,
            })
    records = []
    for (req_id, customer_id, req_day, status, created_at, booking_id,
         vtype, vformat, cargo, quantity, urgent, raw_payload, confirmed_day) in rows:
        payload = json.loads(raw_payload)
        records.append({
            "request_id": req_id,
            "customer_id": customer_id,
            "reference": payload.get("reference", ""),
            "requested_day": req_day,
            "confirmed_day": confirmed_day,
            "status": "cancelled" if any(item["outcome"] == "cancelled"
                                           for item in outcomes.get(req_id, [])) else status,
            "created_at": created_at,
            "booking_id": booking_id,
            "direction": payload.get("direction", "inbound"),
            "vehicle_type": vtype or payload.get("vehicle_type"),
            "vehicle_format": vformat or payload.get("vehicle_format"),
            "cargo_type": cargo or (payload.get("load") or {}).get("cargo"),
            "quantity": quantity,
            "urgent": bool(urgent),
            "eta": payload.get("eta"),
            "outcomes": outcomes.get(req_id, []),
        })
    return records


def read_processing_and_yard(path: Path) -> dict[str, dict]:
    """Return operational events (arrival..complete) and V4 yard/putaway milestones per booking."""
    by_booking: dict[str, dict] = {}
    with closing(connect(path, readonly=True)) as conn:
        for bid, event, occurred_at, payload in conn.execute(
            "SELECT booking_id, event, occurred_at, payload FROM manager_events ORDER BY id"
        ):
            by_booking.setdefault(bid, {})[event] = {"occurred_at": occurred_at, **json.loads(payload)}
        for bid, event, occurred_at, payload in conn.execute(
            "SELECT booking_id, event, occurred_at, payload FROM yard_events ORDER BY id"
        ):
            by_booking.setdefault(bid, {})[event] = {"occurred_at": occurred_at, **json.loads(payload)}
    return by_booking


def read_workforce_history(path: Path) -> list[dict]:
    with closing(connect(path, readonly=True)) as conn:
        rows = conn.execute(
            """SELECT day, available_workers, recommended_workers, actual_workers, policy_source, recorded_at
               FROM shift_workforce ORDER BY day"""
        ).fetchall()
    return [
        {
            "day": day, "available_workers": avail, "recommended_workers": rec,
            "actual_workers": actual, "policy_source": source, "recorded_at": recorded_at,
        }
        for day, avail, rec, actual, source, recorded_at in rows
    ]

def export_inbound(path: Path, destination: Path) -> dict[str, int]:
    """Write one read-only v6 snapshot. Keep stable keys, units and times, exclude raw payloads and notes."""
    queries = {
        "requests": """SELECT id AS request_id, customer_id, requested_day, created_at, booking_id,
                       vehicle_type, vehicle_format, cargo_type, quantity, quantity_unit, urgent,
                       json_extract(payload,'$.eta') AS eta FROM inbound ORDER BY id""",
        "outcomes": """SELECT id,request_id,outcome,target_day,effective_at,recorded_at
                       FROM manager_request_outcomes WHERE request_id IN (SELECT id FROM inbound) ORDER BY id""",
        "revisions": """SELECT request_id,revision,kind,effective_at,recorded_at,
                        json_extract(snapshot,'$.input.eta') AS eta FROM request_revisions
                        WHERE request_id IN (SELECT id FROM inbound) ORDER BY request_id,revision""",
        "segments": """SELECT booking_id,segment_no,shift_date,stage,start_at,end_at,workers,recorded_at
                       FROM service_segments WHERE booking_id IN (SELECT booking_id FROM inbound)
                       ORDER BY booking_id,segment_no""",
        "decisions": """SELECT service_day,phase,revision,cutoff,recorded_at,cap,recommendation,approved,
                        committed,attending,absent,offered,called,final,forecast_id,input_digest
                        FROM staffing_decisions ORDER BY service_day,revision""",
        "workforce": """SELECT day,available_workers,recommended_workers,actual_workers,recorded_at
                        FROM shift_workforce ORDER BY day""",
    }
    for table in ("manager_events", "yard_events"):
        queries[table] = f"""SELECT id,booking_id,event,occurred_at,written_at FROM {table}
                            WHERE booking_id IN (SELECT booking_id FROM inbound) ORDER BY id"""
    inbound = """WITH inbound AS (SELECT id,customer_id,requested_day,created_at,booking_id,vehicle_type,
                 vehicle_format,cargo_type,quantity,quantity_unit,urgent,payload FROM manager_requests
                 WHERE json_extract(payload,'$.direction')='inbound') """
    counts = {}
    with engine(path, readonly=True).connect() as sql:
        sql.exec_driver_sql("BEGIN")
        if sql.exec_driver_sql("PRAGMA user_version").scalar() < 6:
            raise ValueError("Export requires a migrated v6+ copy")
        destination.mkdir(parents=True, exist_ok=False)
        for name, query in queries.items():
            result = sql.execute(text(inbound + query)).mappings()
            with (destination / f"{name}.csv").open("x", encoding="utf-8", newline="") as out:
                writer = csv.DictWriter(out, fieldnames=list(result.keys()), lineterminator="\n")
                writer.writeheader()
                counts[name] = 0
                for row in result:
                    values = dict(row)
                    for key in ("customer_id", "request_id", "booking_id"):
                        if values.get(key) is not None:
                            values[key] = digest(["account" if key == "customer_id" else "vehicle", values[key]])
                    writer.writerow(values)
                    counts[name] += 1
    return counts
