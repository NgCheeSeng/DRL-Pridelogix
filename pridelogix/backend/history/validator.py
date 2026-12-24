"""Read-only validator for PrideLogix SQLite history exchange files."""
from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from ..contracts import EXPECTED_UNIT, VALID_FORMATS
from .schema import (
    HISTORY_CONTRACT,
    HISTORY_SCHEMA_VERSION,
    TEMPLATE_TABLES,
    file_sha256,
    parse_aware_ts,
)

EXPECTED_FULL_MONTHS = tuple(
    f"{year}-{month:02d}"
    for year, month in (
        *[(2025, m) for m in range(1, 13)],
        *[(2026, m) for m in range(1, 13)],
        (2027, 1),
    )
)


Row = dict[str, Any]


@dataclass(frozen=True)
class HistoryRows:
    """One consistent read. Only these exact records can be imported after validation."""
    customers: list[Row]
    aliases: list[Row]
    preferences: list[Row]
    cal_events: list[Row]
    weekly_defaults: list[Row]
    roster_overrides: list[Row]
    workers: list[Row]
    attendance: list[Row]
    reserve_pools: list[Row]
    staffing_decs: list[Row]
    requests: list[Row]
    req_events: list[Row]
    arrivals: list[Row]
    cargo_quants: list[Row]
    crew_intervals: list[Row]
    yard_outcomes: list[Row]


def _read_rows(conn: sqlite3.Connection) -> HistoryRows:
    def records(query: str) -> list[Row]:
        return [dict(row) for row in conn.execute(query)]

    return HistoryRows(
        customers=records("SELECT * FROM customers ORDER BY id"),
        aliases=records("SELECT * FROM customer_aliases ORDER BY id"),
        preferences=records("SELECT * FROM customer_preferences ORDER BY customer_id, revision"),
        cal_events=records("SELECT * FROM calendar_events ORDER BY day, id"),
        weekly_defaults=records("SELECT * FROM weekly_roster_defaults ORDER BY weekday"),
        roster_overrides=records("SELECT * FROM roster_overrides ORDER BY day"),
        workers=records("SELECT * FROM worker_profiles ORDER BY id"),
        attendance=records("SELECT * FROM workforce_attendance ORDER BY day, id"),
        reserve_pools=records("SELECT * FROM reserve_pools ORDER BY week_start"),
        staffing_decs=records("SELECT * FROM staffing_decisions ORDER BY service_day, effective_at, id"),
        requests=records("SELECT * FROM requests ORDER BY submitted_at, id"),
        req_events=records("SELECT * FROM request_events ORDER BY recorded_at, id"),
        arrivals=records("SELECT * FROM arrivals ORDER BY occurred_at, request_id"),
        cargo_quants=records("SELECT * FROM cargo_quantities ORDER BY recorded_at, id"),
        crew_intervals=records("SELECT * FROM crew_intervals ORDER BY start_at, id"),
        yard_outcomes=records("SELECT * FROM yard_outcomes ORDER BY occurred_at, id"),
    )


def _add_error(errors: list[dict[str, Any]], table: str, record_id: str, code: str, message: str) -> None:
    errors.append({"table": table, "record_id": str(record_id), "code": code, "message": message})


