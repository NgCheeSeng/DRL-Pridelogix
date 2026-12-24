"""Weekly defaults, next-week fixed crew/reserve pool, number-only attendance, and staffing overrides."""
from __future__ import annotations

import calendar
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from pridelogix.pilot import monday
from website_deployment.manager_service import ManagerError

from .capacity import assess_shift
from .clock_engine import drain_due_events
from .contracts import (
    DailyAttendanceUpdate,
    DateRosterOverride,
    NextWeekRosterUpdate,
    StaffingOverrideCommand,
    WeeklyRosterUpdate,
)
from .database import connect, digest, encode
from .history import snapshot_as_of
from .history.runtime import bump_change_version
from .history.schema import to_utc_iso
from .operations import promote_waitlist_for_day
from .transactions import advance_day, day_revision, write_transaction
from .working_day import DEFAULT_STAFF, roster_limit


def get_weekly_roster(db_path: Path, now_myt: datetime) -> dict[str, Any]:
    days = [
        dict(weekday=i, label=calendar.day_name[i], headcount=count, shift_start="08:00",
             shift_end=("16:00" if i == 5 else "08:00" if i == 6 else "18:00"), closed=i == 6)
        for i, count in enumerate(DEFAULT_STAFF)
    ]
    next_wk = (monday(now_myt.date()) + timedelta(days=7)).isoformat()
    cur_wk = monday(now_myt.date()).isoformat()
    with closing(connect(db_path, readonly=True)) as conn:
        for wd, count, start, end, closed in conn.execute(
            """SELECT weekday, headcount, shift_start, shift_end, closed FROM weekly_roster_defaults
               WHERE julianday(updated_at) <= julianday(?)""",
            (to_utc_iso(now_myt),),
        ):
            days[wd].update(headcount=count, shift_start=start, shift_end=end, closed=bool(closed))
        pools = {
            r[0]: int(r[1])
            for r in conn.execute(
                "SELECT week_start, workers FROM reserve_pools WHERE week_start IN (?, ?)",
                (cur_wk, next_wk),
            )
        }
    return {
        "days": days,
        "current_week_start": cur_wk,
        "current_week_reserve_pool": pools.get(cur_wk, 0),
        "next_week_start": next_wk,
        "next_week_reserve_pool": pools.get(next_wk, 0),
    }


def set_week_fixed_roster(
    db_path: Path, week_start: date, body: NextWeekRosterUpdate, now_myt: datetime,
) -> dict[str, Any]:
    """Set fixed Mon-Fri and Saturday headcounts plus weekly reserve pool for a target week."""
    wk_mon = monday(week_start)
    wk_s = wk_mon.isoformat()
    now_utc = to_utc_iso(now_myt)
    reason = body.reason.strip() or "Weekly fixed roster"
    updated_days: list[dict[str, Any]] = []
    all_promoted: list[dict[str, Any]] = []
    all_at_risk: list[dict[str, Any]] = []

    with write_transaction(db_path) as conn:
        conn.execute(
            """INSERT INTO reserve_pools(week_start, workers, effective_at, recorded_at, actor)
               VALUES (?, ?, ?, ?, 'local-manager')
               ON CONFLICT(week_start) DO UPDATE SET
                 workers=excluded.workers, effective_at=excluded.effective_at,
                 recorded_at=excluded.recorded_at, actor='local-manager'""",
            (wk_s, body.reserve_pool, now_utc, now_utc),
        )
        for offset in range(6):  # Mon..Sat (Sun remains closed)
            d = wk_mon + timedelta(days=offset)
            d_s = d.isoformat()
            hc = body.saturday_headcount if offset == 5 else body.mon_fri_headcount
            conn.execute(
                """INSERT INTO roster_overrides(day, headcount, reason, effective_at, recorded_at, actor)
                   VALUES (?, ?, ?, ?, ?, 'local-manager')
                   ON CONFLICT(day) DO UPDATE SET
                     headcount=excluded.headcount, reason=excluded.reason,
                     effective_at=excluded.effective_at, recorded_at=excluded.recorded_at""",
                (d_s, hc, reason, now_utc, now_utc),
            )
            advance_day(conn, d_s)
            if hc > 0:
                all_promoted.extend(promote_waitlist_for_day(conn, d, now_myt))
            risks = assess_shift(conn, d, now_myt).risks
            all_at_risk.extend(risks)
            updated_days.append({"day": d_s, "headcount": hc, "at_risk_count": len(risks)})

        cv = bump_change_version(conn, now_myt, f"week_fixed_roster:{wk_s}")

    return {
        "week_start": wk_s,
        "mon_fri_headcount": body.mon_fri_headcount,
        "saturday_headcount": body.saturday_headcount,
        "reserve_pool": body.reserve_pool,
        "days": updated_days,
        "promoted_waitlist": all_promoted,
        "at_risk_bookings": all_at_risk,
        "change_version": cv,
    }


