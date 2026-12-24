"""Customer identity resolution, grouped match review, direct Client CRUD, alias management, and safe merging."""
from __future__ import annotations

import json
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from model.forecasting.outlook import build_next_month_outlook, shift_month
from pridelogix.inbound import estimate as ref_estimate
from website_deployment.manager_service import ManagerError

from .contracts import (
    ClientAliasCreate,
    ClientMergeCommand,
    ClientProfileUpdate,
    CustomerMatchDecision,
    CustomerMatchGroupDecision,
)
from .database import connect, encode, foreign_keys
from .history import normalize_company_name, snapshot_as_of
from .history.runtime import bump_change_version
from .history.schema import LOCAL_TZ, to_utc_iso
from .transactions import write_transaction


def _parse_meta(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _display_name(cid: str, meta: dict[str, Any]) -> str:
    name = str(meta.get("display_name") or "").strip()
    return name or cid


def _find_existing_customer_by_norm_name(conn, norm_name: str) -> str | None:
    """Locate an existing customer by approved normalized alias or normalized display_name."""
    if not norm_name:
        return None
    alias_row = conn.execute(
        """SELECT customer_id FROM customer_aliases
           WHERE normalized_name=? AND approved=1
           ORDER BY decided_at ASC, id ASC LIMIT 1""",
        (norm_name,),
    ).fetchone()
    if alias_row:
        return str(alias_row[0])
    for cid, raw_meta in conn.execute("SELECT id, metadata FROM customers ORDER BY created_at ASC, id ASC"):
        meta = _parse_meta(raw_meta)
        if normalize_company_name(_display_name(cid, meta)) == norm_name:
            return str(cid)
    return None


def _upsert_approved_alias(conn, customer_id: str, raw_name: str, now_utc: str) -> None:
    clean_raw = raw_name.strip()
    norm = normalize_company_name(clean_raw)
    if not norm:
        return
    conn.execute(
        """INSERT INTO customer_aliases
           (customer_id, raw_name, normalized_name, approved, decided_at, actor)
           VALUES (?, ?, ?, 1, ?, 'local-manager')
           ON CONFLICT(normalized_name, customer_id) DO UPDATE SET
             raw_name=excluded.raw_name,
             approved=1,
             decided_at=excluded.decided_at,
             actor='local-manager'""",
        (customer_id, clean_raw, norm, now_utc),
    )


def resolve_customer_by_name(conn, raw_name: str, cutoff: str) -> tuple[str | None, bool]:
    """Return `(customer_id, needs_review)`. Only links on a UNIQUE approved normalized alias match."""
    norm = normalize_company_name(raw_name)
    if not norm:
        return None, True
    matches = conn.execute(
        "SELECT DISTINCT customer_id FROM customer_aliases WHERE normalized_name=? AND approved=1 AND julianday(decided_at)<=julianday(?)",
        (norm, cutoff),
    ).fetchall()
    if len(matches) == 1:
        return matches[0][0], False
    return None, True


def list_customer_matches(db_path: Path) -> dict[str, Any]:
    with closing(connect(db_path, readonly=True)) as conn:
        reviews = [
            {
                "id": r[0],
                "request_id": r[1],
                "entered_name": r[2],
                "normalized_name": r[3],
                "status": r[4],
                "previous_customer_id": r[5],
                "resolved_customer_id": r[6],
                "approved_alias": bool(r[7]),
                "reason": r[8],
                "reviewed_at": r[9],
                "recorded_at": r[10],
                "service_day": r[11] or "",
            }
            for r in conn.execute(
                """SELECT cmr.id, cmr.request_id, cmr.entered_name, cmr.normalized_name, cmr.status,
                          cmr.previous_customer_id, cmr.resolved_customer_id, cmr.approved_alias,
                          cmr.reason, cmr.reviewed_at, cmr.recorded_at,
                          COALESCE(b.day, mr.requested_day, '')
                   FROM customer_match_reviews cmr
                   LEFT JOIN manager_requests mr ON mr.id = cmr.request_id
                   LEFT JOIN bookings b ON b.id = mr.booking_id
                   ORDER BY CASE cmr.status WHEN 'pending' THEN 0 WHEN 'unresolved' THEN 1 ELSE 2 END,
                            cmr.recorded_at DESC, cmr.id ASC"""
            )
        ]

        grouped_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for item in reviews:
            if item["status"] in ("pending", "unresolved"):
                grouped_map[item["normalized_name"]].append(item)

        grouped_pending = []
        for norm_name, items in grouped_map.items():
            pending_cnt = sum(1 for x in items if x["status"] == "pending")
            unresolved_cnt = sum(1 for x in items if x["status"] == "unresolved")
            grouped_pending.append({
                "normalized_name": norm_name,
                "entered_name": items[0]["entered_name"],
                "request_count": len(items),
                "pending_count": pending_cnt,
                "unresolved_count": unresolved_cnt,
                "status": "pending" if pending_cnt > 0 else "unresolved",
                "review_ids": [x["id"] for x in items],
                "sample_requests": [
                    {"request_id": x["request_id"], "service_day": x["service_day"]}
                    for x in items[:15]
                ],
            })
        grouped_pending.sort(key=lambda g: (-g["request_count"], g["entered_name"].lower(), g["normalized_name"]))

        customers = [
            {
                "customer_id": r[0],
                "segment": r[1],
                "display_name": _display_name(r[0], _parse_meta(r[2])),
            }
            for r in conn.execute("SELECT id, segment, metadata FROM customers")
        ]
        customers.sort(key=lambda c: (c["display_name"].lower(), c["customer_id"]))

    return {
        "reviews": reviews,
        "grouped_pending": grouped_pending,
        "customers": customers,
    }


def resolve_customer_match(
    db_path: Path,
    review_id: str,
    body: CustomerMatchDecision,
    now_myt: datetime,
) -> dict[str, Any]:
    now_utc = to_utc_iso(now_myt)
    with write_transaction(db_path) as conn:
        row = conn.execute(
            """SELECT request_id, entered_name, normalized_name, status, resolved_customer_id
               FROM customer_match_reviews WHERE id=?""",
            (review_id,),
        ).fetchone()
        if not row:
            raise ManagerError("not_found", f"Customer match review {review_id!r} not found", 404)
        req_id, entered_name, norm_name, cur_status, prev_resolved = row
        req_row = conn.execute("SELECT customer_id FROM manager_requests WHERE id=?", (req_id,)).fetchone()
        cur_cid = req_row[0] if req_row else None
        prev_cid = prev_resolved or cur_cid

        new_cid: str | None = None
        new_status = "unresolved"
        reused_existing = False

        if body.action in ("link_existing", "correct_link"):
            if not body.customer_id or not conn.execute("SELECT 1 FROM customers WHERE id=?", (body.customer_id,)).fetchone():
                raise ManagerError("not_found", f"Customer {body.customer_id!r} not found", 404)
            new_cid = body.customer_id
            new_status = "linked"
        elif body.action == "create_new":
            display = (body.new_display_name or entered_name).strip()
            disp_norm = normalize_company_name(display) or norm_name

            # Guard 1: Idempotent re-click on a review that already created a customer ID
            if (
                cur_status == "new_customer"
                and prev_resolved
                and not body.customer_id
                and conn.execute("SELECT 1 FROM customers WHERE id=?", (prev_resolved,)).fetchone()
            ):
                new_cid = prev_resolved
                new_status = "new_customer"
                reused_existing = True
            else:
                # Guard 2: Reuse existing customer if identical normalized name already exists
                existing = None if body.customer_id else (
                    _find_existing_customer_by_norm_name(conn, disp_norm)
                    or (_find_existing_customer_by_norm_name(conn, norm_name) if disp_norm != norm_name else None)
                )
                if existing:
                    new_cid = existing
                    new_status = "linked"
                    reused_existing = True
                else:
                    if body.customer_id and conn.execute("SELECT 1 FROM customers WHERE id=?", (body.customer_id,)).fetchone():
                        raise ManagerError("conflict", f"Customer {body.customer_id!r} already exists", 409)
                    new_cid = body.customer_id or f"C-{uuid4().hex[:6].upper()}"
                    conn.execute(
                        "INSERT INTO customers(id, created_at, segment, metadata) VALUES (?, ?, ?, ?)",
                        (new_cid, now_utc, body.segment, encode({"display_name": display})),
                    )
                    new_status = "new_customer"

            if new_cid is not None and body.approve_alias:
                _upsert_approved_alias(conn, new_cid, display, now_utc)

        if new_cid is not None and body.approve_alias:
            _upsert_approved_alias(conn, new_cid, entered_name, now_utc)

        conn.execute(
            """UPDATE customer_match_reviews
               SET status=?, previous_customer_id=?, resolved_customer_id=?, approved_alias=?,
                   reason=?, reviewed_at=?, actor='local-manager'
               WHERE id=?""",
            (new_status, prev_cid, new_cid, int(body.approve_alias and new_cid is not None), body.reason, now_utc, review_id),
        )
        conn.execute("UPDATE manager_requests SET customer_id=? WHERE id=?", (new_cid, req_id))
        cv = bump_change_version(conn, now_myt, f"customer_match:{review_id}")
        return {
            "review_id": review_id,
            "request_id": req_id,
            "entered_name": entered_name,
            "status": new_status,
            "previous_customer_id": prev_cid,
            "resolved_customer_id": new_cid,
            "reused_existing": reused_existing,
            "approved_alias": bool(body.approve_alias and new_cid is not None),
            "reviewed_at": now_utc,
            "change_version": cv,
        }


def resolve_customer_match_group(
    db_path: Path,
    body: CustomerMatchGroupDecision,
    now_myt: datetime,
) -> dict[str, Any]:
    """Atomically resolve all pending/unresolved reviews sharing a normalized company name."""
    now_utc = to_utc_iso(now_myt)
    target_norm = normalize_company_name(body.normalized_name) or body.normalized_name.strip().lower()

    with write_transaction(db_path) as conn:
        rows = conn.execute(
            """SELECT id, request_id, entered_name, resolved_customer_id
               FROM customer_match_reviews
               WHERE normalized_name=? AND status IN ('pending', 'unresolved')
               ORDER BY recorded_at DESC, id ASC""",
            (target_norm,),
        ).fetchall()
        if not rows:
            raise ManagerError(
                "not_found",
                f"No pending or unresolved reviews found for {body.normalized_name!r}",
                404,
            )

        entered_sample = str(rows[0][2])
        new_cid: str | None = None
        new_status = "unresolved"
        reused_existing = False

        if body.action == "link_existing":
            if not body.customer_id or not conn.execute("SELECT 1 FROM customers WHERE id=?", (body.customer_id,)).fetchone():
                raise ManagerError("not_found", f"Customer {body.customer_id!r} not found", 404)
            new_cid = body.customer_id
            new_status = "linked"
        elif body.action == "create_new":
            display = (body.new_display_name or entered_sample).strip()
            disp_norm = normalize_company_name(display) or target_norm
            existing = None if body.customer_id else (
                _find_existing_customer_by_norm_name(conn, disp_norm)
                or (_find_existing_customer_by_norm_name(conn, target_norm) if disp_norm != target_norm else None)
            )
            if existing:
                new_cid = existing
                new_status = "linked"
                reused_existing = True
            else:
                if body.customer_id and conn.execute("SELECT 1 FROM customers WHERE id=?", (body.customer_id,)).fetchone():
                    raise ManagerError("conflict", f"Customer {body.customer_id!r} already exists", 409)
                new_cid = body.customer_id or f"C-{uuid4().hex[:6].upper()}"
                conn.execute(
                    "INSERT INTO customers(id, created_at, segment, metadata) VALUES (?, ?, ?, ?)",
                    (new_cid, now_utc, body.segment, encode({"display_name": display})),
                )
                new_status = "new_customer"
            if new_cid is not None and body.approve_alias:
                _upsert_approved_alias(conn, new_cid, display, now_utc)

        if new_cid is not None and body.approve_alias:
            _upsert_approved_alias(conn, new_cid, entered_sample, now_utc)

        review_ids: list[str] = []
        request_ids: list[str] = []
        for rev_id, req_id, _, prev_resolved in rows:
            req_row = conn.execute("SELECT customer_id FROM manager_requests WHERE id=?", (req_id,)).fetchone()
            cur_cid = req_row[0] if req_row else None
            prev_cid = prev_resolved or cur_cid
            conn.execute(
                """UPDATE customer_match_reviews
                   SET status=?, previous_customer_id=?, resolved_customer_id=?, approved_alias=?,
                       reason=?, reviewed_at=?, actor='local-manager'
                   WHERE id=?""",
                (new_status, prev_cid, new_cid, int(body.approve_alias and new_cid is not None), body.reason, now_utc, rev_id),
            )
            conn.execute("UPDATE manager_requests SET customer_id=? WHERE id=?", (new_cid, req_id))
            review_ids.append(str(rev_id))
            request_ids.append(str(req_id))

        cv = bump_change_version(conn, now_myt, f"customer_match_group:{target_norm}")
        return {
            "normalized_name": target_norm,
            "action": body.action,
            "status": new_status,
            "resolved_customer_id": new_cid,
            "reused_existing": reused_existing,
            "approved_alias": bool(body.approve_alias and new_cid is not None),
            "resolved_count": len(review_ids),
            "review_ids": review_ids,
            "request_ids": request_ids,
            "reviewed_at": now_utc,
            "change_version": cv,
        }


def _client_portfolio_context(conn, now_myt: datetime) -> dict[str, Any]:
    as_of_myt = now_myt.astimezone(LOCAL_TZ)
    snap = snapshot_as_of(conn, as_of_myt)
    next_month = build_next_month_outlook(snap, as_of_myt, is_formal_issue=False)
    nm_by_cid = {row["customer_id"]: row for row in next_month["customers"]}

    sy, sm = shift_month(as_of_myt.year, as_of_myt.month, -24)
    start_24m = f"{sy:04d}-{sm:02d}"

    orders_24m: dict[str, int] = defaultdict(int)
    hours_24m: dict[str, float] = defaultdict(float)
    unidentified_24m = 0

    for req in snap["requests"]:
        if req["status"] in ("declined", "cancelled"):
            continue
        if str(req["service_day"])[:7] < start_24m:
            continue
        vfmt = req["vehicle_format"] or ("truck_lorry" if req["vehicle_type"] == "lorry" else "40ft")
        fixed, work = ref_estimate(vfmt, req["cargo_type"] or "loose")
        ref_h = (fixed + work) / 60.0
        cid = req["customer_id"]
        if cid:
            orders_24m[cid] += 1
            hours_24m[cid] += ref_h
        else:
            unidentified_24m += 1

    alias_counts = {
        str(r[0]): int(r[1])
        for r in conn.execute(
            "SELECT customer_id, COUNT(*) FROM customer_aliases WHERE approved=1 GROUP BY customer_id"
        )
    }

    latest_prefs: dict[str, dict[str, Any]] = {}
    for row in conn.execute(
        """SELECT customer_id, preferred_weekday, arrival_preference, typical_vehicle, typical_cargo, lead_days
           FROM customer_preferences ORDER BY customer_id, revision"""
    ):
        latest_prefs[str(row[0])] = {
            "preferred_weekday": row[1],
            "arrival_preference": row[2],
            "typical_vehicle": row[3],
            "typical_cargo": row[4],
            "lead_days": row[5],
        }

    pending_groups = int(
        conn.execute(
            "SELECT COUNT(DISTINCT normalized_name) FROM customer_match_reviews WHERE status IN ('pending', 'unresolved')"
        ).fetchone()[0]
    )

    clients: list[dict[str, Any]] = []
    for cid, _, segment, raw_meta in conn.execute("SELECT id, created_at, segment, metadata FROM customers"):
        meta = _parse_meta(raw_meta)
        display_name = _display_name(cid, meta)
        group_name = str(meta.get("group_name") or "").strip() or None
        nm = nm_by_cid.get(cid)
        hist_m = int(nm["history_months"]) if nm else 0
        ord_24 = int(orders_24m.get(cid, 0))
        hrs_24 = float(hours_24m.get(cid, 0.0))
        denom_m = max(1, min(24, hist_m)) if hist_m > 0 else 1
        pref = latest_prefs.get(cid)

        clients.append({
            "customer_id": str(cid),
            "display_name": display_name,
            "segment": str(segment),
            "group_name": group_name,
            "history_months": hist_m,
            "total_orders_24m": ord_24,
            "avg_monthly_hours": round(hrs_24 / denom_m, 2) if ord_24 > 0 else 0.0,
            "expected_containers": float(nm["expected_containers"]) if nm else 0.0,
            "expected_lorries": float(nm["expected_lorries"]) if nm else 0.0,
            "expected_workload_hours": float(nm["expected_workload_hours"]) if nm else 0.0,
            "delivery_likelihood": str(nm["delivery_likelihood"]) if nm else "low",
            "stated_preference": {
                "preferred_weekday": pref["preferred_weekday"] if pref else None,
                "arrival_preference": pref["arrival_preference"] if pref else "not_sure",
                "typical_vehicle": pref["typical_vehicle"] if pref else None,
                "typical_cargo": pref["typical_cargo"] if pref else None,
                "lead_days": pref["lead_days"] if pref else None,
            },
            "observed_pattern": (
                nm["observed_pattern"]
                if nm
                else {"dominant_arrival_window": "insufficient_history", "observed_arrivals": 0}
            ),
            "alias_count": alias_counts.get(str(cid), 0),
        })

    clients.sort(key=lambda c: (c["display_name"].lower(), c["customer_id"]))
    return {
        "snap": snap,
        "target_month": next_month["target_month"],
        "clients": clients,
        "clients_by_id": {c["customer_id"]: c for c in clients},
        "pending_unmatched_groups": pending_groups,
        "unidentified_orders_24m": unidentified_24m,
    }


def list_clients(db_path: Path, now_myt: datetime) -> dict[str, Any]:
    """Return full client directory sorted alphabetically by display_name with 24m & next-month stats."""
    with closing(connect(db_path, readonly=True)) as conn:
        conn.execute("BEGIN")
        ctx = _client_portfolio_context(conn, now_myt)
    return {
        "target_month": ctx["target_month"],
        "clients": ctx["clients"],
        "pending_unmatched_groups": ctx["pending_unmatched_groups"],
        "unidentified_orders_24m": ctx["unidentified_orders_24m"],
    }


def get_client_detail(db_path: Path, customer_id: str, now_myt: datetime) -> dict[str, Any]:
    """Return detailed client profile, aliases, preferences, and chronological inbound order history."""
    with closing(connect(db_path, readonly=True)) as conn:
        conn.execute("BEGIN")
        ctx = _client_portfolio_context(conn, now_myt)
        summary = ctx["clients_by_id"].get(customer_id)
        if summary is None:
            raise ManagerError("not_found", f"Customer {customer_id!r} not found", 404)

        aliases = [
            {
                "id": int(r[0]),
                "raw_name": str(r[1]),
                "normalized_name": str(r[2]),
                "approved": bool(r[3]),
                "decided_at": str(r[4]),
            }
            for r in conn.execute(
                """SELECT id, raw_name, normalized_name, approved, decided_at
                   FROM customer_aliases WHERE customer_id=?
                   ORDER BY approved DESC, LOWER(raw_name) ASC, id ASC""",
                (customer_id,),
            )
        ]

        orders = []
        for req in ctx["snap"]["requests"]:
            if req["customer_id"] != customer_id:
                continue
            yard = req.get("yard_events") or {}
            orders.append({
                "request_id": req["request_id"],
                "booking_id": req["booking_id"],
                "service_day": req["service_day"],
                "reference": req["reference"] or req["request_id"],
                "vehicle_format": req["vehicle_format"] or ("truck_lorry" if req["vehicle_type"] == "lorry" else "40ft"),
                "cargo_type": req["cargo_type"] or "loose",
                "estimated_quantity": req["estimated_quantity"],
                "estimated_unit": req["estimated_unit"],
                "actual_quantity": req["actual_quantity"],
                "actual_unit": req["actual_unit"],
                "status": req["status"],
                "arrived_at": req["arrival"]["occurred_at"] if req.get("arrival") else None,
                "unloading_finished_at": yard.get("unloading_finish", {}).get("occurred_at"),
                "stock_visible_at": yard.get("stock_visible", {}).get("occurred_at"),
            })
        orders.sort(key=lambda o: (o["service_day"], o["request_id"]), reverse=True)

    return {
        "client": summary,
        "aliases": aliases,
        "orders": orders,
    }


def update_client_profile(
    db_path: Path,
    customer_id: str,
    body: ClientProfileUpdate,
    now_myt: datetime,
) -> dict[str, Any]:
    """Directly update client display name, segment, group, and stated preferences in SQLite."""
    now_utc = to_utc_iso(now_myt)
    fields_set = body.model_fields_set

    with write_transaction(db_path) as conn:
        row = conn.execute(
            "SELECT segment, metadata FROM customers WHERE id=?",
            (customer_id,),
        ).fetchone()
        if not row:
            raise ManagerError("not_found", f"Customer {customer_id!r} not found", 404)
        cur_segment, raw_meta = row
        meta = _parse_meta(raw_meta)

        if "display_name" in fields_set and body.display_name is not None:
            clean_name = body.display_name.strip()
            if not clean_name:
                raise ManagerError("validation_error", "Display name cannot be blank", 422)
            meta["display_name"] = clean_name
            _upsert_approved_alias(conn, customer_id, clean_name, now_utc)

        if "group_name" in fields_set:
            grp = (body.group_name or "").strip()
            if grp:
                meta["group_name"] = grp
            else:
                meta.pop("group_name", None)

        new_segment = body.segment if ("segment" in fields_set and body.segment is not None) else cur_segment
        conn.execute(
            "UPDATE customers SET segment=?, metadata=? WHERE id=?",
            (new_segment, encode(meta), customer_id),
        )

        pref_fields = {"preferred_weekday", "arrival_preference", "typical_vehicle", "typical_cargo", "lead_days"}
        if fields_set & pref_fields:
            prev = conn.execute(
                """SELECT revision, preferred_weekday, arrival_preference, typical_vehicle, typical_cargo, lead_days
                   FROM customer_preferences WHERE customer_id=? ORDER BY revision DESC LIMIT 1""",
                (customer_id,),
            ).fetchone()
            next_rev = (int(prev[0]) + 1) if prev else 1
            pref_wd = body.preferred_weekday if "preferred_weekday" in fields_set else (prev[1] if prev else None)
            arr_pref = (
                (body.arrival_preference or "not_sure")
                if "arrival_preference" in fields_set
                else (prev[2] if prev else "not_sure")
            )
            typ_veh = body.typical_vehicle if "typical_vehicle" in fields_set else (prev[3] if prev else None)
            typ_cargo = body.typical_cargo if "typical_cargo" in fields_set else (prev[4] if prev else None)
            lead_d = body.lead_days if "lead_days" in fields_set else (prev[5] if prev else None)

            conn.execute(
                """INSERT INTO customer_preferences
                   (customer_id, revision, effective_at, recorded_at, preferred_weekday,
                    arrival_preference, typical_vehicle, typical_cargo, lead_days, source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'manager_edit')""",
                (customer_id, next_rev, now_utc, now_utc, pref_wd, arr_pref, typ_veh, typ_cargo, lead_d),
            )

        cv = bump_change_version(conn, now_myt, f"client_profile:{customer_id}")

    detail = get_client_detail(db_path, customer_id, now_myt)
    return {**detail, "change_version": cv}


def add_client_alias(
    db_path: Path,
    customer_id: str,
    body: ClientAliasCreate,
    now_myt: datetime,
) -> dict[str, Any]:
    """Approve and attach a company name spelling alias to a client."""
    now_utc = to_utc_iso(now_myt)
    raw = body.raw_name.strip()
    norm = normalize_company_name(raw)
    if not norm:
        raise ManagerError("validation_error", "Alias name must contain letters or digits", 422)

    with write_transaction(db_path) as conn:
        if not conn.execute("SELECT 1 FROM customers WHERE id=?", (customer_id,)).fetchone():
            raise ManagerError("not_found", f"Customer {customer_id!r} not found", 404)
        conflict = conn.execute(
            """SELECT customer_id FROM customer_aliases
               WHERE normalized_name=? AND approved=1 AND customer_id!=? LIMIT 1""",
            (norm, customer_id),
        ).fetchone()
        if conflict:
            raise ManagerError(
                "alias_conflict",
                f"Alias {raw!r} is already approved for customer {conflict[0]!r}",
                409,
            )
        _upsert_approved_alias(conn, customer_id, raw, now_utc)
        row = conn.execute(
            """SELECT id, raw_name, normalized_name, approved, decided_at
               FROM customer_aliases WHERE customer_id=? AND normalized_name=?""",
            (customer_id, norm),
        ).fetchone()
        cv = bump_change_version(conn, now_myt, f"client_alias_add:{customer_id}")

    return {
        "alias": {
            "id": int(row[0]),
            "raw_name": str(row[1]),
            "normalized_name": str(row[2]),
            "approved": bool(row[3]),
            "decided_at": str(row[4]),
        },
        "change_version": cv,
    }


def delete_client_alias(
    db_path: Path,
    customer_id: str,
    alias_id: int,
    now_myt: datetime,
) -> dict[str, Any]:
    """Remove an alias from a client."""
    with write_transaction(db_path) as conn:
        row = conn.execute(
            "SELECT id FROM customer_aliases WHERE id=? AND customer_id=?",
            (alias_id, customer_id),
        ).fetchone()
        if not row:
            raise ManagerError("not_found", f"Alias {alias_id} not found for customer {customer_id!r}", 404)
        conn.execute("DELETE FROM customer_aliases WHERE id=? AND customer_id=?", (alias_id, customer_id))
        cv = bump_change_version(conn, now_myt, f"client_alias_del:{customer_id}:{alias_id}")

    return {
        "deleted_alias_id": alias_id,
        "customer_id": customer_id,
        "change_version": cv,
    }


def merge_clients(
    db_path: Path,
    body: ClientMergeCommand,
    now_myt: datetime,
) -> dict[str, Any]:
    """Atomically merge duplicate source clients into one target client and delete source shells."""
    target = body.target_customer_id.strip()
    sources = list(dict.fromkeys(s.strip() for s in body.source_customer_ids if s.strip()))
    if not sources:
        raise ManagerError("validation_error", "Provide at least one source customer ID to merge", 422)
    if target in sources:
        raise ManagerError("validation_error", "Target customer cannot also appear in source_customer_ids", 422)

    reassigned_requests = 0
    reassigned_reviews = 0
    merged_aliases = 0
    reassigned_disruptions = 0

    with write_transaction(db_path) as conn:
        t_row = conn.execute("SELECT created_at FROM customers WHERE id=?", (target,)).fetchone()
        if not t_row:
            raise ManagerError("not_found", f"Target customer {target!r} not found", 404)
        earliest_created = str(t_row[0])

        for src in sources:
            s_row = conn.execute("SELECT created_at FROM customers WHERE id=?", (src,)).fetchone()
            if not s_row:
                raise ManagerError("not_found", f"Source customer {src!r} not found", 404)
            if str(s_row[0]) < earliest_created:
                earliest_created = str(s_row[0])

        if earliest_created < str(t_row[0]):
            conn.execute("UPDATE customers SET created_at=? WHERE id=?", (earliest_created, target))

        for src in sources:
            cur = conn.execute("UPDATE manager_requests SET customer_id=? WHERE customer_id=?", (target, src))
            reassigned_requests += cur.rowcount

            cur = conn.execute(
                "UPDATE customer_match_reviews SET resolved_customer_id=? WHERE resolved_customer_id=?",
                (target, src),
            )
            reassigned_reviews += cur.rowcount
            conn.execute(
                "UPDATE customer_match_reviews SET previous_customer_id=? WHERE previous_customer_id=?",
                (target, src),
            )

            cur = conn.execute(
                "UPDATE calendar_disruptions SET customer_id=? WHERE customer_id=?",
                (target, src),
            )
            reassigned_disruptions += cur.rowcount

            cur = conn.execute(
                """INSERT OR IGNORE INTO customer_aliases
                   (customer_id, raw_name, normalized_name, approved, decided_at, actor)
                   SELECT ?, raw_name, normalized_name, approved, decided_at, actor
                   FROM customer_aliases WHERE customer_id=?""",
                (target, src),
            )
            merged_aliases += cur.rowcount
            conn.execute("DELETE FROM customer_aliases WHERE customer_id=?", (src,))
            conn.execute("DELETE FROM customer_preferences WHERE customer_id=?", (src,))
            conn.execute("DELETE FROM customers WHERE id=?", (src,))

        foreign_keys(conn)
        cv = bump_change_version(conn, now_myt, f"client_merge:{target}")

    detail = get_client_detail(db_path, target, now_myt)
    return {
        "target_customer_id": target,
        "merged_source_ids": sources,
        "reassigned_requests": reassigned_requests,
        "reassigned_reviews": reassigned_reviews,
        "merged_aliases": merged_aliases,
        "reassigned_disruptions": reassigned_disruptions,
        "change_version": cv,
        "client": detail,
    }