def _open_readonly(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def validate_history_source(source_path: Path, *, report_path: Path | None = None) -> dict[str, Any]:
    report, _ = inspect_history(source_path)
    if report_path is not None:
        rp = Path(report_path)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return report


def inspect_history(source_path: Path) -> tuple[dict[str, Any], HistoryRows | None]:
    """Read the source once and turn invalid files into a validation result before any write."""
    try:
        return _inspect_database(source_path)
    except (sqlite3.DatabaseError, OSError, KeyError) as error:
        return {
            "valid": False, "source": str(source_path),
            "errors": [{"table": "sqlite", "record_id": "source", "code": "invalid_source",
                        "message": f"Unable to read the history exchange file. {error}"}],
        }, None


def _inspect_database(source_path: Path) -> tuple[dict[str, Any], HistoryRows | None]:
    src = Path(source_path).resolve(strict=True)
    errors: list[dict[str, Any]] = []
    sha = file_sha256(src)

    with closing(_open_readonly(src)) as conn:
        conn.execute("BEGIN")
        if [tuple(r) for r in conn.execute("PRAGMA integrity_check").fetchall()] != [("ok",)]:
            _add_error(errors, "sqlite", "PRAGMA", "integrity_check", "SQLite integrity_check failed")

        fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()
        for row in fk_rows:
            _add_error(
                errors,
                str(row[0]),
                str(row[1]),
                "foreign_key_violation",
                f"Invalid foreign key reference to {row[2]} (fkid={row[3]})",
            )

        existing_tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        missing_tables = [t for t in TEMPLATE_TABLES if t not in existing_tables]
        for t in missing_tables:
            _add_error(errors, t, t, "missing_table", f"Required table {t!r} is missing")
        if missing_tables:
            report = {
                "valid": False,
                "source": str(src),
                "sha256": sha,
                "errors": errors,
            }
            return report, None

        meta = {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM metadata")}
        if meta.get("contract") != HISTORY_CONTRACT:
            _add_error(
                errors,
                "metadata",
                "contract",
                "invalid_contract",
                f"Expected contract {HISTORY_CONTRACT!r}, got {meta.get('contract')!r}",
            )
        if str(meta.get("schema_version")) != str(HISTORY_SCHEMA_VERSION):
            _add_error(
                errors,
                "metadata",
                "schema_version",
                "invalid_schema_version",
                f"Expected schema_version {HISTORY_SCHEMA_VERSION}, got {meta.get('schema_version')!r}",
            )
        if not meta.get("dataset_id"):
            _add_error(errors, "metadata", "dataset_id", "missing_metadata", "dataset_id is required")
        rows = _read_rows(conn)
    return _validate_records(rows, meta, errors, src, sha), rows


def _validate_reference_data(rows: HistoryRows, errors: list[Row]) -> int:
    for cust in rows.customers:
        try:
            parse_aware_ts(cust["created_at"], field="created_at")
        except ValueError as exc:
            _add_error(errors, "customers", cust["id"], "invalid_timestamp", str(exc))

    for row in rows.aliases:
        for col in ("effective_at", "recorded_at"):
            try:
                parse_aware_ts(row[col], field=col)
            except ValueError as exc:
                _add_error(errors, "customer_aliases", row["id"], "invalid_timestamp", str(exc))

    for row in rows.preferences:
        for col in ("effective_at", "recorded_at"):
            try:
                parse_aware_ts(row[col], field=col)
            except ValueError as exc:
                _add_error(
                    errors,
                    "customer_preferences",
                    f"{row['customer_id']}#r{row['revision']}",
                    "invalid_timestamp",
                    str(exc),
                )

    disruptions_count = 0
    for row in rows.cal_events:
        if row["kind"] in ("closure", "disruption", "bay_outage", "delay") or row["closed"]:
            disruptions_count += 1
        try:
            date.fromisoformat(row["day"])
        except ValueError:
            _add_error(errors, "calendar_events", row["id"], "invalid_date", f"Invalid day {row['day']!r}")
        for col in ("effective_at", "recorded_at"):
            try:
                parse_aware_ts(row[col], field=col)
            except ValueError as exc:
                _add_error(errors, "calendar_events", row["id"], "invalid_timestamp", str(exc))

    for dec in rows.staffing_decs:
        did = dec["id"]
        cap = dec["cap"]
        if dec["committed"] is not None and dec["committed"] > cap:
            _add_error(errors, "staffing_decisions", did, "cap_exceeded", f"committed={dec['committed']} > cap={cap}")
        if dec["final"] is not None and dec["final"] > cap:
            _add_error(errors, "staffing_decisions", did, "cap_exceeded", f"final={dec['final']} > cap={cap}")
        if dec["applied"] > cap:
            _add_error(errors, "staffing_decisions", did, "cap_exceeded", f"applied={dec['applied']} > cap={cap}")
        for col in ("effective_at", "recorded_at"):
            try:
                parse_aware_ts(dec[col], field=col)
            except ValueError as exc:
                _add_error(errors, "staffing_decisions", did, "invalid_timestamp", str(exc))
    return disruptions_count


def _validate_records(
    rows: HistoryRows, meta: dict[str, str], errors: list[Row], src: Path, sha: str,
) -> dict[str, Any]:
    disruptions_count = _validate_reference_data(rows, errors)
    customers = {row["id"] for row in rows.customers}
    # Requests validation
    req_by_id: dict[str, dict[str, Any]] = {}
    flagged_outbound: list[str] = []
    missing_fields: Counter[str] = Counter()
    totals_by_vehicle: Counter[str] = Counter()
    totals_by_customer: Counter[str] = Counter()
    months_present: set[str] = set()
    delayed_entries = 0

    for req in rows.requests:
        rid = req["id"]
        req_by_id[rid] = req
        if req["direction"] == "outbound":
            flagged_outbound.append(rid)
        else:
            totals_by_vehicle[req["vehicle_type"]] += 1
            totals_by_customer[req["customer_id"] or "UNIDENTIFIED"] += 1
        try:
            rday = date.fromisoformat(req["requested_day"])
            months_present.add(rday.strftime("%Y-%m"))
        except ValueError:
            _add_error(errors, "requests", rid, "invalid_date", f"Invalid requested_day {req['requested_day']!r}")
        for col in ("submitted_at", "recorded_at"):
            try:
                parse_aware_ts(req[col], field=col)
            except ValueError as exc:
                _add_error(errors, "requests", rid, "invalid_timestamp", str(exc))
        try:
            sub_ts = parse_aware_ts(req["submitted_at"])
            rec_ts = parse_aware_ts(req["recorded_at"])
            if rec_ts > sub_ts:
                delayed_entries += 1
        except ValueError:
            pass
        if req["vehicle_format"] not in VALID_FORMATS.get(req["vehicle_type"], set()):
            _add_error(
                errors,
                "requests",
                rid,
                "invalid_vehicle_format",
                f"Format {req['vehicle_format']!r} incompatible with vehicle_type {req['vehicle_type']!r}",
            )
        expected_unit = EXPECTED_UNIT.get(req["cargo_type"])
        est_q, est_u = req["estimated_quantity"], req["estimated_unit"]
        if est_q is not None and est_u is None:
            _add_error(errors, "requests", rid, "missing_unit", "estimated_quantity provided without estimated_unit")
        if est_u is not None and est_u != expected_unit:
            _add_error(
                errors,
                "requests",
                rid,
                "contradictory_unit",
                f"estimated_unit={est_u!r} contradicts cargo_type={req['cargo_type']!r} (expected {expected_unit!r})",
            )
        if est_q is None:
            missing_fields["requests.estimated_quantity"] += 1
        if req["customer_id"] is None:
            missing_fields["requests.customer_id"] += 1
        elif req["customer_id"] not in customers:
            _add_error(errors, "requests", rid, "unknown_customer", f"Unknown customer_id {req['customer_id']!r}")
    _validate_quantities(rows, req_by_id, errors)
    arrival_by_req, outcomes_by_req, delayed_events = _validate_events(rows, req_by_id, errors)
    _validate_crew(rows, req_by_id, errors)

    # Open tails: arrived inbound requests lacking terminal completion milestone
    open_tails: list[str] = []
    for rid in sorted(arrival_by_req):
        req = req_by_id[rid]
        if req["direction"] == "outbound":
            continue
        ev_map = outcomes_by_req.get(rid, {})
        done = ("stock_visible" in ev_map) if req["vehicle_type"] == "container" else ("unloading_finish" in ev_map)
        if not done:
            open_tails.append(rid)

    months_sorted = sorted(months_present)
    missing_full_months = [m for m in EXPECTED_FULL_MONTHS if m not in months_present]

    return {
        "valid": len(errors) == 0,
        "source": str(src),
        "sha256": sha,
        "contract": meta.get("contract"),
        "schema_version": meta.get("schema_version"),
        "dataset_id": meta.get("dataset_id"),
        "version": meta.get("version"),
        "seed": meta.get("seed"),
        "synthetic_label": meta.get("synthetic_label", "synthetic"),
        "coverage": {
            "months_covered": months_sorted,
            "month_count": len(months_sorted),
            "full_25_month_complete": len(missing_full_months) == 0,
            "missing_months_for_full_25m": missing_full_months,
            "first_month": months_sorted[0] if months_sorted else None,
            "last_month": months_sorted[-1] if months_sorted else None,
        },
        "totals": {
            "customers": len(rows.customers),
            "aliases": len(rows.aliases),
            "preferences": len(rows.preferences),
            "requests_total": len(rows.requests),
            "requests_inbound": len(rows.requests) - len(flagged_outbound),
            "requests_outbound_flagged": len(flagged_outbound),
            "by_vehicle": dict(totals_by_vehicle),
            "by_customer": dict(totals_by_customer),
            "arrivals": len(arrival_by_req),
            "crew_intervals": len(rows.crew_intervals),
            "yard_outcomes": len(rows.yard_outcomes),
            "staffing_decisions": len(rows.staffing_decs),
            "open_tails": len(open_tails),
            "open_tail_ids": open_tails,
            "delayed_entries": delayed_entries + delayed_events,
            "disruptions": disruptions_count,
            "missing_fields": dict(missing_fields),
        },
        "flagged_outbound_ids": sorted(flagged_outbound),
        "errors": errors,
    }


def _validate_quantities(rows: HistoryRows, req_by_id: dict[str, Row], errors: list[Row]) -> None:
    for row in rows.cargo_quants:
        qid = row["id"]
        req = req_by_id.get(row["request_id"])
        if req is None:
            _add_error(errors, "cargo_quantities", qid, "unknown_request", f"Unknown request_id {row['request_id']!r}")
            continue
        expected_unit = EXPECTED_UNIT.get(req["cargo_type"])
        if row["quantity"] is not None and row["unit"] is None:
            _add_error(errors, "cargo_quantities", qid, "missing_unit", "quantity supplied without unit")
        if row["unit"] is not None and row["unit"] != expected_unit:
            _add_error(
                errors,
                "cargo_quantities",
                qid,
                "contradictory_unit",
                f"unit={row['unit']!r} contradicts cargo_type={req['cargo_type']!r}",
            )
        for col in ("effective_at", "recorded_at"):
            try:
                parse_aware_ts(row[col], field=col)
            except ValueError as exc:
                _add_error(errors, "cargo_quantities", qid, "invalid_timestamp", str(exc))


def _validate_events(rows: HistoryRows, req_by_id: dict[str, Row], errors: list[Row]):
    delayed_entries = 0
    # Request events chronology
    events_by_req: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ev in rows.req_events:
        eid = ev["id"]
        if ev["request_id"] not in req_by_id:
            _add_error(errors, "request_events", eid, "unknown_request", f"Unknown request_id {ev['request_id']!r}")
            continue
        try:
            eff = parse_aware_ts(ev["effective_at"], field="effective_at")
            rec = parse_aware_ts(ev["recorded_at"], field="recorded_at")
            if rec > eff:
                delayed_entries += 1
        except ValueError as exc:
            _add_error(errors, "request_events", eid, "invalid_timestamp", str(exc))
        events_by_req[ev["request_id"]].append(ev)

    for rid, evs in events_by_req.items():
        kinds = [e["kind"] for e in evs]
        if kinds.count("submitted") > 1:
            _add_error(errors, "request_events", rid, "duplicate_submitted", "Multiple submitted events for request")

    # Arrivals validation
    arrival_by_req: dict[str, datetime] = {}
    for arr in rows.arrivals:
        rid = arr["request_id"]
        req = req_by_id.get(rid)
        if req is None:
            _add_error(errors, "arrivals", rid, "unknown_request", f"Unknown request_id {rid!r}")
            continue
        try:
            occ = parse_aware_ts(arr["occurred_at"], field="occurred_at")
            rec = parse_aware_ts(arr["recorded_at"], field="recorded_at")
            arrival_by_req[rid] = occ
            if rec > occ:
                delayed_entries += 1
            sub = parse_aware_ts(req["submitted_at"])
            if occ < sub:
                _add_error(errors, "arrivals", rid, "impossible_chronology", "Arrival occurred before submission")
        except ValueError as exc:
            _add_error(errors, "arrivals", rid, "invalid_timestamp", str(exc))

    # Yard outcomes chronology & unit validation
    outcomes_by_req: dict[str, dict[str, datetime]] = defaultdict(dict)
    for out in rows.yard_outcomes:
        oid = out["id"]
        rid = out["request_id"]
        req = req_by_id.get(rid)
        if req is None:
            _add_error(errors, "yard_outcomes", oid, "unknown_request", f"Unknown request_id {rid!r}")
            continue
        try:
            occ = parse_aware_ts(out["occurred_at"], field="occurred_at")
            rec = parse_aware_ts(out["recorded_at"], field="recorded_at")
            if rec > occ:
                delayed_entries += 1
            outcomes_by_req[rid][out["event"]] = occ
            if rid in arrival_by_req and occ < arrival_by_req[rid]:
                _add_error(
                    errors,
                    "yard_outcomes",
                    oid,
                    "impossible_stage_order",
                    f"{out['event']} occurred before gate arrival",
                )
        except ValueError as exc:
            _add_error(errors, "yard_outcomes", oid, "invalid_timestamp", str(exc))
        expected_unit = EXPECTED_UNIT.get(req["cargo_type"])
        if out["actual_quantity"] is not None and out["actual_unit"] is None:
            _add_error(errors, "yard_outcomes", oid, "missing_unit", "actual_quantity supplied without actual_unit")
        if out["actual_unit"] is not None and out["actual_unit"] != expected_unit:
            _add_error(
                errors,
                "yard_outcomes",
                oid,
                "contradictory_unit",
                f"actual_unit={out['actual_unit']!r} contradicts cargo_type={req['cargo_type']!r}",
            )

    for rid, ev_map in outcomes_by_req.items():
        req = req_by_id[rid]
        if req["vehicle_type"] == "lorry" and "stock_visible" in ev_map:
            _add_error(errors, "yard_outcomes", rid, "invalid_milestone", "Lorry cannot record stock_visible")
        if "stock_visible" in ev_map and "unloading_finish" not in ev_map:
            _add_error(errors, "yard_outcomes", rid, "impossible_stage_order", "stock_visible before unloading_finish")
        chain = ["container_dropoff", "unloading_finish", "checking_start", "putaway_finish", "stock_visible"]
        ordered = [ev_map[k] for k in chain if k in ev_map]
        if ordered != sorted(ordered):
            _add_error(errors, "yard_outcomes", rid, "impossible_stage_order", "Yard milestone timestamps out of order")
        if "empty_collection" in ev_map:
            if "unloading_finish" not in ev_map or ev_map["empty_collection"] < ev_map["unloading_finish"]:
                _add_error(errors, "yard_outcomes", rid, "impossible_stage_order", "empty_collection before unloading_finish")
        if "driver_departure" in ev_map and req["vehicle_type"] == "lorry":
            if "unloading_finish" not in ev_map or ev_map["driver_departure"] < ev_map["unloading_finish"]:
                _add_error(errors, "yard_outcomes", rid, "impossible_stage_order", "driver_departure before unloading_finish")
    return arrival_by_req, outcomes_by_req, delayed_entries


def _validate_crew(rows: HistoryRows, req_by_id: dict[str, Row], errors: list[Row]) -> None:
    workers = {worker["id"] for worker in rows.workers}
    roster_overrides = {row["day"]: row for row in rows.roster_overrides}
    weekly_defaults = {row["weekday"]: row for row in rows.weekly_defaults}

    # Effective daily staffing caps for cross-checking staffing_decisions and crew intervals
    def effective_cap_for(day_str: str) -> int | None:
        if day_str in roster_overrides:
            return int(roster_overrides[day_str]["headcount"])
        try:
            wd = date.fromisoformat(day_str).weekday()
        except ValueError:
            return None
        if wd in weekly_defaults:
            return 0 if weekly_defaults[wd]["closed"] else int(weekly_defaults[wd]["headcount"])
        return None

    # Crew intervals: chronological bounds, single unloading bay exclusivity, worker non-overlap, staffing caps
    parsed_intervals: list[tuple[dict[str, Any], datetime, datetime, list[str]]] = []
    for iv in rows.crew_intervals:
        iid = iv["id"]
        if iv["request_id"] not in req_by_id:
            _add_error(errors, "crew_intervals", iid, "unknown_request", f"Unknown request_id {iv['request_id']!r}")
        try:
            start_dt = parse_aware_ts(iv["start_at"], field="start_at")
            end_dt = parse_aware_ts(iv["end_at"], field="end_at")
            parse_aware_ts(iv["effective_at"], field="effective_at")
            parse_aware_ts(iv["recorded_at"], field="recorded_at")
            if end_dt <= start_dt:
                _add_error(errors, "crew_intervals", iid, "invalid_interval", "end_at must be strictly after start_at")
                continue
        except ValueError as exc:
            _add_error(errors, "crew_intervals", iid, "invalid_timestamp", str(exc))
            continue
        try:
            wids = json.loads(iv["worker_ids"])
            if not isinstance(wids, list) or not all(isinstance(w, str) for w in wids):
                raise ValueError("worker_ids must be a JSON string list")
        except (ValueError, TypeError) as exc:
            _add_error(errors, "crew_intervals", iid, "invalid_workers", str(exc))
            continue
        if len(wids) != len(set(wids)):
            _add_error(errors, "crew_intervals", iid, "duplicate_worker_in_interval", f"Duplicate worker in {wids}")
        if iv["stage"] != "buffer" and len(wids) == 0:
            _add_error(errors, "crew_intervals", iid, "empty_crew", "Active work stage requires at least one worker")
        for wid in wids:
            if workers and wid not in workers:
                _add_error(errors, "crew_intervals", iid, "unknown_worker", f"Unknown worker_id {wid!r}")
        parsed_intervals.append((iv, start_dt, end_dt, wids))

    # Stop comparing once the next interval starts after this one ends.
    parsed_intervals.sort(key=lambda item: (item[1], item[0]["id"]))
    bay_stages = {"setup", "unloading"}
    for i, (iv_a, s_a, e_a, w_a) in enumerate(parsed_intervals):
        req_a = req_by_id.get(iv_a["request_id"])
        if req_a and req_a["direction"] == "outbound":
            continue
        for j in range(i + 1, len(parsed_intervals)):
            iv_b, s_b, e_b, w_b = parsed_intervals[j]
            if s_b >= e_a:
                break
            req_b = req_by_id.get(iv_b["request_id"])
            if req_b and req_b["direction"] == "outbound":
                continue
            # Single-bay overlap check
            if iv_a["stage"] in bay_stages and iv_b["stage"] in bay_stages and iv_a["request_id"] != iv_b["request_id"]:
                _add_error(
                    errors,
                    "crew_intervals",
                    f"{iv_a['id']},{iv_b['id']}",
                    "overlapping_unload",
                    f"Simultaneous bay use between {iv_a['request_id']} and {iv_b['request_id']}",
                )
            # Worker double-allocation check
            shared_workers = sorted(set(w_a).intersection(w_b))
            if shared_workers:
                _add_error(
                    errors,
                    "crew_intervals",
                    f"{iv_a['id']},{iv_b['id']}",
                    "duplicate_worker_allocation",
                    f"Workers {shared_workers} assigned to overlapping intervals {iv_a['id']} and {iv_b['id']}",
                )

    # Check peak concurrent workers per day against staffing cap if defined
    intervals_by_day: dict[str, list[tuple[dict[str, Any], datetime, datetime, list[str]]]] = defaultdict(list)
    for item in parsed_intervals:
        intervals_by_day[item[0]["shift_date"]].append(item)
    for day_str, items in intervals_by_day.items():
        cap = effective_cap_for(day_str)
        if cap is None:
            continue
        points = sorted({it[1] for it in items})
        for pt in points:
            active_workers = set()
            for iv, s_dt, e_dt, wids in items:
                if s_dt <= pt < e_dt:
                    active_workers.update(wids)
            if len(active_workers) > cap:
                _add_error(
                    errors,
                    "crew_intervals",
                    day_str,
                    "staffing_cap_exceeded",
                    f"{len(active_workers)} concurrent workers on {day_str} exceeds cap {cap}",
                )
                break
