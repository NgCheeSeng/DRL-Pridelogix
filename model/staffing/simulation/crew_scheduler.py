"""Constrained one-bay crew placement, capacity verification, minimum-staffing safeguard,
and dynamic mid-shift crew reallocation powered by OR-Tools CP-SAT (Apache-2.0).

One authoritative scheduling service shared by advance calendar availability, booking admission,
cross-day at-risk rescheduling, live shift crew reallocation, 7-day forecast staffing gap checks,
and coursework evaluation.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from ortools.sat.python import cp_model

from pridelogix.inbound import estimate as ref_estimate, partition_full_cycle
from pridelogix.pilot import MINIMUM

SOLVER_NAME = "ortools-cp-sat"
GRID_MINUTES = 15
DEFAULT_BUFFER_MINUTES = 30
DEFAULT_ALPHA = 0.65


@dataclass(frozen=True)
class WorkerSpec:
    worker_id: str
    qualifications: tuple[str, ...] = ("container", "lorry", "checking", "putaway")
    available_start_min: int = 0
    available_end_min: int = 600
    breaks: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class ShiftJob:
    """One inbound job to schedule inside an operating window (minutes relative to shift 00:00)."""
    booking_id: str
    vehicle_type: str  # "container" | "lorry"
    vehicle_format: str
    cargo_type: str
    earliest_min: int
    deadline_min: int
    remaining_setup_min: float
    remaining_unload_min: float
    remaining_post_min: float
    already_unloaded: bool = False
    in_bay_locked: bool = False
    urgent: bool = False
    submitted_order: int = 0
    required_unload_skill: str | None = None

    @property
    def unload_skill(self) -> str:
        return self.required_unload_skill or self.vehicle_type


@dataclass(frozen=True)
class PlannedInterval:
    booking_id: str
    stage: str  # "unloading" | "buffer" | "post_unload"
    start_min: int
    end_min: int
    worker_ids: tuple[str, ...]
    bay_id: str | None = None
    trigger_code: str = "cp_sat_plan"


@dataclass
class ScheduleResult:
    feasible: bool
    verified: bool
    solver_status: str
    headcount: int
    conflict_type: str | None = None  # "staffing_shortage" | "bay_conflict" | "qualification_conflict" | "solver_timeout"
    reason: str = ""
    intervals: list[PlannedInterval] = field(default_factory=list)
    order_outcomes: dict[str, dict[str, Any]] = field(default_factory=dict)
    affected_orders: list[str] = field(default_factory=list)
    min_slack_min: int | None = None


def duration_minutes_for(setup_min: float, work_min: float, workers: int, alpha: float = DEFAULT_ALPHA) -> int:
    if workers <= 0:
        return 10**6
    if setup_min + work_min <= 0:
        return 0
    return max(1, int(math.ceil(setup_min + work_min * ((4.0 / workers) ** alpha))))


def build_default_workers(headcount: int, shift_minutes: int) -> list[WorkerSpec]:
    return [
        WorkerSpec(
            worker_id=f"W{i:02d}",
            qualifications=("container", "lorry", "checking", "putaway"),
            available_start_min=0,
            available_end_min=shift_minutes,
        )
        for i in range(1, headcount + 1)
    ]


def job_from_vehicle(
    booking_id: str,
    vehicle_type: str,
    vehicle_format: str,
    cargo_type: str,
    *,
    earliest_min: int,
    deadline_min: int,
    urgent: bool = False,
    submitted_order: int = 0,
    already_unloaded: bool = False,
    in_bay_locked: bool = False,
) -> ShiftJob:
    fixed, work = ref_estimate(vehicle_format, cargo_type)
    setup, unload, checking, putaway = partition_full_cycle(fixed + work, vehicle_type)
    return ShiftJob(
        booking_id=booking_id,
        vehicle_type=vehicle_type,
        vehicle_format=vehicle_format,
        cargo_type=cargo_type,
        earliest_min=earliest_min,
        deadline_min=deadline_min,
        remaining_setup_min=0.0 if already_unloaded else setup,
        remaining_unload_min=0.0 if already_unloaded else unload,
        remaining_post_min=0.0 if vehicle_type == "lorry" else (checking + putaway),
        already_unloaded=already_unloaded,
        in_bay_locked=in_bay_locked,
        urgent=urgent,
        submitted_order=submitted_order,
    )


def _round_up_grid(minutes: int, grid: int = GRID_MINUTES) -> int:
    if grid <= 1:
        return minutes
    return int(math.ceil(minutes / grid) * grid)


def _independent_verify(
    jobs: list[ShiftJob],
    workers: list[WorkerSpec],
    intervals: list[PlannedInterval],
    *,
    shift_minutes: int,
    buffer_minutes: int,
) -> tuple[bool, str]:
    """Independently verify every CP-SAT returned schedule against hard physical invariants."""
    valid_workers = {w.worker_id: w for w in workers}
    job_by_id = {j.booking_id: j for j in jobs}

    # 1. Check valid intervals, worker qualifications, and attendance windows
    bay_intervals: list[tuple[int, int, str]] = []
    worker_intervals: dict[str, list[tuple[int, int, str]]] = {}

    for iv in intervals:
        if iv.end_min <= iv.start_min:
            return False, f"Invalid interval bounds for {iv.booking_id} ({iv.start_min}..{iv.end_min})"
        if iv.bay_id is not None:
            bay_intervals.append((iv.start_min, iv.end_min, iv.booking_id))
        if iv.stage != "buffer" and len(iv.worker_ids) == 0:
            return False, f"Empty crew for active stage {iv.stage} on {iv.booking_id}"
        if len(iv.worker_ids) != len(set(iv.worker_ids)):
            return False, f"Duplicate worker IDs in interval {iv.booking_id}:{iv.stage}"
        job = job_by_id.get(iv.booking_id)
        for wid in iv.worker_ids:
            spec = valid_workers.get(wid)
            if spec is None:
                return False, f"Unknown worker {wid} assigned to {iv.booking_id}"
            if iv.start_min < spec.available_start_min or iv.end_min > spec.available_end_min:
                return False, f"Worker {wid} assigned outside attendance window"
            for b_start, b_end in spec.breaks:
                if iv.start_min < b_end and b_start < iv.end_min:
                    return False, f"Worker {wid} assigned during break {b_start}..{b_end}"
            if job is not None:
                needed_skill = job.unload_skill if iv.stage == "unloading" else "checking"
                if needed_skill not in spec.qualifications:
                    return False, f"Worker {wid} lacks skill {needed_skill} for {iv.booking_id}"
            worker_intervals.setdefault(wid, []).append((iv.start_min, iv.end_min, f"{iv.booking_id}:{iv.stage}"))

    # 2. Single serial unloading bay + buffer exclusivity
    bay_intervals.sort()
    for i in range(len(bay_intervals) - 1):
        s1, e1, b1 = bay_intervals[i]
        s2, e2, b2 = bay_intervals[i + 1]
        if s2 < e1 and b1 != b2:
            return False, f"Bay overlap between {b1} ({s1}..{e1}) and {b2} ({s2}..{e2})"

    # 3. Worker non-overlap across all concurrent stages
    for wid, ivs in worker_intervals.items():
        ivs.sort()
        for i in range(len(ivs) - 1):
            if ivs[i + 1][0] < ivs[i][1]:
                return False, f"Worker {wid} double-booked between {ivs[i][2]} and {ivs[i+1][2]}"

    # 4. Deadlines respected for all jobs
    for job in jobs:
        job_ivs = [iv for iv in intervals if iv.booking_id == job.booking_id]
        if not job.already_unloaded:
            unl = [iv for iv in job_ivs if iv.stage == "unloading"]
            if not unl:
                return False, f"Missing unloading interval for {job.booking_id}"
            if unl[0].start_min < job.earliest_min:
                return False, f"Job {job.booking_id} started before earliest_min"
            if job.vehicle_type == "lorry" and unl[0].end_min > job.deadline_min:
                return False, f"Lorry {job.booking_id} missed deadline {job.deadline_min}"
        if job.remaining_post_min > 0:
            post = [iv for iv in job_ivs if iv.stage == "post_unload"]
            if not post:
                return False, f"Missing post_unload interval for {job.booking_id}"
            if post[0].end_min > job.deadline_min:
                return False, f"Container {job.booking_id} missed deadline {job.deadline_min}"

    return True, "ok"


def _assign_concrete_workers(
    raw_tasks: list[tuple[str, str, int, int, int, str]],  # (bid, stage, start, end, req_w, skill)
    workers: list[WorkerSpec],
) -> list[tuple[str, str, int, int, tuple[str, ...]]] | None:
    """Deterministically assign disjoint qualified worker IDs to intervals solved by CP-SAT."""
    ordered = sorted(raw_tasks, key=lambda t: (t[2], t[3], 0 if t[1] == "unloading" else 1, t[0]))
    busy: dict[str, list[tuple[int, int]]] = {w.worker_id: list(w.breaks) for w in workers}
    assigned: list[tuple[str, str, int, int, tuple[str, ...]]] = []

    for bid, stage, start, end, req_w, skill in ordered:
        eligible = []
        for w in workers:
            if skill not in w.qualifications:
                continue
            if start < w.available_start_min or end > w.available_end_min:
                continue
            if any(start < be and bs < end for bs, be in busy[w.worker_id]):
                continue
            eligible.append(w.worker_id)
        if len(eligible) < req_w:
            return None
        chosen = tuple(eligible[:req_w])
        for wid in chosen:
            busy[wid].append((start, end))
        assigned.append((bid, stage, start, end, chosen))
    return assigned


def solve_shift_schedule(
    jobs: list[ShiftJob],
    workers_or_headcount: list[WorkerSpec] | int,
    *,
    shift_minutes: int = 600,
    horizon_minutes: int | None = None,
    buffer_minutes: int = DEFAULT_BUFFER_MINUTES,
    alpha: float = DEFAULT_ALPHA,
    time_budget_s: float = 1.0,
    seed: int = 42,
    snap_to_grid: bool = True,
    feasibility_only: bool = False,
) -> ScheduleResult:
    """Solve single-bay unloading + parallel post-unload crew schedule via OR-Tools CP-SAT.

    Distinguishes feasible plans, staffing shortages, qualification blockages, bay-time conflicts,
    and solver timeouts (`verified=False`). Independently verifies every returned schedule.
    """
    workers = (
        build_default_workers(workers_or_headcount, horizon_minutes or shift_minutes)
        if isinstance(workers_or_headcount, int)
        else list(workers_or_headcount)
    )
    headcount = len(workers)
    if not jobs:
        return ScheduleResult(
            feasible=True,
            verified=True,
            solver_status="OPTIMAL",
            headcount=headcount,
            reason="No active inbound orders to schedule.",
            min_slack_min=shift_minutes,
        )

    if headcount <= 0:
        return ScheduleResult(
            feasible=False,
            verified=True,
            solver_status="INFEASIBLE",
            headcount=0,
            conflict_type="staffing_shortage",
            reason="Zero workers available for active inbound orders.",
            affected_orders=[j.booking_id for j in jobs],
        )

    # Check worker qualifications before building CP-SAT model
    for job in jobs:
        if not job.already_unloaded:
            q_unl = sum(1 for w in workers if job.unload_skill in w.qualifications)
            if q_unl == 0:
                return ScheduleResult(
                    feasible=False,
                    verified=True,
                    solver_status="INFEASIBLE",
                    headcount=headcount,
                    conflict_type="qualification_conflict",
                    reason=f"No qualified worker available for {job.unload_skill} unloading ({job.booking_id}).",
                    affected_orders=[job.booking_id],
                )
        if job.remaining_post_min > 0:
            q_post = sum(1 for w in workers if "checking" in w.qualifications)
            if q_post == 0:
                return ScheduleResult(
                    feasible=False,
                    verified=True,
                    solver_status="INFEASIBLE",
                    headcount=headcount,
                    conflict_type="qualification_conflict",
                    reason=f"No qualified worker available for checking/put-away ({job.booking_id}).",
                    affected_orders=[job.booking_id],
                )

    # Fast exact serial single-bay lower bound proof (avoids unnecessary solver timeout on obviously impossible bay loads)
    unload_jobs = [j for j in jobs if not j.already_unloaded]
    if unload_jobs:
        min_earliest = min(j.earliest_min for j in unload_jobs)
        max_unload_deadline = max(j.deadline_min for j in unload_jobs)
        min_serial_bay = sum(
            duration_minutes_for(
                j.remaining_setup_min,
                j.remaining_unload_min,
                min(headcount, sum(1 for w in workers if j.unload_skill in w.qualifications)),
                alpha,
            )
            for j in unload_jobs
        ) + max(0, len(unload_jobs) - 1) * buffer_minutes
        if min_earliest + min_serial_bay > max_unload_deadline:
            return ScheduleResult(
                feasible=False,
                verified=True,
                solver_status="INFEASIBLE",
                headcount=headcount,
                conflict_type="staffing_shortage",
                reason=f"Serial single-bay minimum duration ({min_serial_bay}m) exceeds deadline window ({max_unload_deadline - min_earliest}m) with {headcount} worker(s).",
                affected_orders=[j.booking_id for j in unload_jobs],
            )

    max_deadline = max(j.deadline_min for j in jobs)
    horizon = max(horizon_minutes or shift_minutes, max_deadline + buffer_minutes + 60)

    model = cp_model.CpModel()
    bay_intervals = []
    cum_intervals = []
    cum_demands = []

    # Add fixed break/unavailability blocks as cumulative demand on the worker pool
    for w in workers:
        if w.available_start_min > 0:
            iv = model.new_fixed_size_interval_var(0, w.available_start_min, f"pre_{w.worker_id}")
            cum_intervals.append(iv)
            cum_demands.append(1)
        if w.available_end_min < horizon:
            iv = model.new_fixed_size_interval_var(
                w.available_end_min, horizon - w.available_end_min, f"post_{w.worker_id}"
            )
            cum_intervals.append(iv)
            cum_demands.append(1)
        for idx, (bs, be) in enumerate(w.breaks):
            if be > bs:
                iv = model.new_fixed_size_interval_var(bs, be - bs, f"brk_{w.worker_id}_{idx}")
                cum_intervals.append(iv)
                cum_demands.append(1)

    job_vars: dict[str, dict[str, Any]] = {}
    end_terms = []
    # Stable tie-break ordering
    ordered_jobs = sorted(jobs, key=lambda j: (not j.in_bay_locked, not j.urgent, j.earliest_min, j.submitted_order, j.booking_id))

    for job in ordered_jobs:
        jinfo: dict[str, Any] = {"job": job}
        grid = GRID_MINUTES if (snap_to_grid and not job.in_bay_locked) else 1
        earliest = _round_up_grid(job.earliest_min, grid) if (snap_to_grid and not job.in_bay_locked) else job.earliest_min

        if not job.already_unloaded:
            q_unl = sum(1 for w in workers if job.unload_skill in w.qualifications)
            max_w = min(headcount, q_unl)
            # Choose discrete crew size options from 1..max_w
            w_choices = list(range(1, max_w + 1))
            u_start = model.new_int_var(earliest, max(earliest, job.deadline_min), f"us_{job.booking_id}")
            u_end = model.new_int_var(earliest, horizon, f"ue_{job.booking_id}")
            b_end = model.new_int_var(earliest, horizon + buffer_minutes, f"be_{job.booking_id}")

            mode_lits = []
            for w_cnt in w_choices:
                dur = duration_minutes_for(job.remaining_setup_min, job.remaining_unload_min, w_cnt, alpha)
                lit = model.new_bool_var(f"um_{job.booking_id}_{w_cnt}")
                mode_lits.append((w_cnt, dur, lit))
                iv_work = model.new_optional_interval_var(u_start, dur, u_end, lit, f"uiv_{job.booking_id}_{w_cnt}")
                iv_bay = model.new_optional_interval_var(
                    u_start, dur + buffer_minutes, b_end, lit, f"biv_{job.booking_id}_{w_cnt}"
                )
                bay_intervals.append(iv_bay)
                cum_intervals.append(iv_work)
                cum_demands.append(w_cnt)
            model.add_exactly_one([m[2] for m in mode_lits])
            model.add(u_end <= job.deadline_min)
            weight = (3 if job.urgent else 2) if job.vehicle_type == "lorry" else 1
            end_terms.append(u_end * weight)
            jinfo.update(u_start=u_start, u_end=u_end, b_end=b_end, u_modes=mode_lits)
            post_earliest = u_end
        else:
            post_earliest = earliest

        if job.remaining_post_min > 0:
            q_post = sum(1 for w in workers if "checking" in w.qualifications)
            max_pw = min(headcount, q_post)
            # Post-unload can use 1..min(4, max_pw) workers (typically 2 in overlap)
            pw_choices = sorted({1, min(2, max_pw), min(4, max_pw), max_pw})
            p_start = model.new_int_var(earliest, max(earliest, job.deadline_min), f"ps_{job.booking_id}")
            p_end = model.new_int_var(earliest, max(earliest, job.deadline_min), f"pe_{job.booking_id}")
            model.add(p_start >= post_earliest)

            p_modes = []
            for pw in pw_choices:
                pdur = duration_minutes_for(0.0, job.remaining_post_min, pw, alpha)
                lit = model.new_bool_var(f"pm_{job.booking_id}_{pw}")
                p_modes.append((pw, pdur, lit))
                iv_post = model.new_optional_interval_var(p_start, pdur, p_end, lit, f"piv_{job.booking_id}_{pw}")
                cum_intervals.append(iv_post)
                cum_demands.append(pw)
            model.add_exactly_one([m[2] for m in p_modes])
            model.add(p_end <= job.deadline_min)
            end_terms.append(p_end * (2 if job.urgent else 1))
            jinfo.update(p_start=p_start, p_end=p_end, p_modes=p_modes)

        job_vars[job.booking_id] = jinfo

    if bay_intervals:
        model.add_no_overlap(bay_intervals)
    if cum_intervals:
        model.add_cumulative(cum_intervals, cum_demands, headcount)
    if end_terms and not feasibility_only:
        model.minimize(sum(end_terms))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(time_budget_s)
    solver.parameters.random_seed = int(seed)
    solver.parameters.num_search_workers = 1  # deterministic single-thread tie-break
    status = solver.solve(model)
    status_name = solver.status_name(status)

    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raw_tasks: list[tuple[str, str, int, int, int, str]] = []
        buffers: list[PlannedInterval] = []
        outcomes: dict[str, dict[str, Any]] = {}
        min_slack = 10**9

        for bid, jinfo in job_vars.items():
            job: ShiftJob = jinfo["job"]
            out: dict[str, Any] = {"booking_id": bid, "vehicle_type": job.vehicle_type, "deadline_min": job.deadline_min}
            if "u_modes" in jinfo:
                us = int(solver.value(jinfo["u_start"]))
                ue = int(solver.value(jinfo["u_end"]))
                be = int(solver.value(jinfo["b_end"]))
                uw = next(w_cnt for w_cnt, _, lit in jinfo["u_modes"] if solver.value(lit) == 1)
                raw_tasks.append((bid, "unloading", us, ue, uw, job.unload_skill))
                if buffer_minutes > 0:
                    buffers.append(PlannedInterval(bid, "buffer", ue, be, (), bay_id="D1"))
                out.update(unload_start_min=us, expected_unload_finish_min=ue, bay_release_min=be, unload_workers=uw)
                if job.vehicle_type == "lorry":
                    slack = job.deadline_min - ue
                    out["slack_min"] = slack
                    min_slack = min(min_slack, slack)
            if "p_modes" in jinfo:
                ps = int(solver.value(jinfo["p_start"]))
                pe = int(solver.value(jinfo["p_end"]))
                pw = next(w_cnt for w_cnt, _, lit in jinfo["p_modes"] if solver.value(lit) == 1)
                raw_tasks.append((bid, "post_unload", ps, pe, pw, "checking"))
                slack = job.deadline_min - pe
                out.update(post_start_min=ps, stock_visible_min=pe, post_workers=pw, slack_min=slack)
                min_slack = min(min_slack, slack)
            outcomes[bid] = out

        assigned = _assign_concrete_workers(raw_tasks, workers)
        if assigned is None:
            return ScheduleResult(
                feasible=False,
                verified=False,
                solver_status="WORKER_MAPPING_FAILED",
                headcount=headcount,
                conflict_type="qualification_conflict",
                reason="Cumulative worker count feasible, but concrete skill/break worker mapping failed.",
                affected_orders=[j.booking_id for j in jobs],
            )
        planned = [
            PlannedInterval(
                booking_id=bid,
                stage=stage,
                start_min=s,
                end_min=e,
                worker_ids=wids,
                bay_id="D1" if stage == "unloading" else None,
            )
            for bid, stage, s, e, wids in assigned
        ] + buffers
        planned.sort(key=lambda iv: (iv.start_min, iv.end_min, iv.booking_id, iv.stage))

        ok, msg = _independent_verify(jobs, workers, planned, shift_minutes=shift_minutes, buffer_minutes=buffer_minutes)
        if not ok:
            return ScheduleResult(
                feasible=False,
                verified=False,
                solver_status="VERIFICATION_FAILED",
                headcount=headcount,
                conflict_type="solver_timeout",
                reason=f"Independent schedule verification failed: {msg}",
                affected_orders=[j.booking_id for j in jobs],
            )

        return ScheduleResult(
            feasible=True,
            verified=True,
            solver_status=status_name,
            headcount=headcount,
            reason=f"Feasible verified schedule with {headcount} worker(s).",
            intervals=planned,
            order_outcomes=outcomes,
            min_slack_min=None if min_slack == 10**9 else min_slack,
        )

    if status == cp_model.INFEASIBLE:
        return ScheduleResult(
            feasible=False,
            verified=True,
            solver_status=status_name,
            headcount=headcount,
            conflict_type="staffing_shortage",
            reason=f"No feasible schedule meets all deadlines with {headcount} worker(s).",
            affected_orders=[j.booking_id for j in jobs],
        )

    # UNKNOWN / timeout: NEVER claim proven infeasibility or advertise unverified capacity!
    return ScheduleResult(
        feasible=False,
        verified=False,
        solver_status=status_name,
        headcount=headcount,
        conflict_type="solver_timeout",
        reason=f"CP-SAT solver did not prove feasibility within {time_budget_s}s ({status_name}); result unverified.",
        affected_orders=[j.booking_id for j in jobs],
    )


def find_minimum_feasible_staff(
    jobs: list[ShiftJob],
    *,
    proposed_count: int,
    min_count: int,
    max_count: int,
    shift_minutes: int = 600,
    horizon_minutes: int | None = None,
    pinned_override: int | None = None,
    buffer_minutes: int = DEFAULT_BUFFER_MINUTES,
    alpha: float = DEFAULT_ALPHA,
    time_budget_s: float = 1.0,
) -> dict[str, Any]:
    """Smallest-feasible-increase safeguard powered by OR-Tools CP-SAT.

    - Respects `pinned_override` even when a larger crew would fit.
    - Keeps `proposed_count` when feasible.
    - Otherwise searches `proposed_count + 1 .. max_count` in ascending order for the smallest proven feasible crew.
    - Distinguishes bay conflicts (still infeasible at `max_count` / 10 workers) from staffing shortages and timeouts.
    """
    if pinned_override is not None:
        res = solve_shift_schedule(
            jobs,
            pinned_override,
            shift_minutes=shift_minutes,
            horizon_minutes=horizon_minutes,
            buffer_minutes=buffer_minutes,
            alpha=alpha,
            time_budget_s=time_budget_s,
        )
        return {
            "proposed_count": proposed_count,
            "applied_count": pinned_override,
            "override_applied": True,
            "intervened": False,
            "added_workers": 0,
            "extra_staff_hours": 0.0,
            "feasible": res.feasible,
            "verified": res.verified,
            "solver_status": res.solver_status,
            "conflict_type": res.conflict_type,
            "reason": (
                f"Manager override ({pinned_override}) feasible."
                if res.feasible
                else f"Manager override ({pinned_override}) held; risk flagged: {res.reason}"
            ),
            "lower_count_failures": [],
            "affected_orders": res.affected_orders,
            "schedule": res,
        }

    start_n = max(min_count, min(proposed_count, max_count))
    failures: list[dict[str, Any]] = []

    for n in range(start_n, max_count + 1):
        res = solve_shift_schedule(
            jobs,
            n,
            shift_minutes=shift_minutes,
            horizon_minutes=horizon_minutes,
            buffer_minutes=buffer_minutes,
            alpha=alpha,
            time_budget_s=time_budget_s,
        )
        if not res.verified and res.conflict_type == "solver_timeout":
            return {
                "proposed_count": proposed_count,
                "applied_count": start_n,
                "override_applied": False,
                "intervened": False,
                "added_workers": 0,
                "extra_staff_hours": 0.0,
                "feasible": False,
                "verified": False,
                "solver_status": res.solver_status,
                "conflict_type": "solver_timeout",
                "reason": res.reason,
                "lower_count_failures": failures,
                "affected_orders": res.affected_orders,
                "schedule": res,
            }
        if res.feasible:
            added = max(0, n - proposed_count)
            return {
                "proposed_count": proposed_count,
                "applied_count": n,
                "override_applied": False,
                "intervened": n > proposed_count,
                "added_workers": added,
                "extra_staff_hours": round(added * (shift_minutes / 60.0), 2),
                "feasible": True,
                "verified": True,
                "solver_status": res.solver_status,
                "conflict_type": None,
                "reason": (
                    f"Kept recommended count ({n})."
                    if n <= proposed_count
                    else f"Safeguard increased staff from {proposed_count} to {n} to protect confirmed commitments."
                ),
                "lower_count_failures": failures,
                "affected_orders": [],
                "schedule": res,
            }
        failures.append({"headcount": n, "status": res.solver_status, "reason": res.reason})

    # No count in start_n..max_count worked -> check if even max_workers=10 fails (proves bay-time conflict!)
    probe_max = max(10, max_count)
    bay_probe = solve_shift_schedule(
        jobs,
        probe_max,
        shift_minutes=shift_minutes,
        horizon_minutes=horizon_minutes,
        buffer_minutes=buffer_minutes,
        alpha=alpha,
        time_budget_s=time_budget_s,
    )
    if not bay_probe.verified:
        conflict_type = "solver_timeout"
        msg = bay_probe.reason
    elif not bay_probe.feasible:
        conflict_type = "bay_conflict"
        msg = (
            f"Single-bay time conflict: even {probe_max} workers cannot finish all jobs on one bay before deadlines. "
            "Preserve commitments and propose rescheduling alternatives for unarrived orders."
        )
    else:
        conflict_type = "staffing_shortage"
        msg = (
            f"Roster cap ({max_count}) is insufficient; at least {probe_max} workers or fewer concurrent orders required."
        )

    return {
        "proposed_count": proposed_count,
        "applied_count": max_count,
        "override_applied": False,
        "intervened": max_count > proposed_count,
        "added_workers": max(0, max_count - proposed_count),
        "extra_staff_hours": round(max(0, max_count - proposed_count) * (shift_minutes / 60.0), 2),
        "feasible": False,
        "verified": bay_probe.verified,
        "solver_status": bay_probe.solver_status,
        "conflict_type": conflict_type,
        "reason": msg,
        "lower_count_failures": failures,
        "affected_orders": [j.booking_id for j in jobs],
        "schedule": bay_probe,
    }


@dataclass
class ActiveStageState:
    """Tracks live elapsed progress on an active job for exact mid-shift crew reallocation."""
    booking_id: str
    stage: str  # "unloading" | "post_unload"
    bay_id: str | None
    start_min: int
    last_event_min: int
    remaining_setup_min: float
    remaining_work_4w: float
    worker_ids: tuple[str, ...]
    intervals: list[PlannedInterval] = field(default_factory=list)
    processed_triggers: set[tuple[int, str, tuple[str, ...]]] = field(default_factory=set)

    def advance_and_reassign(
        self,
        event_min: int,
        new_worker_ids: tuple[str, ...],
        *,
        trigger_code: str,
        alpha: float = DEFAULT_ALPHA,
    ) -> dict[str, Any]:
        """Advance work strictly at the previous rate up to `event_min`, then switch to `new_worker_ids`.

        Idempotent on replay of the same `(event_min, trigger_code, new_worker_ids)`: never double-deducts
        progress or grants the faster new crew rate retroactively to elapsed minutes.
        """
        key = (int(event_min), trigger_code, tuple(new_worker_ids))
        if key in self.processed_triggers:
            est_rem = duration_minutes_for(self.remaining_setup_min, self.remaining_work_4w, len(self.worker_ids), alpha)
            return {
                "idempotent_replay": True,
                "booking_id": self.booking_id,
                "event_min": event_min,
                "worker_ids": list(self.worker_ids),
                "remaining_work_4w": round(self.remaining_work_4w, 4),
                "estimated_finish_min": self.last_event_min + est_rem,
            }
        if event_min < self.last_event_min:
            raise ValueError(f"Cannot rewind event time {event_min} before {self.last_event_min}")

        elapsed = event_min - self.last_event_min
        if elapsed > 0 and self.worker_ids:
            # Close previous interval with exact prior crew IDs
            self.intervals.append(
                PlannedInterval(
                    booking_id=self.booking_id,
                    stage=self.stage,
                    start_min=self.last_event_min,
                    end_min=event_min,
                    worker_ids=tuple(self.worker_ids),
                    bay_id=self.bay_id,
                    trigger_code=trigger_code,
                )
            )
            rem_elapsed = float(elapsed)
            if self.remaining_setup_min > 0:
                used_setup = min(self.remaining_setup_min, rem_elapsed)
                self.remaining_setup_min -= used_setup
                rem_elapsed -= used_setup
            if rem_elapsed > 0 and self.remaining_work_4w > 0:
                rate = (len(self.worker_ids) / 4.0) ** alpha
                self.remaining_work_4w = max(0.0, self.remaining_work_4w - rem_elapsed * rate)

        self.last_event_min = event_min
        self.worker_ids = tuple(new_worker_ids)
        self.processed_triggers.add(key)

        est_rem = (
            duration_minutes_for(self.remaining_setup_min, self.remaining_work_4w, len(self.worker_ids), alpha)
            if self.worker_ids
            else 0
        )
        return {
            "idempotent_replay": False,
            "booking_id": self.booking_id,
            "event_min": event_min,
            "worker_ids": list(self.worker_ids),
            "remaining_work_4w": round(self.remaining_work_4w, 4),
            "estimated_finish_min": event_min + est_rem,
        }


def make_outlook_feasibility_callback(
    *,
    max_headcount: int = 10,
    alpha: float = DEFAULT_ALPHA,
):
    """Build a CP-SAT `feasibility_fn` adapter directly compatible with Stage 2 `build_seven_day_outlook`."""
    def check(day: date, cap: int, total_fixed: float, total_work: float, shift_minutes: int) -> dict[str, Any]:
        if total_fixed + total_work <= 0:
            return {"workers_needed": 0, "bay_conflict": False, "mode": "cp_sat_verified"}
        # Represent day's aggregate workload as clean ShiftJob(s) on the single bay
        n_jobs = max(1, int(round((total_fixed + total_work) / 240.0)))
        per_fixed = total_fixed / n_jobs
        per_work = total_work / n_jobs
        jobs = [
            ShiftJob(
                booking_id=f"OUTLOOK-{day.isoformat()}-{i}",
                vehicle_type="container",
                vehicle_format="40ft",
                cargo_type="loose",
                earliest_min=0,
                deadline_min=shift_minutes,
                remaining_setup_min=per_fixed,
                remaining_unload_min=per_work * 0.72,
                remaining_post_min=per_work * 0.28,
            )
            for i in range(n_jobs)
        ]
        res = find_minimum_feasible_staff(
            jobs,
            proposed_count=MINIMUM,
            min_count=MINIMUM,
            max_count=max(max_headcount, cap),
            shift_minutes=shift_minutes,
            alpha=alpha,
            time_budget_s=0.5,
        )
        return {
            "workers_needed": int(res["applied_count"]) if res["feasible"] else max(max_headcount, cap),
            "bay_conflict": res["conflict_type"] == "bay_conflict",
            "mode": "cp_sat_verified" if res["verified"] else "cp_sat_unverified",
        }

    return check
