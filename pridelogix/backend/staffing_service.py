"""Shared automatic staffing decision service: verified PPO+ adapter + CP-SAT safeguard.

Validates transferred PPO+ checkpoints and formal monthly issues, falls back honestly to the
booking estimate when unavailable, applies the smallest-feasible-increase CP-SAT safeguard while
respecting manager overrides, and enforces two-tier reserve pricing (1.25x for 1-2, 2.0x for >=3).
"""
from __future__ import annotations

from contextlib import closing
from datetime import date, datetime
import os
from pathlib import Path
from typing import Any

from pridelogix.backend.crew_scheduler import ShiftJob, find_minimum_feasible_staff
from pridelogix.backend.database import connect, digest
from pridelogix.backend.history.runtime import get_state
from pridelogix.backend.history.schema import LOCAL_TZ
from pridelogix.backend.paths import models_registry_dir, ppo_bundle_dir
from pridelogix.inbound import target_crew
from pridelogix.pilot import MINIMUM, reserve_rate, staffing_range, weighted_hours


def resolve_active_model_config(db_path: Path | None = None) -> dict[str, Any]:
    """Resolve the active DRL model bundle directory and selector (env override > DB hot-plug > built-in)."""
    env_run = os.environ.get("PRIDELOGIX_PPO_RUN")
    env_sel = os.environ.get("PRIDELOGIX_MODEL_SELECTOR") or None
    if env_run:
        return {
            "source": "env",
            "bundle_id": "env",
            "bundle_dir": Path(env_run).resolve(),
            "selector": env_sel,
        }

    if db_path is not None and Path(db_path).is_file():
        try:
            with closing(connect(db_path, readonly=True)) as conn:
                cfg = get_state(conn, "active_model", None)
            if isinstance(cfg, dict) and cfg.get("bundle_id") and cfg["bundle_id"] != "builtin":
                bid = str(cfg["bundle_id"])
                cand_dir = (models_registry_dir(Path(db_path).resolve().parent) / bid).resolve()
                if cand_dir.is_dir() and (cand_dir / "manifest.json").is_file():
                    return {
                        "source": "custom",
                        "bundle_id": bid,
                        "bundle_dir": cand_dir,
                        "selector": cfg.get("selector") or None,
                    }
            elif isinstance(cfg, dict) and cfg.get("bundle_id") == "builtin":
                return {
                    "source": "builtin",
                    "bundle_id": "builtin",
                    "bundle_dir": ppo_bundle_dir(),
                    "selector": cfg.get("selector") or None,
                }
        except Exception:
            pass

    return {
        "source": "builtin",
        "bundle_id": "builtin",
        "bundle_dir": ppo_bundle_dir(),
        "selector": None,
    }


def load_verified_transferred_ppo(
    run_dir: Path | None = None,
    *,
    db_path: Path | None = None,
    selector: str | None = None,
) -> dict[str, Any]:
    """Verify and load the active hot-plugged or built-in DRL staffing policy bundle."""
    from model.staffing.policy import load_policy_bundle

    if run_dir is not None:
        target = Path(run_dir).resolve()
        source = "explicit"
        bundle_id = target.name
        eff_selector = selector
    else:
        resolved = resolve_active_model_config(db_path)
        target = resolved["bundle_dir"]
        source = resolved["source"]
        bundle_id = resolved["bundle_id"]
        eff_selector = selector or resolved["selector"]

    try:
        loaded = load_policy_bundle(target, selector=eff_selector)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid DRL policy bundle at {target}: {exc}") from exc

    return {
        **loaded,
        "source": source,
        "bundle_id": bundle_id,
    }


