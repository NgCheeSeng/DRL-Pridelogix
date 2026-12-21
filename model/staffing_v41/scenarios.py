"""V4.1 scenario bundle validator and isolated sandbox manager importer.

Validates `pridelogix.scenarios.1` bundles and projects public scenario facts
(`customers`, `customer_preferences`, `calendar_events`, `requests`,
`request_details`, `request_events`, `arrivals`, `workforce`) into an isolated
manager pilot SQLite database (v6 schema) for supervised visualization.

Never reads or exports `simulator_truth` into the manager database, never
writes to `data/operational/` or `data/schedule.db`, and never records future
physical gates past the configured `as_of` clock cutoff.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from sqlalchemy import text

from pridelogix.domain import Booking
from pridelogix.inbound import DURATIONS, estimate as inbound_estimate
from pridelogix.manager import Decision, Intake, Load, Position, ReportedEta, Roster, ServiceEvent, Window, legacy_vehicle
from website_deployment import staffing
from website_deployment.database import connect, encode, foreign_keys
from website_deployment.manager_dispatch import LOCAL_TZ
from website_deployment.manager_service import ManagerError, ManagerService, advance, day_row, history, opening
from website_deployment.simulation_rules import SimulationRules
from website_deployment.store import ScheduleStore

from .scenario_generator import (
    CONTRACT,
    FREQUENCY_BANDS,
    MONTH_FACTORS,
    parse_ts,
    verify_bundle,
    verify_world,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
PUBLIC_TABLES = (
    "customers",
    "customer_preferences",
    "calendar_events",
    "requests",
    "request_details",
    "request_events",
    "arrivals",
    "workforce",
)


def validate_bundle(root: Path) -> dict[str, Any]:
    """Validate a `pridelogix.scenarios.1` bundle on disk."""
    return verify_bundle(root)


def _assert_safe_target_db(bundle_root: Path, target_db: Path) -> Path:
    resolved = target_db.resolve()
    bundle = bundle_root.resolve()
    if resolved.is_relative_to(bundle):
        raise ValueError("Refusing to write inside the read-only scenario bundle")
    operational_dir = (REPO_ROOT / "data" / "operational").resolve()
    legacy_db = (REPO_ROOT / "data" / "schedule.db").resolve()
    if resolved.is_relative_to(operational_dir) or resolved == legacy_db:
        raise ValueError(f"Refusing to import synthetic scenarios into operational path: {resolved}")
    if resolved.name == "warehouse.db":
        raise ValueError("Refusing to write to a source warehouse.db file; use a pilot schedule.db path")
    return resolved


def _is_db_empty(path: Path) -> bool:
    if not path.exists():
        return True
    conn = connect(path, readonly=True)
    try:
        for table in ("customers", "manager_days", "manager_requests", "bookings", "shift_workforce"):
            exists = conn.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if exists and conn.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone():
                return False
        return True
    finally:
        conn.close()


def _minute_to_clock(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    return f"{h:02d}:{m:02d}"


def _size_bucket(vehicle: str, size: str) -> str:
    if vehicle == "lorry":
        return "medium"
    return {"20ft": "small", "40ft": "medium", "40ft_high_cube": "large"}.get(size, "medium")


def _confirm_overflow_inbound(
    service: ManagerService,
    req_id: str,
    target_day: str,
    reason: str,
    reason_code: str,
    key: str,
) -> dict[str, Any]:
    """Confirm an inbound booking in v6 when single-shift appointment fit overflows shift close or 2-worker day.

    Under V4.1 rules containers carry across shifts (2 open days deadline) and a 2-worker day
    still admits inbound bookings. This uses the exact same idempotent transaction, revision,
    audit, outcome, and schedule rebuild pipeline as `ManagerService.decide`.
    """
    from website_deployment.manager_service import request_row

    def resolve(connection):
        req = request_row(connection, req_id)
        return req["requested_day"], req

    def apply(connection, day, request, now):
        service.require_open_request(request)
        if target_day != day:
            opening(connection, target_day, now)
        _, roster = day_row(connection, target_day)
        if not roster:
            raise ManagerError("hold_required", "Configure roster before confirming")
        load = request["load"]
        eta = request.get("eta") or roster["shift"]["start"]
        end = request.get("arrival_until") or roster["shift"]["end"]
        if end < eta:
            end = roster["shift"]["end"]
        booking = Booking(
            id=req_id,
            day=target_day,
            direction=request["direction"],
            vehicle=legacy_vehicle(request["vehicle_type"]),
            eta=eta,
            arrival_until=end if end >= eta else None,
            urgent=request["urgent"],
            customer=request["reference"],
            workload={field: load[field] for field in ("pallets", "cartons", "notes")},
        )
        connection.execute(
            "INSERT INTO bookings VALUES (?,?,?,?)",
            (booking.id, target_day, booking.vehicle, booking.model_dump_json()),
        )
        connection.execute(
            "UPDATE manager_requests SET status='confirmed', booking_id=?, revision=revision+1 WHERE id=?",
            (booking.id, req_id),
        )
        connection.execute(
            "INSERT INTO manager_decisions(request_id,action,reason_code,reason,decided_at) VALUES (?,?,?,?,?)",
            (req_id, "confirm", reason_code, reason, now.isoformat()),
        )
        outcome = "postponed" if target_day != day else "confirmed"
        connection.execute(
            """INSERT INTO manager_request_outcomes(
                   request_id, outcome, target_day, reason_code, reason, recorded_at
               ) VALUES (?, ?, ?, ?, ?, ?)""",
            (req_id, outcome, target_day, reason_code, reason, now.isoformat()),
        )
        return {**request_row(connection, req_id), "service_day": target_day, "appointment": None}, (target_day,)

    with service.store.connection() as conn:
        req = request_row(conn, req_id)
        rev, _ = day_row(conn, req["requested_day"])
        target_rev, _ = day_row(conn, target_day)
    body = Decision(
        action="confirm",
        reason=reason,
        reason_code=reason_code,
        target_day=date.fromisoformat(target_day) if target_day != req["requested_day"] else None,
        expected_target_revision=target_rev if target_day != req["requested_day"] else None,
        expected_revision=rev,
    )
    return service.command("decision", req_id, body, key, resolve, apply)


def _publish_prior_monthly_forecast(
    service: ManagerService,
    advice_dir: Path,
    month_str: str,
    customer_count: int,
    *,
    service_day: str,
) -> dict[str, Any] | None:
    """Create and import a strictly pre-month public-prior `v4.monthly.1` forecast artifact.

    Uses only published seasonal/frequency priors known before `month_str` cutoff — never
    reads future arrivals or private `simulator_truth`.
    """
    month_num = int(month_str.split("-")[1])
    seasonal = MONTH_FACTORS[month_num - 1]
    mean_band = sum(FREQUENCY_BANDS) / len(FREQUENCY_BANDS)
    expected_reqs = max(1.0, customer_count * mean_band * seasonal * 1.18)
    expected_containers = round(expected_reqs * 0.48, 2)
    expected_lorries = round(expected_reqs * 0.52, 2)
    expected_arr_containers = round(expected_containers * 0.90, 2)
    expected_arr_lorries = round(expected_lorries * 0.90, 2)

    # Public reference duration averages (from pridelogix.inbound public estimates only)
    avg_c_min = 0.83 * sum(inbound_estimate(s, "loose")[0] + inbound_estimate(s, "loose")[1] for s in ("20ft", "40ft")) / 2 + 0.17 * (
        inbound_estimate("40ft", "palletised")[0] + inbound_estimate("40ft", "palletised")[1]
    )
    avg_l_min = 0.91 * sum(inbound_estimate("truck_lorry", "palletised")) + 0.09 * sum(inbound_estimate("truck_lorry", "loose"))
    req_hours = round((expected_containers * avg_c_min + expected_lorries * avg_l_min) / 60.0, 2)
    arr_hours = round((expected_arr_containers * avg_c_min + expected_arr_lorries * avg_l_min) / 60.0, 2)
    regime = "busy" if seasonal >= 1.2 else "quiet" if seasonal <= 0.85 else "normal"

    with service.store.engine.connect() as sql:
        source = staffing.issue_inputs(sql, month_str, service.now(), service.rules)

    if source["cutoff"] > staffing.utc(service.now()):
        return None

    artifact = {
        **source,
        "contract": "v4.monthly.1",
        "model": "seasonal-prior-v41-dev",
        "values": [
            {
                "scope": "warehouse",
                "target": "request",
                "entity_key": "ALL",
                "probability": 1.0,
                "containers": expected_containers,
                "lorries": expected_lorries,
                "cartons": round((expected_containers * 0.83 + expected_lorries * 0.09) * 875.0, 1),
                "pallets": round((expected_containers * 0.17 + expected_lorries * 0.91) * 14.5, 1),
                "hours": req_hours,
                "p10": round(req_hours * 0.72, 2),
                "p50": req_hours,
                "p90": round(req_hours * 1.35, 2),
                "regime": regime,
            },
            {
                "scope": "warehouse",
                "target": "arrival",
                "entity_key": "ALL",
                "probability": 1.0,
                "containers": expected_arr_containers,
                "lorries": expected_arr_lorries,
                "cartons": round((expected_arr_containers * 0.83 + expected_arr_lorries * 0.09) * 875.0, 1),
                "pallets": round((expected_arr_containers * 0.17 + expected_arr_lorries * 0.91) * 14.5, 1),
                "hours": arr_hours,
                "p10": round(arr_hours * 0.72, 2),
                "p50": arr_hours,
                "p90": round(arr_hours * 1.35, 2),
                "regime": regime,
            },
        ],
    }
    advice_dir.mkdir(parents=True, exist_ok=True)
    forecast_file = advice_dir / f"{month_str}.forecast.json"
    forecast_file.write_text(json.dumps(artifact, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    with service.store.connection() as conn:
        rev, _ = day_row(conn, service_day)

    old_env = os.environ.get("PRIDELOGIX_ADVICE")
    os.environ["PRIDELOGIX_ADVICE"] = str(advice_dir.resolve())
    try:
        published = staffing.publish(
            service,
            month_str,
            staffing.Publish(
                service_day=date.fromisoformat(service_day),
                source_digest=source["source_digest"],
                expected_revision=rev,
            ),
            f"scenario-forecast-{month_str}",
        )
    finally:
        if old_env is None:
            os.environ.pop("PRIDELOGIX_ADVICE", None)
        else:
            os.environ["PRIDELOGIX_ADVICE"] = old_env
    return {"month": month_str, "issue_id": published["issue_id"], "file": str(forecast_file)}


def import_scenario(
    bundle_root: Path,
    scenario_id: str,
    target_db: Path,
    *,
    advice_dir: Path | None = None,
    as_of: datetime | None = None,
    allow_existing_empty: bool = False,
    publish_monthly_forecast: bool = True,
) -> dict[str, Any]:
    """Validate a bundle and import one public scenario into an isolated sandbox pilot DB."""
    bundle_root = bundle_root.resolve(strict=True)
    target = _assert_safe_target_db(bundle_root, target_db)
    if target.exists():
        if not allow_existing_empty:
            raise FileExistsError(f"Target pilot database already exists: {target}")
        if not _is_db_empty(target):
            raise ValueError(f"Refusing to import into non-empty database: {target}")

    validate_bundle(bundle_root)
    manifest = json.loads((bundle_root / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("contract") != CONTRACT:
        raise ValueError(f"Unsupported bundle contract: {manifest.get('contract')}")

    world_meta = next((w for w in manifest["worlds"] if w["scenario_id"] == scenario_id), None)
    if world_meta is None:
        available = [w["scenario_id"] for w in manifest["worlds"]]
        raise ValueError(f"Scenario {scenario_id!r} not found in bundle; available: {available}")

    world_dir = bundle_root / world_meta["path"]
    all_tables, _ = verify_world(world_dir, {**world_meta, "is_worked_example": world_meta["split"] == "worked_example"})
    # Strictly drop simulator_truth — never enters the manager database.
    public = {name: all_tables[name] for name in PUBLIC_TABLES}

    closed_dates = {
        date.fromisoformat(ev["day"])
        for ev in public["calendar_events"]
        if ev["scope"] == "warehouse" and ev["closed"] == 1
    }
    scenario_rules = SimulationRules(closed_dates=closed_dates)
    cutoff = (as_of or datetime.now(LOCAL_TZ)).astimezone(LOCAL_TZ)

    # Historical replay clock advances strictly through each event timestamp
    clock_state = {"now": cutoff}
    store = ScheduleStore(target, clock=lambda: clock_state["now"])
    service = ManagerService(store, store.clock)
    service.rules = scenario_rules

    # 1. Insert fictional customers + stated preference metadata
    prefs_by_cust: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pref in public["customer_preferences"]:
        prefs_by_cust[pref["customer_id"]].append(pref)

    with store.connection(write=True) as conn:
        for cust in public["customers"]:
            meta_payload = {
                "scenario_id": scenario_id,
                "dataset_id": manifest["dataset_id"],
                "preferences": prefs_by_cust.get(cust["id"], []),
            }
            conn.execute(
                "INSERT INTO customers(id, created_at, segment, metadata) VALUES (?, ?, ?, ?)",
                (cust["id"], cust["created_at"], cust["segment"], encode(meta_payload)),
            )

    # 2. Configure open-shift rosters from `workforce`
    rosters_created = 0
    for wf in public["workforce"]:
        day_s = wf["day"]
        day_d = date.fromisoformat(day_s)
        clock_state["now"] = parse_ts(wf["published_at"])
        with store.connection() as conn:
            rev, _ = day_row(conn, day_s)
        shift_end = "16:00" if day_d.weekday() == 5 else "18:00"
        service.put_roster(
            day_s,
            Roster(
                headcount=wf["cap"],
                generate_worker_ids=True,
                shift=Window(start="08:00", end=shift_end),
                docks=[Position(id="D1", vehicle_types=["container", "lorry"])],
                expected_revision=rev,
            ),
            f"scenario-{scenario_id}-roster-{day_s}",
        )
        rosters_created += 1

    # 3. Replay requests, decisions, cancellations, same-day ETAs, and arrivals up to `cutoff`
    details_by_req = {d["request_id"]: d for d in public["request_details"]}
    events_by_req: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ev in public["request_events"]:
        events_by_req[ev["request_id"]].append(ev)
    arrivals_by_req = {a["request_id"]: a for a in public["arrivals"]}

    # Build a single global chronological stream of request lifecycle operations
    req_by_id = {r["id"]: r for r in public["requests"]}
    req_id_map: dict[str, str] = {}  # scenario request id -> manager request_id/booking_id
    committed_day_map: dict[str, str] = {}
    stats = {
        "customers_imported": len(public["customers"]),
        "rosters_configured": rosters_created,
        "requests_imported": 0,
        "confirmed": 0,
        "confirmed_overflow_multishift": 0,
        "postponed": 0,
        "waitlisted": 0,
        "declined": 0,
        "cancelled": 0,
        "eta_updates": 0,
        "arrivals_recorded": 0,
        "arrivals_future_after_cutoff": 0,
        "arrivals_cross_day_deferred": [],
        "no_show_requests": [],
    }

    timeline: list[tuple[datetime, int, str, dict[str, Any]]] = []
    for ev in public["request_events"]:
        timeline.append((parse_ts(ev["recorded_at"]), 0, ev["id"], ev))
    for arr in public["arrivals"]:
        timeline.append((parse_ts(arr["recorded_at"]), 1, arr["request_id"], arr))
    timeline.sort(key=lambda item: (item[0], item[1], item[2]))

    for ts, kind_rank, item_id, row in timeline:
        clock_state["now"] = ts
        if kind_rank == 0:
            rid = row["request_id"]
            kind = row["kind"]
            req = req_by_id[rid]
            det = details_by_req[rid]

            if kind == "submitted":
                rday = req["requested_day"]
                with store.connection() as conn:
                    rev, _ = day_row(conn, rday)
                eta_str = _minute_to_clock(req["eta"])
                shift_end_str = "16:00" if date.fromisoformat(rday).weekday() == 5 else "18:00"
                # Ensure declared preference doesn't conflict with exact ETA in v6's window check
                arr_pref = det["arrival_preference"]
                if arr_pref == "morning" and req["eta"] >= 720:
                    arr_pref = "not_sure"
                elif arr_pref == "afternoon" and req["eta"] < 720:
                    arr_pref = "not_sure"
                arrival_until = shift_end_str if eta_str < shift_end_str else None
                cust_label = req["customer_id"] or "Walk-in"
                ref = f"{rid} · {cust_label}"
                notes = f"Scenario {scenario_id} ({req['size']} {req['cargo']}, declared={det['arrival_preference']})"
                load_kwargs: dict[str, Any] = {
                    "size": _size_bucket(req["vehicle"], req["size"]),
                    "cargo": req["cargo"],
                    "sku_count": det["sku_count"] or 1,
                    "special_handling": bool(det["special_handling"]),
                    "notes": notes,
                }
                if req["unit"] == "cartons":
                    load_kwargs["cartons"] = req["quantity"]
                else:
                    load_kwargs["pallets"] = req["quantity"]
                created = service.intake(
                    Intake(
                        requested_day=date.fromisoformat(rday),
                        direction="inbound",
                        vehicle_type=req["vehicle"],
                        eta=eta_str,
                        arrival_until=arrival_until,
                        arrival_preference=arr_pref,
                        vehicle_format=req["size"],
                        urgent=bool(req["urgent"]),
                        customer_id=req["customer_id"],
                        reference=ref,
                        load=Load(**load_kwargs),
                        expected_revision=rev,
                    ),
                    f"scenario-{scenario_id}-intake-{rid}",
                )
                req_id_map[rid] = created["request_id"]
                stats["requests_imported"] += 1

            elif kind in ("confirmed", "postponed"):
                mgr_id = req_id_map[rid]
                target_day = row["service_day"]
                rday = req["requested_day"]
                with store.connection() as conn:
                    rev, _ = day_row(conn, rday)
                    target_rev, _ = day_row(conn, target_day)
                reason = (
                    f"Scenario {scenario_id}: postponed from {rday} to {target_day}"
                    if kind == "postponed"
                    else f"Scenario {scenario_id}: confirmed"
                )
                try:
                    service.decide(
                        mgr_id,
                        Decision(
                            action="confirm",
                            reason=reason,
                            reason_code=kind,
                            target_day=date.fromisoformat(target_day) if target_day != rday else None,
                            expected_target_revision=target_rev if target_day != rday else None,
                            expected_revision=rev,
                        ),
                        f"scenario-{scenario_id}-ev-{row['id']}",
                    )
                except ManagerError as exc:
                    if exc.detail.get("reason_code") != "capacity_unavailable":
                        raise
                    _confirm_overflow_inbound(
                        service,
                        mgr_id,
                        target_day,
                        reason,
                        kind,
                        f"scenario-{scenario_id}-ev-{row['id']}-ovf",
                    )
                    stats["confirmed_overflow_multishift"] += 1
                committed_day_map[rid] = target_day
                if kind == "postponed":
                    stats["postponed"] += 1
                else:
                    stats["confirmed"] += 1

            elif kind == "waitlisted":
                mgr_id = req_id_map[rid]
                rday = req["requested_day"]
                with store.connection() as conn:
                    rev, _ = day_row(conn, rday)
                service.decide(
                    mgr_id,
                    Decision(
                        action="waitlist",
                        reason=f"Scenario {scenario_id}: daily capacity full",
                        reason_code="capacity_waitlist",
                        expected_revision=rev,
                    ),
                    f"scenario-{scenario_id}-ev-{row['id']}",
                )
                stats["waitlisted"] += 1

            elif kind == "rejected":
                mgr_id = req_id_map[rid]
                rday = req["requested_day"]
                with store.connection() as conn:
                    rev, _ = day_row(conn, rday)
                service.decide(
                    mgr_id,
                    Decision(
                        action="decline",
                        reason=f"Scenario {scenario_id}: daily reservation limit reached",
                        reason_code="capacity_declined",
                        expected_revision=rev,
                    ),
                    f"scenario-{scenario_id}-ev-{row['id']}",
                )
                stats["declined"] += 1

            elif kind == "cancelled":
                mgr_id = req_id_map[rid]
                scope_day = committed_day_map.get(rid, req["requested_day"])
                with store.connection() as conn:
                    rev, _ = day_row(conn, scope_day)
                staffing.cancel(
                    service,
                    mgr_id,
                    staffing.Cancel(reason=f"Scenario {scenario_id}: customer cancelled", expected_revision=rev),
                    f"scenario-{scenario_id}-ev-{row['id']}",
                )
                stats["cancelled"] += 1

            elif kind == "eta":
                mgr_id = req_id_map[rid]
                booked_day = committed_day_map.get(rid)
                if booked_day and row["service_day"] == booked_day and ts.date().isoformat() <= booked_day:
                    with store.connection() as conn:
                        rev, _ = day_row(conn, booked_day)
                    try:
                        service.report_eta(
                            mgr_id,
                            ReportedEta(
                                eta=_minute_to_clock(row["eta"]),
                                reason=f"Scenario {scenario_id}: disclosed ETA revision",
                                expected_revision=rev,
                            ),
                            f"scenario-{scenario_id}-ev-{row['id']}",
                        )
                        stats["eta_updates"] += 1
                    except ManagerError:
                        pass

            elif kind == "no_show":
                stats["no_show_requests"].append(rid)

        else:
            # Physical gate arrival (only up to `cutoff`, never leaking future gates!)
            rid = row["request_id"]
            occ = parse_ts(row["occurred_at"])
            if occ > cutoff or ts > cutoff:
                stats["arrivals_future_after_cutoff"] += 1
                continue
            booked_day = committed_day_map.get(rid)
            if not booked_day:
                continue
            if occ.date().isoformat() != booked_day:
                stats["arrivals_cross_day_deferred"].append(
                    {"request_id": rid, "booked_day": booked_day, "occurred_at": row["occurred_at"]}
                )
                continue
            mgr_id = req_id_map[rid]
            with store.connection() as conn:
                rev, _ = day_row(conn, booked_day)
            service.event(
                mgr_id,
                ServiceEvent(event="arrival", occurred_at=occ, expected_revision=rev),
                f"scenario-{scenario_id}-arr-{rid}",
            )
            stats["arrivals_recorded"] += 1

    # 4. Publish pre-month `v4.monthly.1` forecast artifact(s) for active horizon months <= cutoff
    clock_state["now"] = cutoff
    published_forecasts: list[dict[str, Any]] = []
    if publish_monthly_forecast:
        adv_dir = advice_dir or (target.parent / "advice")
        open_days_by_month: dict[str, str] = {}
        for wf in public["workforce"]:
            m = wf["day"][:7]
            if m not in open_days_by_month and wf["day"] <= world_meta["end"]:
                open_days_by_month[m] = wf["day"]
        for m, first_open in sorted(open_days_by_month.items()):
            pub = _publish_prior_monthly_forecast(
                service,
                adv_dir,
                m,
                len(public["customers"]),
                service_day=first_open,
            )
            if pub is not None:
                published_forecasts.append(pub)

    # Save matching simulation_rules.json alongside pilot DB for reference
    rules_path = target.parent / "simulation_rules.json"
    rules_path.write_text(
        json.dumps({"closed_dates": sorted(d.isoformat() for d in closed_dates)}, indent=2) + "\n",
        encoding="utf-8",
    )

    # Final SQLite integrity & FK verification
    with store.connection() as conn:
        if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Imported pilot database failed PRAGMA integrity_check")
        foreign_keys(conn)

    return {
        "contract": CONTRACT,
        "dataset_id": manifest["dataset_id"],
        "scenario_id": scenario_id,
        "target_db": str(target),
        "as_of": cutoff.isoformat(),
        "closed_dates": sorted(d.isoformat() for d in closed_dates),
        "simulation_rules_file": str(rules_path),
        "published_forecasts": published_forecasts,
        "stats": stats,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate and import V4.1 synthetic scenario bundles")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_verify = sub.add_parser("verify", help="Verify a scenario bundle")
    p_verify.add_argument("--root", type=Path, required=True)

    p_import = sub.add_parser("import", help="Import one scenario into an isolated pilot DB")
    p_import.add_argument("--root", type=Path, required=True, help="Scenario bundle directory")
    p_import.add_argument("--scenario", type=str, required=True, help="Scenario ID (e.g. dev_40001)")
    p_import.add_argument("--target-db", type=Path, required=True, help="Target pilot schedule.db")
    p_import.add_argument("--advice-dir", type=Path, help="Optional advice directory for monthly forecast JSON")
    p_import.add_argument("--as-of", type=str, help="ISO cutoff timestamp with offset (defaults to now MYT)")
    p_import.add_argument("--allow-existing-empty", action="store_true", help="Allow importing into an existing empty pilot DB")
    p_import.add_argument("--no-forecast", action="store_true", help="Skip publishing pre-month seasonal-prior forecast")

    args = parser.parse_args(argv)
    if args.cmd == "verify":
        print(json.dumps(validate_bundle(args.root), indent=2))
        return 0

    as_of = datetime.fromisoformat(args.as_of) if args.as_of else None
    result = import_scenario(
        args.root,
        args.scenario,
        args.target_db,
        advice_dir=args.advice_dir,
        as_of=as_of,
        allow_existing_empty=args.allow_existing_empty,
        publish_monthly_forecast=not args.no_forecast,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
