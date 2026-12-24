"""Atomic, journalled, idempotent importer for PrideLogix SQLite history exchange files."""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..database import digest, encode, foreign_keys, initialize
from ..transactions import write_transaction
from .import_requests import import_requests
from .runtime import bump_change_version, get_state, set_state
from .schema import (
    HISTORY_CONTRACT,
    assert_safe_import_paths,
    normalize_company_name,
    parse_aware_ts,
    to_utc_iso,
)
from .validator import HistoryRows, inspect_history


class HistoryValidationError(ValueError):
    def __init__(self, report: dict[str, Any]):
        self.report = report
        super().__init__(
            f"History source failed validation with {len(report['errors'])} error(s): "
            f"{report['errors'][:5]}"
        )


def import_history(
    source_path: Path,
    target_db: Path,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Validate and atomically import a PrideLogix SQLite exchange file into a working database.

    - Re-importing the exact same (dataset_id, content_digest) is a clean idempotent no-op.
    - Conflicting IDs with changed payloads raise ValueError without mutating existing records.
    - Outbound source rows are preserved in the journal summary and excluded from inbound tables.
    - Any mid-import exception rolls back the entire SQLite transaction cleanly.
    """
    src, dst = assert_safe_import_paths(Path(source_path), Path(target_db))
    report, rows = inspect_history(src)
    if not report["valid"] or rows is None:
        raise HistoryValidationError(report)

    dataset_id = str(report["dataset_id"])
    content_digest = str(report["sha256"])
    version = str(report["version"] or "1.0.0")
    seed_val = int(report["seed"]) if str(report["seed"]).isdigit() else None

    dst.parent.mkdir(parents=True, exist_ok=True)
    initialize(dst, allow_populated=True)
    instant = now or datetime.now(timezone.utc)
    imported_at = to_utc_iso(instant)
    counts = {
        "customers": 0,
        "aliases": 0,
        "preferences": 0,
        "calendar_disruptions": 0,
        "weekly_defaults": 0,
        "roster_overrides": 0,
        "workers": 0,
        "attendance": 0,
        "reserve_pools": 0,
        "staffing_decisions": 0,
        "inbound_requests": 0,
        "outbound_skipped": 0,
        "bookings": 0,
        "arrivals": 0,
        "cargo_quantities": 0,
        "crew_intervals": 0,
        "yard_outcomes": 0,
        "match_reviews_queued": 0,
    }

    with write_transaction(dst) as conn:
        existing_journal = conn.execute(
            "SELECT status, summary, imported_at FROM import_journal WHERE dataset_id=? AND content_digest=?",
            (dataset_id, content_digest),
        ).fetchone()
        if existing_journal and existing_journal[0] == "applied":
            change = get_state(conn, "change_version", {"version": 0})
            return {
                "status": "already_imported",
                "noop": True,
                "dataset_id": dataset_id,
                "content_digest": content_digest,
                "imported_at": existing_journal[2],
                "summary": json.loads(existing_journal[1]),
                "validation": report,
                "change_version": change["version"],
            }

        _customers(conn, rows, counts, dataset_id)
        _calendar(conn, rows, counts)
        _workforce(conn, rows, counts)
        bookings = import_requests(conn, rows, counts)
        _quantities_and_arrivals(conn, rows, counts, bookings)
        _crew_intervals(conn, rows, counts, bookings)
        _yard_outcomes(conn, rows, counts, bookings)
        _staffing_decisions(conn, rows, counts)

        summary = {
            "counts": counts,
            "coverage": report["coverage"],
            "flagged_outbound_ids": report["flagged_outbound_ids"],
        }
        conn.execute(
            """INSERT INTO import_journal
               (dataset_id, content_digest, version, seed, source_name, contract, status, summary, imported_at)
               VALUES (?, ?, ?, ?, ?, ?, 'applied', ?, ?)""",
            (
                dataset_id,
                content_digest,
                version,
                seed_val,
                src.name,
                HISTORY_CONTRACT,
                encode(summary),
                imported_at,
            ),
        )
        if report["coverage"]["last_month"]:
            set_state(conn, "history_coverage", report["coverage"], imported_at)
        version_number = bump_change_version(conn, instant, f"history_import:{dataset_id}")
        foreign_keys(conn)

    return {
        "status": "applied",
        "noop": False,
        "dataset_id": dataset_id,
        "content_digest": content_digest,
        "target_db": str(dst),
        "imported_at": imported_at,
        "summary": summary,
        "validation": report,
        "change_version": version_number,
    }


def _customers(
    conn: sqlite3.Connection, rows: HistoryRows, counts: dict[str, int], dataset_id: str,
) -> None:
    for c in rows.customers:
        meta = {"display_name": c["display_name"], "group_name": c["group_name"], "dataset_id": dataset_id}
        existing = conn.execute("SELECT segment, metadata FROM customers WHERE id=?", (c["id"],)).fetchone()
        if existing:
            if existing[0] != c["segment"] or json.loads(existing[1]).get("display_name") != c["display_name"]:
                raise ValueError(f"Conflicting customer ID {c['id']!r} with changed payload")
        else:
            conn.execute(
                "INSERT INTO customers(id, created_at, segment, metadata) VALUES (?, ?, ?, ?)",
                (c["id"], to_utc_iso(parse_aware_ts(c["created_at"])), c["segment"], encode(meta)),
            )
            counts["customers"] += 1
        # Ensure primary display name is recorded as an approved alias for unique matching
        norm_primary = normalize_company_name(c["display_name"])
        if norm_primary:
            conn.execute(
                """INSERT OR IGNORE INTO customer_aliases
                   (customer_id, raw_name, normalized_name, approved, decided_at, actor)
                   VALUES (?, ?, ?, 1, ?, 'history-import')""",
                (c["id"], c["display_name"], norm_primary, to_utc_iso(parse_aware_ts(c["created_at"]))),
            )

    for al in rows.aliases:
        norm = normalize_company_name(al["alias_name"])
        if not norm:
            continue
        cur = conn.execute(
            """INSERT OR IGNORE INTO customer_aliases
               (customer_id, raw_name, normalized_name, approved, decided_at, actor)
               VALUES (?, ?, ?, ?, ?, 'history-import')""",
            (
                al["customer_id"],
                al["alias_name"],
                norm,
                int(al["approved"]),
                to_utc_iso(parse_aware_ts(al["recorded_at"])),
            ),
        )
        counts["aliases"] += cur.rowcount

    for pref in rows.preferences:
        cur = conn.execute(
            """INSERT OR IGNORE INTO customer_preferences
               (customer_id, revision, effective_at, recorded_at, preferred_weekday,
                arrival_preference, typical_vehicle, typical_cargo, lead_days, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                pref["customer_id"],
                int(pref["revision"]),
                to_utc_iso(parse_aware_ts(pref["effective_at"])),
                to_utc_iso(parse_aware_ts(pref["recorded_at"])),
                pref["preferred_weekday"],
                pref["arrival_preference"],
                pref["typical_vehicle"],
                pref["typical_cargo"],
                pref["lead_days"],
                pref["source"],
            ),
        )
        counts["preferences"] += cur.rowcount


