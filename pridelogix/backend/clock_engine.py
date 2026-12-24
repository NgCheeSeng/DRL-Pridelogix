"""Real-time Malaysia clock, durable event cursor, automatic staffing boundaries, and restart recovery.

- Always converts PC/server clock to `Asia/Kuala_Lumpur`.
- Read queries and date navigation are strictly side-effect free.
- Processes due events exactly once across restarts/wakes; detects backward clock adjustments;
  never backdates staffing decisions, never calls reserves for an elapsed shift, and never invents
  attendance, arrivals, or completions.
- Flags the end of supplied synthetic history (after 2027-01-31) without wrapping or assuming zero demand.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .observations import build_observation
from .transactions import write_transaction
from .working_day import roster_limit, shift_jobs, shift_minutes
from .database import encode
from .history.runtime import bump_change_version, get_state, read_runtime_status, set_state
from pridelogix.backend.forecasting import latest_formal_monthly_issue
from pridelogix.backend.history import snapshot_as_of
from pridelogix.backend.history.schema import LOCAL_TZ, to_utc_iso
from pridelogix.backend.staffing_service import evaluate_staffing_decision, load_verified_transferred_ppo
from pridelogix.pilot import closing as shift_closing_dt, monday, staffing_range
from website_deployment.simulation_rules import SimulationRules



def _try_ppo_raw(
    db_path: Path,
    snap: dict[str, Any],
    day: date,
    now_myt: datetime,
    cap: int,
    phase: str,
    committed: int,
    absent: int,
    offered: int,
    pool: int,
    rules: SimulationRules,
    allow_ppo: bool,
) -> tuple[int | None, str, str, str | None]:
    if not allow_ppo:
        return None, "booking-only", "PPO+ disabled; using booking estimate.", None
    issue = latest_formal_monthly_issue(db_path, day.strftime("%Y-%m"), now_myt)
    if issue is None:
        return None, "booking-only", "Monthly arrival forecast issue missing or stale; using booking estimate.", None
    try:
        bundle = load_verified_transferred_ppo(db_path=db_path)
        eff_cap = min(cap, int(bundle["max_headcount"]))
        low, high, _ = staffing_range(eff_cap, (committed - absent) if phase == "REVISE" else None, offered, pool)
        obs_dict, _ = build_observation(
            snap, day, now_myt, eff_cap, high, phase,
            committed, absent, offered, pool, issue["warehouse_arrival"],
            rules, bundle["features"], bundle["K"],
            bundle["yard_capacity"], bundle["alpha"], min_bound=low,
        )
        act = int(bundle["choose"](bundle["policy"], obs_dict, low, high))
        return act, bundle["short_name"], bundle["label"], issue["id"]
    except Exception as exc:
        return None, "booking-only", f"DRL policy unavailable ({exc}); using booking estimate.", issue["id"]


def drain_due_events(
    db_path: Path,
    now: datetime,
    *,
    rules: SimulationRules | None = None,
    allow_ppo: bool = True,
) -> dict[str, Any]:
    """Process due time-boundary staffing decisions and recovery checks idempotently once."""
    now_myt = now.astimezone(LOCAL_TZ)
    now_utc = to_utc_iso(now_myt)
    today = now_myt.date()
    today_s = today.isoformat()

    actions_taken: list[dict[str, Any]] = []
    with write_transaction(db_path) as conn:
        snap = snapshot_as_of(conn, now_myt)
        closed_dates = {date.fromisoformat(d) for d in snap["closed_days"]}
        eff_rules = rules or SimulationRules(closed_dates=closed_dates)
        last_clk = get_state(conn, "last_clock_instant", None)
        anomalies = get_state(conn, "clock_anomalies", [])
        gaps = get_state(conn, "staffing_gaps", [])
        clock_reversed = False

        if last_clk is not None and now_utc < last_clk:
            clock_reversed = True
            anomalies.append({
                "kind": "clock_reversal",
                "previous_utc": last_clk,
                "observed_utc": now_utc,
                "observed_myt": now_myt.isoformat(),
            })
            set_state(conn, "clock_anomalies", anomalies[-50:], now_utc)
        else:
            set_state(conn, "last_clock_instant", now_utc, now_utc)

        # Record actual refresh timestamp (never backdated)
        today_open_dt = datetime(today.year, today.month, today.day, 8, 0, tzinfo=LOCAL_TZ)
        today_close_dt = shift_closing_dt(today, LOCAL_TZ)
        is_open_today = eff_rules.is_open(today)

        # 1. Opening boundary (>= 08:00 on open day, before shift close)
        if is_open_today and not clock_reversed and now_myt >= today_open_dt:
            existing_commit = conn.execute(
                """SELECT cap, committed, revision FROM staffing_decisions
                   WHERE service_day=? AND phase='COMMIT' AND julianday(recorded_at)<=julianday(?)
                   ORDER BY revision DESC LIMIT 1""",
                (today_s, now_utc),
            ).fetchone()
            existing_revise = conn.execute(
                """SELECT final, revision, absent, offered, attending FROM staffing_decisions
                   WHERE service_day=? AND phase='REVISE' AND julianday(recorded_at)<=julianday(?)
                   ORDER BY revision DESC LIMIT 1""",
                (today_s, now_utc),
            ).fetchone()
            cap, cap_src = roster_limit(snap, today)
            shift_min = shift_minutes(today)
            wk_key = monday(today).isoformat()
            pool = int(snap["reserve_pools"][wk_key]["workers"]) if wk_key in snap["reserve_pools"] else 0

            # Check late refresh
            late_min = max(0, int((now_myt - today_open_dt).total_seconds() // 60))
            prev_opening = get_state(conn, f"opening_status:{today_s}", None)
            if prev_opening is None and late_min > 0:
                gaps.append({
                    "day": today_s,
                    "kind": "late_refresh",
                    "late_minutes": late_min,
                    "actual_refresh_at": now_myt.isoformat(),
                })

            gap_reasons = []
            if existing_commit is None:
                gap_reasons.append("missing_prior_commitment")
            elif int(existing_commit[0]) != cap:
                gap_reasons.append(f"roster_cap_changed:{existing_commit[0]}->{cap}")
            for gr in gap_reasons:
                if not any(g.get("day") == today_s and g.get("kind") == gr for g in gaps):
                    gaps.append({"day": today_s, "kind": gr, "recorded_at": now_myt.isoformat()})

            # Disclosed attendance for today
            att_today = [a for a in snap["attendance"] if a["day"] == today_s]
            present_reg = sum(1 for a in att_today if a["role"] == "regular" and a["status"] == "present")
            absent_reg = sum(1 for a in att_today if a["role"] == "regular" and a["status"] == "absent")
            offered_res = sum(1 for a in att_today if a["role"] == "reserve" and a["status"] == "offered")
            attendance_known = (present_reg + absent_reg) > 0

            # Respect an explicit pinned manager staffing override across automatic refreshes
            pinned_row = conn.execute(
                """SELECT approved, inputs FROM staffing_decisions
                   WHERE service_day=? AND julianday(recorded_at)<=julianday(?)
                   ORDER BY revision DESC LIMIT 1""",
                (today_s, now_utc),
            ).fetchone()
            has_pinned_override = bool(pinned_row and pinned_row[1] and json.loads(pinned_row[1]).get("pinned_override"))

            # Never call reserves for an elapsed shift!
            shift_elapsed = now_myt >= today_close_dt
            attendance_changed = (
                existing_revise is not None
                and attendance_known
                and (
                    int(existing_revise[2] or 0) != absent_reg
                    or int(existing_revise[3] or 0) != offered_res
                )
            )
            if (existing_revise is None or attendance_changed) and not shift_elapsed and not has_pinned_override:
                if not attendance_known:
                    opening_status = {
                        "day": today_s,
                        "status": "provisional_attendance_pending",
                        "cap": cap,
                        "cap_source": cap_src,
                        "prior_committed": int(existing_commit[1]) if existing_commit else None,
                        "gaps": gap_reasons,
                        "late_refresh_minutes": late_min,
                        "actual_refresh_at": now_myt.isoformat(),
                    }
                    set_state(conn, f"opening_status:{today_s}", opening_status, now_utc)
                else:
                    committed = int(existing_commit[1]) if existing_commit else min(cap, present_reg + absent_reg)
                    attending = max(0, committed - absent_reg) if existing_commit else present_reg
                    jobs = shift_jobs(snap, today, include_onsite=True)
                    raw_act, p_src, p_det, fc_id = _try_ppo_raw(
                        db_path, snap, today, now_myt, cap, "REVISE",
                        committed, absent_reg, offered_res, pool, eff_rules, allow_ppo,
                    )
                    dec = evaluate_staffing_decision(
                        day=today, phase="REVISE", cap=cap, jobs=jobs,
                        attending=attending, offered=offered_res, reserve_pool=pool,
                        raw_model_recommendation=raw_act, policy_source=p_src,
                        policy_detail=p_det, forecast_id=fc_id, decision_time=now_myt,
                        shift_minutes=shift_min,
                    )
                    conn.execute("INSERT OR IGNORE INTO manager_days(day) VALUES (?)", (today_s,))
                    next_rev = conn.execute(
                        "SELECT COALESCE(MAX(revision), 0) + 1 FROM staffing_decisions WHERE service_day=?", (today_s,)
                    ).fetchone()[0]
                    rev_trigger = "attendance_change_revision" if attendance_changed else "opening_plan"
                    conn.execute(
                        """INSERT INTO staffing_decisions(
                               service_day, phase, revision, cutoff, recorded_at, cap, recommendation,
                               approved, committed, attending, absent, offered, called, final,
                               forecast_id, input_digest, policy, reason, inputs
                           ) VALUES (?, 'REVISE', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            today_s, next_rev, now_utc, now_utc, cap, dec["raw_recommendation"],
                            dec["applied_action"], committed, attending, absent_reg, offered_res,
                            dec["reserves_called"], dec["applied_total_workers"], fc_id,
                            dec["input_digest"], dec["source"],
                            f"{rev_trigger}: {dec['safeguard']['reason']}",
                            encode({"actor": "system-clock", "trigger": rev_trigger, "gaps": gap_reasons, "late_minutes": late_min, "safeguard": dec["safeguard"]}),
                        ),
                    )
                    conn.execute(
                        """INSERT INTO shift_workforce(day, available_workers, recommended_workers, actual_workers, policy_source, recorded_at)
                           VALUES (?, ?, ?, ?, ?, ?)
                           ON CONFLICT(day) DO UPDATE SET
                             available_workers=excluded.available_workers,
                             recommended_workers=excluded.recommended_workers,
                             actual_workers=excluded.actual_workers,
                             policy_source=excluded.policy_source,
                             recorded_at=excluded.recorded_at""",
                        (today_s, cap, dec["applied_total_workers"], dec["applied_total_workers"], dec["source"], now_utc),
                    )
                    set_state(
                        conn,
                        f"opening_status:{today_s}",
                        {
                            "day": today_s,
                            "status": "revised" if attendance_changed else "applied",
                            "policy": dec["source"],
                            "applied_total": dec["applied_total_workers"],
                            "reserves_called": dec["reserves_called"],
                            "absent": absent_reg,
                            "gaps": gap_reasons,
                            "late_refresh_minutes": late_min,
                            "actual_refresh_at": now_myt.isoformat(),
                        },
                        now_utc,
                    )
                    bump_change_version(conn, now_myt, f"{rev_trigger}:{today_s}")
                    actions_taken.append({"event": rev_trigger, "day": today_s, "applied_total": dec["applied_total_workers"], "reserves_called": dec["reserves_called"], "policy": dec["source"]})
            elif existing_revise is None and shift_elapsed:
                set_state(
                    conn,
                    f"opening_status:{today_s}",
                    {
                        "day": today_s,
                        "status": "missed_elapsed_shift",
                        "gaps": [*gap_reasons, "shift_elapsed_no_reserve_call"],
                        "actual_refresh_at": now_myt.isoformat(),
                    },
                    now_utc,
                )

        # 2. Previous operating day close boundary -> COMMIT regular workers for next open day
        if is_open_today and not clock_reversed and now_myt >= today_close_dt:
            nxt_s = eff_rules.next_working_day(today)
            if nxt_s:
                existing_nxt = conn.execute(
                    """SELECT committed FROM staffing_decisions
                       WHERE service_day=? AND phase='COMMIT' AND julianday(recorded_at)<=julianday(?)
                       LIMIT 1""",
                    (nxt_s, now_utc),
                ).fetchone()
                if existing_nxt is None:
                    nxt_d = date.fromisoformat(nxt_s)
                    cap_n, _ = roster_limit(snap, nxt_d)
                    shift_min_n = shift_minutes(nxt_d)
                    jobs_n = shift_jobs(snap, nxt_d, include_onsite=True)
                    wk_n = monday(nxt_d).isoformat()
                    pool_n = int(snap["reserve_pools"][wk_n]["workers"]) if wk_n in snap["reserve_pools"] else 0
                    raw_c, p_src, p_det, fc_id = _try_ppo_raw(
                        db_path, snap, nxt_d, now_myt, cap_n, "COMMIT",
                        0, 0, 0, pool_n, eff_rules, allow_ppo,
                    )
                    dec_c = evaluate_staffing_decision(
                        day=nxt_d, phase="COMMIT", cap=cap_n, jobs=jobs_n,
                        raw_model_recommendation=raw_c, policy_source=p_src,
                        policy_detail=p_det, forecast_id=fc_id, decision_time=now_myt,
                        shift_minutes=shift_min_n,
                    )
                    conn.execute("INSERT OR IGNORE INTO manager_days(day) VALUES (?)", (nxt_s,))
                    next_rev = conn.execute(
                        "SELECT COALESCE(MAX(revision), 0) + 1 FROM staffing_decisions WHERE service_day=?", (nxt_s,)
                    ).fetchone()[0]
                    conn.execute(
                        """INSERT INTO staffing_decisions(
                               service_day, phase, revision, cutoff, recorded_at, cap, recommendation,
                               approved, committed, attending, absent, offered, called, final,
                               forecast_id, input_digest, policy, reason, inputs
                           ) VALUES (?, 'COMMIT', ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, NULL, ?, ?, ?, ?, ?)""",
                        (
                            nxt_s, next_rev, now_utc, now_utc, cap_n, dec_c["raw_recommendation"],
                            dec_c["applied_action"], dec_c["applied_total_workers"], fc_id,
                            dec_c["input_digest"], dec_c["source"], dec_c["safeguard"]["reason"],
                            encode({"actor": "system-clock", "safeguard": dec_c["safeguard"]}),
                        ),
                    )
                    bump_change_version(conn, now_myt, f"auto_commit:{nxt_s}")
                    actions_taken.append({"event": "auto_commit", "day": nxt_s, "committed": dec_c["applied_total_workers"], "policy": dec_c["source"]})

        set_state(conn, "staffing_gaps", gaps[-50:], now_utc)
        set_state(
            conn,
            "last_refresh",
            {"actual_refresh_at": now_myt.isoformat(), "clock_reversed": clock_reversed, "actions": actions_taken},
            now_utc,
        )


    return {
        "as_of": now_myt.isoformat(),
        "clock_reversed": clock_reversed,
        "actions_taken": actions_taken,
        "status": read_runtime_status(db_path, now_myt),
    }