def record_daily_attendance(
    db_path: Path, day: date, body: DailyAttendanceUpdate, now_myt: datetime
) -> dict[str, Any]:
    """Record daily attendance from a single `workers_present` count (or explicit present/absent) and refresh."""
    day_s = day.isoformat()
    now_utc = to_utc_iso(now_myt)

    with write_transaction(db_path) as conn:
        if body.workers_present is not None:
            present = int(body.workers_present)
            commit_row = conn.execute(
                """SELECT committed FROM staffing_decisions
                   WHERE service_day=? AND phase='COMMIT' AND julianday(recorded_at)<=julianday(?)
                   ORDER BY revision DESC LIMIT 1""",
                (day_s, now_utc),
            ).fetchone()
            if commit_row and commit_row[0] is not None:
                expected_reg = int(commit_row[0])
            else:
                expected_reg, _ = roster_limit(snapshot_as_of(conn, now_myt), day)
            absent = max(0, expected_reg - present)
        else:
            present = int(body.regular_present or 0)
            absent = int(body.regular_absent or 0)

        groups = (
            ("regular", "present", present),
            ("regular", "absent", absent),
            ("reserve", "offered", body.reserves_offered),
        )
        conn.execute("DELETE FROM workforce_attendance WHERE day=? AND origin='local'", (day_s,))
        conn.executemany(
            """INSERT INTO workforce_attendance(id, day, worker_id, role, status, effective_at, recorded_at, origin)
               VALUES (?, ?, NULL, ?, ?, ?, ?, 'local')""",
            ((f"ATT-{uuid4().hex}", day_s, role, status, now_utc, now_utc)
             for role, status, count in groups for _ in range(count)),
        )
        new_rev = advance_day(conn, day_s)
        bump_change_version(conn, now_myt, f"attendance:{day_s}")

    refreshed = drain_due_events(db_path, now_myt)
    return {
        "day": day_s,
        "workers_present": present,
        "regular_present": present,
        "regular_absent": absent,
        "reserves_offered": body.reserves_offered,
        "revision": new_rev,
        "change_version": refreshed["status"]["change_version"],
        "actions_taken": refreshed["actions_taken"],
    }