def _calendar(
    conn: sqlite3.Connection, rows: HistoryRows, counts: dict[str, int],
) -> None:
    for ce in rows.cal_events:
        cur = conn.execute(
            """INSERT OR IGNORE INTO calendar_disruptions
               (id, day, kind, label, scope, customer_id, demand_factor, closed, effective_at, recorded_at, origin)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                ce["id"],
                ce["day"],
                ce["kind"],
                ce["label"],
                ce["scope"],
                ce["customer_id"],
                float(ce["demand_factor"]),
                int(ce["closed"]),
                to_utc_iso(parse_aware_ts(ce["effective_at"])),
                to_utc_iso(parse_aware_ts(ce["recorded_at"])),
                ce["origin"],
            ),
        )
        counts["calendar_disruptions"] += cur.rowcount

    for wd in rows.weekly_defaults:
        conn.execute(
            """INSERT INTO weekly_roster_defaults(weekday, headcount, shift_start, shift_end, closed, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(weekday) DO UPDATE SET
                 headcount=excluded.headcount, shift_start=excluded.shift_start,
                 shift_end=excluded.shift_end, closed=excluded.closed, updated_at=excluded.updated_at""",
            (
                int(wd["weekday"]),
                int(wd["headcount"]),
                wd["shift_start"],
                wd["shift_end"],
                int(wd["closed"]),
                to_utc_iso(parse_aware_ts(wd["updated_at"])),
            ),
        )
        counts["weekly_defaults"] += 1

    for ov in rows.roster_overrides:
        cur = conn.execute(
            """INSERT OR IGNORE INTO roster_overrides(day, headcount, reason, effective_at, recorded_at, actor)
               VALUES (?, ?, ?, ?, ?, 'history-import')""",
            (
                ov["day"],
                int(ov["headcount"]),
                ov["reason"],
                to_utc_iso(parse_aware_ts(ov["effective_at"])),
                to_utc_iso(parse_aware_ts(ov["recorded_at"])),
            ),
        )
        counts["roster_overrides"] += cur.rowcount


def _workforce(
    conn: sqlite3.Connection, rows: HistoryRows, counts: dict[str, int],
) -> None:
    for wp in rows.workers:
        cur = conn.execute(
            """INSERT OR IGNORE INTO worker_profiles(id, display_name, qualifications, active, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (
                wp["id"],
                wp["display_name"],
                wp["qualifications"],
                int(wp["active"]),
                to_utc_iso(parse_aware_ts(wp["created_at"])),
            ),
        )
        counts["workers"] += cur.rowcount

    for att in rows.attendance:
        cur = conn.execute(
            """INSERT OR IGNORE INTO workforce_attendance
               (id, day, worker_id, role, status, start_at, end_at, effective_at, recorded_at, origin)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                att["id"],
                att["day"],
                att["worker_id"],
                att["role"],
                att["status"],
                to_utc_iso(parse_aware_ts(att["start_at"])) if att["start_at"] else None,
                to_utc_iso(parse_aware_ts(att["end_at"])) if att["end_at"] else None,
                to_utc_iso(parse_aware_ts(att["effective_at"])),
                to_utc_iso(parse_aware_ts(att["recorded_at"])),
                att["origin"],
            ),
        )
        counts["attendance"] += cur.rowcount

    for pool in rows.reserve_pools:
        cur = conn.execute(
            """INSERT OR IGNORE INTO reserve_pools(week_start, workers, effective_at, recorded_at, actor)
               VALUES (?, ?, ?, ?, 'history-import')""",
            (
                pool["week_start"],
                int(pool["workers"]),
                to_utc_iso(parse_aware_ts(pool["effective_at"])),
                to_utc_iso(parse_aware_ts(pool["recorded_at"])),
            ),
        )
        counts["reserve_pools"] += cur.rowcount


def _quantities_and_arrivals(
    conn: sqlite3.Connection, rows: HistoryRows, counts: dict[str, int], booking_by_req: dict[str, str | None],
) -> None:
    for cq in rows.cargo_quants:
        if cq["request_id"] not in booking_by_req:
            continue
        cur = conn.execute(
            """INSERT OR IGNORE INTO cargo_quantities
               (id, request_id, booking_id, kind, quantity, unit, source, effective_at, recorded_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                cq["id"],
                cq["request_id"],
                booking_by_req.get(cq["request_id"]),
                cq["kind"],
                cq["quantity"],
                cq["unit"],
                cq["source"],
                to_utc_iso(parse_aware_ts(cq["effective_at"])),
                to_utc_iso(parse_aware_ts(cq["recorded_at"])),
            ),
        )
        counts["cargo_quantities"] += cur.rowcount

    # Gate arrivals belong to confirmed bookings.
    for arr in rows.arrivals:
        rid = arr["request_id"]
        bid = booking_by_req.get(rid)
        if not bid:
            continue
        occ_utc = to_utc_iso(parse_aware_ts(arr["occurred_at"]))
        rec_utc = to_utc_iso(parse_aware_ts(arr["recorded_at"]))
        cur = conn.execute(
            """INSERT OR IGNORE INTO manager_events(booking_id, event, occurred_at, written_at, payload)
               VALUES (?, 'arrival', ?, ?, ?)""",
            (bid, occ_utc, rec_utc, encode({"origin": arr["origin"], "source_request_id": rid})),
        )
        counts["arrivals"] += cur.rowcount


def _crew_intervals(
    conn: sqlite3.Connection, rows: HistoryRows, counts: dict[str, int], booking_by_req: dict[str, str | None],
) -> None:
    seg_counters: dict[str, int] = defaultdict(int)
    for iv in rows.crew_intervals:
        rid = iv["request_id"]
        bid = booking_by_req.get(rid)
        if not bid:
            continue
        start_utc = to_utc_iso(parse_aware_ts(iv["start_at"]))
        end_utc = to_utc_iso(parse_aware_ts(iv["end_at"]))
        eff_utc = to_utc_iso(parse_aware_ts(iv["effective_at"]))
        rec_utc = to_utc_iso(parse_aware_ts(iv["recorded_at"]))
        cur = conn.execute(
            """INSERT OR IGNORE INTO crew_assignment_intervals
               (id, booking_id, shift_date, stage, worker_ids, bay_id, start_at, end_at,
                planned, trigger_code, effective_at, recorded_at, origin)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)""",
            (
                iv["id"],
                bid,
                iv["shift_date"],
                iv["stage"],
                iv["worker_ids"],
                iv["bay_id"],
                start_utc,
                end_utc,
                iv["trigger_code"],
                eff_utc,
                rec_utc,
                iv["origin"],
            ),
        )
        counts["crew_intervals"] += cur.rowcount
        wids = json.loads(iv["worker_ids"])
        if iv["stage"] != "buffer" and len(wids) > 0:
            seg_counters[bid] += 1
            conn.execute(
                """INSERT OR IGNORE INTO service_segments
                   (booking_id, segment_no, shift_date, stage, start_at, end_at, workers, recorded_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (bid, seg_counters[bid], iv["shift_date"], iv["stage"], start_utc, end_utc, len(wids), rec_utc),
            )


def _yard_outcomes(
    conn: sqlite3.Connection, rows: HistoryRows, counts: dict[str, int], booking_by_req: dict[str, str | None],
) -> None:
    for out in rows.yard_outcomes:
        rid = out["request_id"]
        bid = booking_by_req.get(rid)
        if not bid:
            continue
        occ_utc = to_utc_iso(parse_aware_ts(out["occurred_at"]))
        rec_utc = to_utc_iso(parse_aware_ts(out["recorded_at"]))
        y_payload = {"origin": out["origin"]}
        if out["actual_quantity"] is not None:
            y_payload["actual_quantity"] = out["actual_quantity"]
            y_payload["actual_unit"] = out["actual_unit"]
        cur = conn.execute(
            """INSERT OR IGNORE INTO yard_events(booking_id, event, occurred_at, written_at, payload)
               VALUES (?, ?, ?, ?, ?)""",
            (bid, out["event"], occ_utc, rec_utc, encode(y_payload)),
        )
        counts["yard_outcomes"] += cur.rowcount


def _staffing_decisions(
    conn: sqlite3.Connection, rows: HistoryRows, counts: dict[str, int],
) -> None:
    for dec in rows.staffing_decs:
        sday = dec["service_day"]
        conn.execute("INSERT OR IGNORE INTO manager_days(day) VALUES (?)", (sday,))
        existing_max = conn.execute(
            "SELECT COALESCE(MAX(revision), 0) FROM staffing_decisions WHERE service_day=?", (sday,)
        ).fetchone()[0]
        eff_utc = to_utc_iso(parse_aware_ts(dec["effective_at"]))
        rec_utc = to_utc_iso(parse_aware_ts(dec["recorded_at"]))
        inputs_payload = {"origin": dec["origin"], "source_decision_id": dec["id"]}
        conn.execute(
            """INSERT INTO staffing_decisions(
                   service_day, phase, revision, cutoff, recorded_at, cap, recommendation,
                   approved, committed, attending, absent, offered, called, final,
                   forecast_id, input_digest, policy, reason, inputs
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?)""",
            (
                sday,
                dec["phase"],
                existing_max + 1,
                eff_utc,
                rec_utc,
                int(dec["cap"]),
                dec["recommended"],
                int(dec["applied"]),
                dec["committed"],
                dec["attending"],
                dec["absent"],
                dec["offered"],
                dec["called"],
                dec["final"],
                digest(inputs_payload),
                dec["policy"],
                dec["reason"],
                encode(inputs_payload),
            ),
        )
        counts["staffing_decisions"] += 1