def evaluate_staffing_decision(
    *,
    day: date,
    phase: str,
    cap: int,
    jobs: list[ShiftJob],
    attending: int | None = None,
    offered: int = 0,
    reserve_pool: int = 0,
    pinned_override: int | None = None,
    override_reason: str = "",
    raw_model_recommendation: int | None = None,
    policy_source: str = "booking-only",
    policy_detail: str = "",
    forecast_id: str | None = None,
    decision_time: datetime | None = None,
    roster_version: int = 0,
    shift_minutes: int | None = None,
    horizon_minutes: int | None = None,
    alpha: float = 0.65,
) -> dict[str, Any]:
    """Pure shared staffing service enforcing legal bounds, CP-SAT commitment safeguard, and overrides."""
    if phase not in ("COMMIT", "REVISE"):
        raise ValueError(f"Invalid staffing phase: {phase!r}")
    now_myt = (decision_time or datetime.now(LOCAL_TZ)).astimezone(LOCAL_TZ)
    eff_shift = shift_minutes if shift_minutes is not None else (480 if day.weekday() == 5 else 600)

    low, high, shortage = staffing_range(cap, attending, offered, reserve_pool)

    # Booking estimate baseline within legal bounds
    tot_fixed = sum(j.remaining_setup_min for j in jobs)
    tot_work = sum(j.remaining_unload_min + j.remaining_post_min for j in jobs)
    raw_booking_total = target_crew(max(1, cap), eff_shift, tot_fixed, tot_work, alpha=alpha) if (tot_fixed + tot_work) > 0 else MINIMUM
    if phase == "COMMIT":
        booking_action = max(low, min(high, raw_booking_total)) if cap > 0 else 0
    else:
        booking_action = max(low, min(high, raw_booking_total - (attending or 0)))

    if raw_model_recommendation is None or not (low <= raw_model_recommendation <= high):
        raw_action = booking_action
        used_source = "booking-only"
        used_detail = policy_detail or "Using booking estimate within legal bounds."
    else:
        raw_action = int(raw_model_recommendation)
        used_source = policy_source
        used_detail = policy_detail or f"Valid {policy_source} recommendation within legal bounds [{low}, {high}]."

    base_present = 0 if phase == "COMMIT" else (attending or 0)
    proposed_total = base_present + raw_action
    min_total = base_present + low
    max_total = base_present + high
    pinned_total = (base_present + pinned_override) if pinned_override is not None else None

    safeguard = find_minimum_feasible_staff(
        jobs,
        proposed_count=proposed_total,
        min_count=min_total,
        max_count=max_total,
        shift_minutes=eff_shift,
        horizon_minutes=horizon_minutes,
        pinned_override=pinned_total,
        alpha=alpha,
    )

    applied_total = int(safeguard["applied_count"])
    applied_action = max(0, applied_total - base_present)

    regular_used = applied_total if phase == "COMMIT" else base_present
    reserves_called = 0 if phase == "COMMIT" else applied_action
    shift_h = eff_shift / 60.0
    physical_hours = round(shift_h * applied_total, 2)
    w_hours = round(weighted_hours(shift_h, regular_used, reserves_called), 2)

    binding = []
    if cap < MINIMUM:
        binding.append("cap_below_minimum")
    if shortage:
        binding.append("shortage_below_two_workers")
    if pinned_override is not None:
        binding.append("manager_override")
    if safeguard["intervened"]:
        binding.append("commitment_safeguard")
    if safeguard["conflict_type"]:
        binding.append(safeguard["conflict_type"])
    if phase == "REVISE" and reserve_pool == 0:
        binding.append("unbooked_reserve_pool")

    payload_for_digest = {
        "day": day.isoformat(),
        "phase": phase,
        "cap": cap,
        "low": low,
        "high": high,
        "attending": attending,
        "offered": offered,
        "reserve_pool": reserve_pool,
        "jobs": [j.booking_id for j in jobs],
        "forecast_id": forecast_id,
        "roster_version": roster_version,
    }

    return {
        "service_day": day.isoformat(),
        "phase": phase,
        "decision_time": now_myt.isoformat(),
        "roster_version": roster_version,
        "cap": cap,
        "legal_range": {"min": low, "max": high, "shortage": shortage},
        "source": used_source,
        "detail": used_detail,
        "raw_recommendation": raw_action,
        "applied_action": applied_action,
        "applied_total_workers": applied_total,
        "regular_workers": regular_used,
        "reserves_called": reserves_called,
        "reserve_rate_multiplier": reserve_rate(reserves_called) if reserves_called > 0 else 1.0,
        "physical_staff_hours": physical_hours,
        "weighted_staff_hours": w_hours,
        "override": {
            "active": pinned_override is not None,
            "value": pinned_override,
            "reason": override_reason,
        },
        "safeguard": {
            "intervened": bool(safeguard["intervened"]),
            "added_workers": int(safeguard["added_workers"]),
            "extra_staff_hours": float(safeguard["extra_staff_hours"]),
            "feasible": bool(safeguard["feasible"]),
            "verified": bool(safeguard["verified"]),
            "solver_status": safeguard["solver_status"],
            "conflict_type": safeguard["conflict_type"],
            "reason": safeguard["reason"],
            "lower_count_failures": safeguard["lower_count_failures"],
            "affected_orders": safeguard["affected_orders"],
        },
        "binding_constraints": binding,
        "forecast_id": forecast_id,
        "input_digest": digest(payload_for_digest),
        "schedule": safeguard["schedule"],
    }