def apply_staffing_override(
    db_path: Path, day: date, body: StaffingOverrideCommand, now_myt: datetime
) -> dict[str, Any]:
    """Apply an explicit pinned manager staffing override preserved across automatic refreshes."""
    day_s = day.isoformat()
    now_utc = to_utc_iso(now_myt)
    with write_transaction(db_path) as conn:
        cur_rev = day_revision(conn, day_s)
        if cur_rev != body.expected_revision:
            raise ManagerError("stale_revision", "Refresh this day before saving a staffing override", 409, day=day_s, revision=cur_rev)
        cap, _ = roster_limit(snapshot_as_of(conn, now_myt), day)
        if body.approved_workers > cap:
            raise ManagerError("capacity_unavailable", f"Override {body.approved_workers} exceeds rostered cap {cap}", 422)
        next_sd_rev = conn.execute(
            "SELECT COALESCE(MAX(revision), 0) + 1 FROM staffing_decisions WHERE service_day=?", (day_s,)
        ).fetchone()[0]
        phase = "REVISE" if day == now_myt.date() and now_myt.hour >= 8 else "COMMIT"
        payload_meta = {"actor": "local-manager", "pinned_override": True, "reason": body.reason}
        conn.execute(
            """INSERT INTO staffing_decisions(
                   service_day, phase, revision, cutoff, recorded_at, cap, recommendation,
                   approved, committed, final, input_digest, policy, reason, inputs
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'manager-override', ?, ?)""",
            (
                day_s, phase, next_sd_rev, now_utc, now_utc, cap, body.approved_workers,
                body.approved_workers, body.approved_workers, body.approved_workers,
                digest(payload_meta), body.reason, encode(payload_meta),
            ),
        )
        conn.execute(
            """INSERT INTO shift_workforce(day, available_workers, recommended_workers, actual_workers, policy_source, recorded_at)
               VALUES (?, ?, ?, ?, 'manager-override', ?)
               ON CONFLICT(day) DO UPDATE SET
                 actual_workers=excluded.actual_workers,
                 policy_source=excluded.policy_source,
                 recorded_at=excluded.recorded_at""",
            (day_s, cap, body.approved_workers, body.approved_workers, now_utc),
        )
        new_rev = advance_day(conn, day_s)
        at_risk = assess_shift(conn, day, now_myt).risks
        cv = bump_change_version(conn, now_myt, f"staffing_override:{day_s}")
        return {
            "day": day_s,
            "approved_workers": body.approved_workers,
            "pinned_override": True,
            "reason": body.reason,
            "revision": new_rev,
            "at_risk_bookings": at_risk,
            "change_version": cv,
        }


def set_weekly_roster(db_path: Path, body: WeeklyRosterUpdate, now_myt: datetime) -> dict[str, Any]:
    now_utc = to_utc_iso(now_myt)
    with write_transaction(db_path) as conn:
        for entry in body.days:
            conn.execute(
                """INSERT INTO weekly_roster_defaults(weekday, headcount, shift_start, shift_end, closed, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(weekday) DO UPDATE SET
                     headcount=excluded.headcount, shift_start=excluded.shift_start,
                     shift_end=excluded.shift_end, closed=excluded.closed, updated_at=excluded.updated_at""",
                (entry.weekday, entry.headcount, entry.shift_start, entry.shift_end, int(entry.closed), now_utc),
            )
        cv = bump_change_version(conn, now_myt, "weekly_roster_updated")
    return {"status": "updated", "days_updated": len(body.days), "change_version": cv}


def change_roster_override(
    db_path: Path, day: date, body: DateRosterOverride | None, now_myt: datetime,
) -> dict[str, Any]:
    """Setting or removing an override must reconcile the queue before reporting a revision."""
    day_s = day.isoformat()
    now_utc = to_utc_iso(now_myt)
    with write_transaction(db_path) as conn:
        if body is None:
            conn.execute("DELETE FROM roster_overrides WHERE day=?", (day_s,))
            trigger = "roster_override_deleted"
        else:
            cur_rev = day_revision(conn, day_s)
            if cur_rev != body.expected_revision:
                raise ManagerError("stale_revision", "Refresh this day before updating its roster override", 409, day=day_s, revision=cur_rev)
            conn.execute(
                """INSERT INTO roster_overrides(day, headcount, reason, effective_at, recorded_at, actor)
                   VALUES (?, ?, ?, ?, ?, 'local-manager')
                   ON CONFLICT(day) DO UPDATE SET
                     headcount=excluded.headcount, reason=excluded.reason,
                     effective_at=excluded.effective_at, recorded_at=excluded.recorded_at""",
                (day_s, body.headcount, body.reason, now_utc, now_utc),
            )
            trigger = "roster_override"
        advance_day(conn, day_s)
        cap, source = roster_limit(snapshot_as_of(conn, now_myt), day)
        promoted = promote_waitlist_for_day(conn, day, now_myt) if cap else []
        return {
            "day": day_s, "headcount": cap, "source": source,
            "revision": day_revision(conn, day_s), "promoted_waitlist": promoted,
            "at_risk_bookings": assess_shift(conn, day, now_myt).risks,
            "change_version": bump_change_version(conn, now_myt, f"{trigger}:{day_s}"),
        }
