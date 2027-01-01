"""Expanded XMUM DRL coursework training, multi-seed evaluation, delay-stress, and CP-SAT safeguard study.

Library-first design (`AGENTS.md`):
- Reuses `model.staffing.env.InboundStaffingEnv` (exact 43-feature `v4.two-phase.1` contract matching `Pridelogix-App`)
- Reuses `model.staffing.agents` (`sb3-contrib` MaskablePPO & SB3-backed MaskableDoubleDQN)
- Reuses `model.staffing.forecasting` (CatBoost multi-world panel) + `model.forecasting.models` (Conformal P90 backtest)
- Reuses `model.staffing.simulation.crew_scheduler.find_minimum_feasible_staff` (OR-Tools CP-SAT safeguard)
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from copy import copy
from datetime import date, datetime, timezone
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
from statistics import mean, median, stdev
import time
from typing import Any

import numpy as np
import pandas as pd
import torch
from gymnasium.utils.env_checker import check_env

from model.forecasting.models import run_backtest as run_conformal_backtest, verify_backtest
from model.staffing.agents import load_agent_policy, save_agent, train_maskable_dqn, train_maskable_ppo
from model.staffing.baselines import LEARNERS, RULES, choose as choose_baseline
from model.staffing.config import CONTRACT, DATA, F, ROOT, T, W, digest, hours, read, save, sha
from model.staffing.data.projection import Ledger
from model.staffing.env import InboundStaffingEnv, OBS_NAMES, SCALES, rank
from model.staffing.evaluation.audit import audit, metrics as audit_metrics
from model.staffing.evaluation.protocol import contract as v4_contract
from model.staffing.evaluation.study import closure_inputs
from model.staffing.forecasting.models import metrics as forecast_metrics, predict, train_panels
from model.staffing.forecasting.panel import panel
from model.staffing.simulation.world import World
from model.staffing.simulation.crew_scheduler import ShiftJob, find_minimum_feasible_staff
from pridelogix.history.schema import file_sha256
from model.staffing.coursework.reference import load_frozen_reference

from .worlds import load_coursework_world

PACKAGES = ("numpy", "pandas", "scikit-learn", "catboost", "gymnasium", "stable-baselines3", "sb3-contrib", "torch", "ortools")


def _build_shift_jobs_from_v4_sim(sim, shift_minutes: int) -> list[ShiftJob]:
    jobs: list[ShiftJob] = []
    for key, j in sim.open.items():
        if j.reveal > sim.now:
            continue
        f_rem, w_rem = j.public_remaining()
        if j.request.vehicle == "lorry":
            jobs.append(ShiftJob(
                booking_id=str(key),
                vehicle_type="lorry",
                vehicle_format=j.request.size,
                cargo_type=j.request.cargo,
                earliest_min=0,
                deadline_min=shift_minutes,
                remaining_setup_min=f_rem,
                remaining_unload_min=w_rem,
                remaining_post_min=0.0,
                already_unloaded=j.unloaded is not None,
                in_bay_locked=(sim.active == key),
            ))
        else:
            unl_rem = 0.0 if j.unloaded is not None else w_rem * 0.72
            post_rem = w_rem if j.unloaded is not None else w_rem * 0.28
            due_soon = (j.deadline - sim.now) <= 1440 if j.deadline else False
            jobs.append(ShiftJob(
                booking_id=str(key),
                vehicle_type="container",
                vehicle_format=j.request.size,
                cargo_type=j.request.cargo,
                earliest_min=0,
                deadline_min=shift_minutes if due_soon else shift_minutes * 2,
                remaining_setup_min=0.0 if j.unloaded is not None else f_rem,
                remaining_unload_min=unl_rem,
                remaining_post_min=post_rem,
                already_unloaded=j.unloaded is not None,
                in_bay_locked=(sim.active == key),
            ))
    return jobs


def rollout_v4(
    w: World,
    k: float,
    enabled: bool,
    policy: Any,
    *,
    safeguard: bool = False,
    trace: bool = False,
) -> tuple[InboundStaffingEnv, dict[str, int]]:
    """Run one deterministic episode on InboundStaffingEnv with optional OR-Tools CP-SAT safeguard."""
    env = InboundStaffingEnv([w], k, enabled, trace)
    obs, _ = env.reset(seed=0)
    rng = np.random.default_rng([w.seed, 8653])
    sg_stats = {"interventions": 0, "added_workers": 0}
    while True:
        mask = env.valid_action_mask()
        act = choose_baseline(policy, env, rng) if isinstance(policy, str) else int(policy(obs, mask))
        if not env.action_space.contains(act) or act > env.limit:
            raise ValueError(f"Illegal policy action {act} > limit {env.limit}")

        if safeguard and act < env.limit:
            day = env.world.days[env.i]
            op, cl = hours(day, env.world.cfg)
            shift_jobs = _build_shift_jobs_from_v4_sim(env.sim, cl - op)
            if shift_jobs:
                base_present = env.regular if env.phase else 0
                sg = find_minimum_feasible_staff(
                    shift_jobs,
                    proposed_count=base_present + act,
                    min_count=base_present,
                    max_count=base_present + env.limit,
                    shift_minutes=cl - op,
                    time_budget_s=0.15,
                    alpha=env.world.cfg.alpha,
                )
                if sg["verified"] and sg["feasible"] and sg["intervened"]:
                    bumped = min(env.limit, max(act, int(sg["applied_count"]) - base_present))
                    if bumped > act:
                        sg_stats["interventions"] += 1
                        sg_stats["added_workers"] += bumped - act
                        act = bumped

        obs, _, done, _, _ = env.step(act)
        if done:
            return env, sg_stats


def _prepare_train_val_and_forecaster(dataset_dir: Path, quick: bool = False):
    catalog = read(dataset_dir / "bundle.json")
    splits = catalog["config"]["splits"]
    train_specs = [("training_normal", s) for s in splits["training_normal"]] + [
        ("training_delay", s) for s in splits["training_delay"]
    ]
    val_specs = [("validation_normal", s) for s in splits["validation_normal"]] + [
        ("validation_delay", s) for s in splits["validation_delay"]
    ]
    if quick:
        train_specs = train_specs[:2] + [train_specs[-1]]
        val_specs = [val_specs[0], val_specs[-1]]

    tables: dict[tuple[str, int], dict] = {}
    panels: dict[tuple[str, int], pd.DataFrame] = {}
    for split, sd in (*train_specs, *val_specs):
        t = load_coursework_world(dataset_dir, split, sd)
        tables[split, sd] = t
        panels[split, sd] = panel(Ledger(t), sd)

    # Fit CatBoost monthly forecaster strictly on training worlds only (zero validation/test leakage)
    fc_models = train_panels([panels[sp, sd] for sp, sd in train_specs])

    train_worlds: list[World] = []
    val_worlds: list[World] = []
    for sp, sd in train_specs:
        issues, _ = predict(panels[sp, sd], fc_models)
        train_worlds.append(World(tables[sp, sd], issues, sd, sp))
    for sp, sd in val_specs:
        issues, _ = predict(panels[sp, sd], fc_models)
        val_worlds.append(World(tables[sp, sd], issues, sd, sp))
    return train_worlds, val_worlds, fc_models, catalog


_WORKER_CTX: tuple[list[World], list[World], float, int, int, str] | None = None


def _init_worker(train_worlds: list[World], val_worlds: list[World], k_val: float, steps: int, curve_every: int, out_str: str) -> None:
    global _WORKER_CTX
    torch.set_num_threads(1)
    _WORKER_CTX = (train_worlds, val_worlds, k_val, steps, curve_every, out_str)


def _train_worker(args: tuple[str, bool, int]) -> dict[str, Any]:
    algo, enabled, seed = args
    assert _WORKER_CTX is not None
    train_worlds, val_worlds, k_val, steps, curve_every, out_str = _WORKER_CTX
    torch.set_num_threads(1)
    t0 = time.perf_counter()
    out = Path(out_str)
    tag = f"{algo}-{'on' if enabled else 'off'}-{seed}"
    ckpt_path = out / "checkpoints" / f"{tag}.zip"

    env = InboundStaffingEnv(train_worlds, k_val, enabled)
    check_env(env, skip_render_check=True)
    trainer = train_maskable_ppo if algo == "ppo" else train_maskable_dqn
    model, curve = trainer(
        env,
        seed=seed,
        total_timesteps=steps,
        gamma=1.0,
        tensorboard_log=out / "tensorboard" / tag,
        record_every_episodes=curve_every,
    )
    save_agent(model, ckpt_path)
    policy = load_agent_policy(algo, ckpt_path)

    val_rows = []
    for w in val_worlds:
        e, _ = rollout_v4(w, k_val, enabled, policy)
        val_rows.append(dict(
            world=w.seed,
            split=w.split,
            hard_violations=e.rejected,
            breaches=e.sim.breaches,
            C6=round(float(e.secondary), 4),
            staff_hours=round(float(e.actual), 2),
        ))

    result = dict(
        tag=tag,
        algorithm=algo,
        enabled=enabled,
        optimizer=seed,
        rank=list(rank(val_rows, seed)),
        validation=val_rows,
        sha256=sha(ckpt_path),
        file=ckpt_path.relative_to(out).as_posix(),
        transitions=int(model.num_timesteps),
        shifts=int(model.num_timesteps // 2),
        train_seconds=round(time.perf_counter() - t0, 1),
    )
    save(out / f"{tag}.json", dict(candidate=result, curve=curve))
    return result


def _score_rollout(w: World, k_val: float, enabled: bool, policy: Any, tag: dict[str, Any], *, safeguard: bool = False, keep_trace: bool = False):
    env, sg = rollout_v4(w, k_val, enabled, policy, safeguard=safeguard, trace=True)
    outcomes = audit(env)
    m = audit_metrics(env, outcomes)
    row = dict(tag, **m, sg_interventions=sg["interventions"], sg_added_workers=sg["added_workers"])
    return row, (env if keep_trace else None)


def _extract_week_replay(env: InboundStaffingEnv, tag: dict[str, Any], week_start: date) -> dict[str, Any]:
    """Capture a 7-day Monday..Saturday decision + state slice for business explainability."""
    from datetime import timedelta
    days_set = {(week_start + timedelta(days=i)).isoformat() for i in range(-2, 7)}
    decs = []
    for log in env.logs:
        if log["day"] in days_set and not log["drain"]:
            snap = log.get("snapshot") or {}
            decs.append({
                "day": log["day"],
                "phase": log["phase"],
                "cap": log["cap"],
                "action": log["action"],
                "committed": log["committed"],
                "attending": log["attending"],
                "absent": log["absent"],
                "offered": log["offered"],
                "called": log["called"],
                "final": log["final"],
                "breaches": log["breaches"],
                "staff_hours": log["staff_hours"],
                "weighted": log["weighted"],
                "today_containers": snap.get("today_containers", 0),
                "today_lorries": snap.get("today_lorries", 0),
                "delayed_containers": snap.get("delayed_containers", 0),
                "backlog_work": snap.get("backlog_work", 0),
                "due24": snap.get("due24", 0),
                "due48": snap.get("due48", 0),
                "overdue": snap.get("overdue", 0),
                "yard": snap.get("yard", 0),
                "outside": snap.get("outside", 0),
                "monthly_p50": snap.get("monthly_p50", 0),
                "busy": snap.get("busy", 0),
                "quiet": snap.get("quiet", 0),
            })
    return {"tag": tag, "week_start": week_start.isoformat(), "decisions": decs}


def run_coursework_study(
    dataset_dir: Path,
    out_dir: Path,
    *,
    importable_dir: Path | None = None,
    quick: bool = False,
    workers: int = 6,
) -> dict[str, Any]:
    t_start = time.perf_counter()
    torch.set_num_threads(1)
    ds = Path(dataset_dir).resolve(strict=True)
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=False)
    (out / "checkpoints").mkdir()

    app_bundle = load_frozen_reference()

    print("[study] Loading training & validation worlds and fitting causal CatBoost forecaster...", flush=True)
    train_worlds, val_worlds, fc_models, catalog = _prepare_train_val_and_forecaster(ds, quick=quick)
    tr_cfg = catalog["config"]["training"]
    splits = catalog["config"]["splits"]

    # Fit K strictly on training worlds only (median Fixed-4 C6 cost)
    fixed_train_costs = []
    for w in train_worlds:
        e, _ = rollout_v4(w, 1.0, False, "Fixed-4")
        fixed_train_costs.append(float(e.secondary))
    k_val = max(1.0, float(median(fixed_train_costs)))

    steps = int(tr_cfg["smoke_steps"] if quick else tr_cfg["full_steps"])
    seeds = [int(tr_cfg["seeds"][0])] if quick else [int(s) for s in tr_cfg["seeds"]]
    curve_every = 2 if quick else int(tr_cfg.get("curve_record_every_episodes", 10))

    protocol = dict(
        contract=v4_contract(),
        code={
            source.relative_to(ROOT).as_posix(): sha(source)
            for source in sorted([
                *(ROOT / "model").rglob("*.py"),
                *(ROOT / "pridelogix" / "history").glob("*.py"),
                ROOT / "pridelogix" / "inbound.py",
                ROOT / "pridelogix" / "pilot.py",
                *sorted((ROOT / "config").glob("*.toml")),
            ])
        },
        reference={"checkpoint_sha256": app_bundle["checkpoint_sha256"],
                   "protocol_sha256": app_bundle["protocol_sha256"], "K": app_bundle["K"]},
        coursework_version="drl-pridelogix.coursework.1",
        dataset=str(ds),
        input_digest=sha(ds / "bundle.json"),
        config=catalog["config"],
        quick=quick,
        workers=workers,
        seeds=seeds,
        steps=steps,
        training_world_count=len(train_worlds),
        training_worlds=[{"split": w.split, "seed": w.seed} for w in train_worlds],
        validation_worlds=[{"split": w.split, "seed": w.seed} for w in val_worlds],
        K=k_val,
        fixed_training_costs=fixed_train_costs,
        device="cpu",
        torch_threads=1,
        cores=os.cpu_count(),
        python=platform.python_version(),
        versions={p: version(p) for p in PACKAGES},
        warehouse=W.model_dump(mode="json"),
        train=T.model_dump(mode="json"),
        forecast=F.model_dump(),
        ranking=["hard_violations", "breaches", "C6", "staff_hours", "optimizer_seed"],
        settings=dict(
            gamma=1.0,
            net=[64, 64],
            ppo={"n_steps": 480, "batch_size": 48, "n_epochs": 10, "lr": 3e-4, "clip_range": 0.2, "gae_lambda": 0.98, "ent_coef": 0.005},
            dqn={"buffer_size": 50000, "learning_starts": min(1000, max(64, steps // 20)), "batch_size": 64, "train_freq": 4, "target_update": min(400, max(80, steps // 25)), "lr": 4e-4, "eps_frac": 0.25},
            lr_schedule="linear_to_15pct",
            drain="paid_fixed_four",
        ),
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    save(out / "protocol.json", protocol)
    print(f"[study] Protocol frozen: K={k_val:.2f}, train_worlds={len(train_worlds)}, steps={steps}, seeds={seeds}", flush=True)

    # Train 5 seeds x 4 configs in parallel across CPU workers (worlds pre-loaded once per worker)
    tasks = [
        (algo, enabled, sd)
        for sd in seeds
        for enabled in (False, True)
        for algo in LEARNERS
    ]
    eff_workers = max(1, min(int(workers), len(tasks)))
    candidates: list[dict[str, Any]] = []
    if eff_workers == 1:
        _init_worker(train_worlds, val_worlds, k_val, steps, curve_every, str(out))
        for task in tasks:
            r = _train_worker(task)
            candidates.append(r)
            print(f"[train] ({len(candidates)}/{len(tasks)}) {r['tag']} val_breaches={r['rank'][1]} val_C6={r['rank'][2]:.1f} ({r['train_seconds']}s)", flush=True)
    else:
        with ProcessPoolExecutor(
            max_workers=eff_workers,
            initializer=_init_worker,
            initargs=(train_worlds, val_worlds, k_val, steps, curve_every, str(out)),
        ) as pool:
            futs = [pool.submit(_train_worker, task) for task in tasks]
            for fut in as_completed(futs):
                r = fut.result()
                candidates.append(r)
                print(f"[train] ({len(candidates)}/{len(tasks)}) {r['tag']} val_breaches={r['rank'][1]} val_C6={r['rank'][2]:.1f} ({r['train_seconds']}s)", flush=True)

    candidates.sort(key=lambda c: (c["algorithm"], int(c["enabled"]), c["optimizer"]))
    selected: dict[str, dict[str, Any]] = {}
    for algo in LEARNERS:
        for enabled in (False, True):
            chosen = min((c for c in candidates if c["algorithm"] == algo and c["enabled"] == enabled), key=lambda c: tuple(c["rank"]))
            selected[f"{algo}-{int(enabled)}"] = chosen

    manifest = dict(
        protocol=sha(out / "protocol.json"),
        contract=v4_contract(),
        candidates=candidates,
        selected=selected,
    )
    save(out / "manifest.json", manifest)
    pd.DataFrame([dict(tag=c["tag"], algorithm=c["algorithm"], forecast=c["enabled"], seed=c["optimizer"], **v) for c in candidates for v in c["validation"]]).to_csv(out / "validation.csv", index=False)
    curves = {c["tag"]: read(out / f"{c['tag']}.json")["curve"] for c in candidates}
    save(out / "learning_curves.json", curves)
    print(f"[study] Validation selected: {[v['tag'] for v in selected.values()]}", flush=True)

    # Reload all 20 checkpoints fresh from disk for true multi-seed evaluation
    all_loaded = {c["tag"]: load_agent_policy(c["algorithm"], out / c["file"]) for c in candidates}
    selected_policies = {key: all_loaded[val["tag"]] for key, val in selected.items()}

    # Also load frozen Pridelogix-App V4 baseline PPO+ checkpoint for transparent comparison
    app_ppo_policy = app_bundle["policy"]
    app_ppo_k = float(app_bundle["K"])
    print(f"[study] Loaded frozen Pridelogix-App PPO+ reference ({app_bundle['checkpoint_sha256'][:12]}...)", flush=True)

    # 1. ALL-5-SEEDS evaluation on held-out Normal & Delay-Storm worlds (Rubric #5 gold standard!)
    print("[eval] Running all-5-seeds held-out evaluation (Normal + Delay Storm)...", flush=True)
    eval_seeds = [splits["evaluation"][0]] if quick else list(splits["evaluation"])
    delay_seeds = [splits["delay_storm"][0]] if quick else list(splits["delay_storm"])
    ov16_seeds = [splits["overload_16"][0]] if quick else list(splits["overload_16"])
    ov20_seeds = [splits["overload_20"][0]] if quick else list(splits["overload_20"])
    comp_seeds = [splits["compound_shock"][0]] if quick else list(splits["compound_shock"])

    cohort_worlds: dict[str, list[tuple[int, dict, dict, World]]] = {}
    forecast_rows: list[dict[str, Any]] = []
    for cohort_name, s_list in (
        ("normal", eval_seeds),
        ("delay_storm", delay_seeds),
        ("overload_16", ov16_seeds),
        ("overload_20", ov20_seeds),
        ("compound_shock", comp_seeds),
    ):
        split_key = "evaluation" if cohort_name == "normal" else cohort_name
        cohort_worlds[cohort_name] = []
        for sd in s_list:
            t = load_coursework_world(ds, split_key, sd)
            issues, frows = predict(panel(Ledger(t), sd), fc_models)
            forecast_rows.extend(dict(r, split=cohort_name) for r in frows)
            cohort_worlds[cohort_name].append((sd, t, issues, World(t, issues, sd, split_key)))

    multiseed_rows: list[dict[str, Any]] = []
    for cohort_name in ("normal", "delay_storm"):
        for sd, _, _, w in cohort_worlds[cohort_name]:
            for c in candidates:
                pol = all_loaded[c["tag"]]
                tag = dict(
                    cohort=cohort_name,
                    seed=sd,
                    policy=LEARNERS[c["algorithm"]],
                    algorithm=c["algorithm"],
                    forecast=c["enabled"],
                    optimizer=c["optimizer"],
                    tag=c["tag"],
                )
                row, _ = _score_rollout(w, k_val, c["enabled"], pol, tag)
                multiseed_rows.append(row)
    pd.DataFrame(multiseed_rows).to_csv(out / "multiseed_heldout.csv", index=False)

    # 2. Main paired evaluation across all 5 regimes (Normal, Delay Storm, 1.6x, 2.0x, Compound)
    print("[eval] Running paired evaluation across Normal + 4 major stress suites + CP-SAT safeguard...", flush=True)
    paired_rows: list[dict[str, Any]] = []
    weekly_replays: list[dict[str, Any]] = []
    week_start = date.fromisoformat(str(tr_cfg["week"]))
    week_normal_seed = int(eval_seeds[0])
    week_delay_seed = int(delay_seeds[0])

    for cohort_name in ("normal", "delay_storm", "overload_16", "overload_20", "compound_shock"):
        for sd, _, _, w in cohort_worlds[cohort_name]:
            # Non-learning baselines
            for bname in RULES:
                ufc = (bname == "Forecast")
                tag = dict(scenario=cohort_name, seed=sd, policy=bname, forecast=ufc, safeguard=False, dispatch="priority", optimizer=0)
                keep = (cohort_name == "normal" and sd == week_normal_seed) or (cohort_name == "delay_storm" and sd == week_delay_seed)
                row, env_tr = _score_rollout(w, k_val, ufc, bname, tag, keep_trace=keep)
                paired_rows.append(row)
                if keep and env_tr is not None:
                    weekly_replays.append(_extract_week_replay(env_tr, tag, week_start))

            # Selected DRL policies (4 configs)
            for key, sel in selected.items():
                algo, ufc = sel["algorithm"], bool(sel["enabled"])
                pname = f"{LEARNERS[algo]} ({'Forecast' if ufc else 'No-Forecast'})"
                tag = dict(scenario=cohort_name, seed=sd, policy=pname, forecast=ufc, safeguard=False, dispatch="priority", optimizer=sel["optimizer"])
                keep = (cohort_name == "normal" and sd == week_normal_seed) or (cohort_name == "delay_storm" and sd == week_delay_seed)
                row, env_tr = _score_rollout(w, k_val, ufc, selected_policies[key], tag, keep_trace=keep)
                paired_rows.append(row)
                if keep and env_tr is not None:
                    weekly_replays.append(_extract_week_replay(env_tr, tag, week_start))

            # CP-SAT Commitment Safeguard layered on best PPO+ (on normal, delay_storm, compound_shock)
            if cohort_name in ("normal", "delay_storm", "compound_shock"):
                sel_ppo = selected["ppo-1"]
                tag_sg = dict(scenario=cohort_name, seed=sd, policy="MaskablePPO (Forecast) + CP-SAT", forecast=True, safeguard=True, dispatch="priority", optimizer=sel_ppo["optimizer"])
                row_sg, _ = _score_rollout(w, k_val, True, selected_policies["ppo-1"], tag_sg, safeguard=True)
                paired_rows.append(row_sg)

            # Frozen Pridelogix-App V4 PPO+ reference
            tag_app = dict(scenario=cohort_name, seed=sd, policy="App-V4 PPO+ (Transferred)", forecast=True, safeguard=False, dispatch="priority", optimizer=13)
            row_app, _ = _score_rollout(w, app_ppo_k, True, app_ppo_policy, tag_app)
            paired_rows.append(row_app)

    # 3. Single-factor ablations & Priority vs FCFS dispatch control on held-out normal worlds
    print("[eval] Running single-factor sensitivity & Priority vs FCFS dispatch control...", flush=True)
    ablation_rows: list[dict[str, Any]] = []
    dispatch_rows: list[dict[str, Any]] = []
    closures_dates = tuple(date.fromisoformat(d) for d in tr_cfg["stress_closures"])

    for sd, tables, issues, base_w in cohort_worlds["normal"]:
        # FCFS vs Priority on Fixed-4 and PPO+
        fcfs_w = copy(base_w)
        fcfs_w.rule = "fcfs"
        fcfs_w.initial = copy(base_w.initial)
        fcfs_w.initial.rule = "fcfs"
        for disp_name, w_use in (("priority", base_w), ("fcfs", fcfs_w)):
            for pname, ufc, pol in (
                ("Fixed-4", False, "Fixed-4"),
                ("MaskablePPO (Forecast)", True, selected_policies["ppo-1"]),
            ):
                tag = dict(scenario="normal", seed=sd, policy=pname, forecast=ufc, dispatch=disp_name)
                row, _ = _score_rollout(w_use, k_val, ufc, pol, tag)
                dispatch_rows.append(row)

        # Single-factor sensitivity ablations
        if not quick:
            for ab_name in ("absences", "closures", "no_reserves", "yard_pressure", "alpha50", "alpha80"):
                cfg_use = W
                tbl_use = tables
                if ab_name.startswith("alpha"):
                    cfg_use = W.model_copy(update={"alpha": int(ab_name[-2:]) / 100.0})
                elif ab_name == "closures":
                    cfg_use = W.model_copy(update={"closures": closures_dates})
                    tbl_use = closure_inputs(tables, cfg_use)
                elif ab_name == "yard_pressure":
                    tbl_use = dict(tables, simulator_truth=[dict(r, lag=W.pickup[1]) for r in tables["simulator_truth"]])
                w_ab = World(tbl_use, issues, sd, "evaluation", cfg_use, shock=ab_name)
                for pname, ufc, pol in (
                    ("Fixed-4", False, "Fixed-4"),
                    ("Booking", False, "Booking"),
                    ("Forecast", True, "Forecast"),
                    ("Maximum", False, "Maximum"),
                    ("MaskablePPO (Forecast)", True, selected_policies["ppo-1"]),
                    ("MaskableDoubleDQN (Forecast)", True, selected_policies["dqn-1"]),
                ):
                    tag = dict(scenario=ab_name, seed=sd, policy=pname, forecast=ufc, dispatch="priority")
                    row, _ = _score_rollout(w_ab, k_val, ufc, pol, tag)
                    ablation_rows.append(row)

    paired_df = pd.DataFrame(paired_rows)
    paired_df.to_csv(out / "paired_per_world.csv", index=False)

    # Aggregate paired table
    metric_cols = [
        "breaches", "compliance", "overdue_hours", "same_day", "turnaround", "p90_lorry",
        "driver_minutes", "staff_hours", "weighted", "peak_outside", "C3", "C6", "C12",
        "reward", "hard_violations", "sg_interventions", "sg_added_workers",
    ]
    agg = paired_df.groupby(["scenario", "policy", "forecast", "safeguard"])[metric_cols].agg(["mean", "std"]).reset_index()
    agg.columns = ["_".join(c).rstrip("_") for c in agg.columns]
    agg.to_csv(out / "paired_aggregate.csv", index=False)

    # All-5-seeds aggregate table
    ms_df = pd.DataFrame(multiseed_rows)
    # First average across the 5 worlds per optimizer seed, then take mean ± std across the 5 training seeds!
    per_seed_df = ms_df.groupby(["cohort", "policy", "forecast", "optimizer"])[
        ["breaches", "compliance", "staff_hours", "weighted", "driver_minutes", "C6", "reward", "hard_violations"]
    ].mean().reset_index()
    per_seed_df.to_csv(out / "multiseed_per_optimizer.csv", index=False)
    ms_agg = per_seed_df.groupby(["cohort", "policy", "forecast"])[
        ["breaches", "compliance", "staff_hours", "weighted", "driver_minutes", "C6", "reward", "hard_violations"]
    ].agg(["mean", "std"]).reset_index()
    ms_agg.columns = ["_".join(c).rstrip("_") for c in ms_agg.columns]
    ms_agg.to_csv(out / "multiseed_summary.csv", index=False)

    pd.DataFrame(ablation_rows).to_csv(out / "single_factor_ablations.csv", index=False)
    pd.DataFrame(dispatch_rows).to_csv(out / "dispatch_fcfs_vs_priority.csv", index=False)
    save(out / "weekly_replay.json", weekly_replays)

    # Multi-world V4 CatBoost vs Mean vs Seasonal forecast metrics
    f_df = pd.DataFrame(forecast_rows)
    forecast_metrics(f_df).to_csv(out / "forecast_v4_comparison.csv", index=False)

    # Causal Conformal P90 Backtest on importable operations-log SQLites (normal & delay-enriched)
    conformal_summary: dict[str, Any] = {}
    if importable_dir and Path(importable_dir).is_dir():
        imp_root = Path(importable_dir)
        for label, fname in (
            ("normal_train_01", f"train_01_normal_{splits['training_normal'][0]}.sqlite"),
            ("delay_storm_demo", f"demo_delay_storm_{splits['delay_storm'][0]}.sqlite"),
        ):
            src_sq = imp_root / fname
            if src_sq.is_file():
                bt_dir = out / "conformal_backtest" / label
                run_conformal_backtest(src_sq, bt_dir, mode="smoke" if quick else "full")
                ver = verify_backtest(bt_dir)
                conformal_summary[label] = ver
                print(f"[forecast] Conformal backtest verified for {label}: {ver['metrics_rows']} summary rows", flush=True)

    # Seal SHA256SUMS.txt
    sums = []
    for p in sorted(out.rglob("*")):
        if p.is_file() and p.name != "SHA256SUMS.txt" and "tensorboard" not in p.parts:
            sums.append(f"{file_sha256(p)}  {p.relative_to(out).as_posix()}")
    (out / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")

    elapsed = round(time.perf_counter() - t_start, 1)
    summary = {
        "out_dir": str(out),
        "elapsed_seconds": elapsed,
        "K": k_val,
        "train_worlds": len(train_worlds),
        "steps": steps,
        "seeds": seeds,
        "selected": {k: v["tag"] for k, v in selected.items()},
        "checksums": len(sums),
        "conformal_backtests": list(conformal_summary.keys()),
    }
    save(out / "run_summary.json", summary)
    print(f"[study] Completed cleanly in {elapsed}s ({len(sums)} sealed files).", flush=True)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m model.staffing.coursework.study")
    parser.add_argument("--dataset", type=Path, default=ROOT / "data" / "synthetic" / "coursework-v4")
    parser.add_argument("--out", type=Path, required=True, help="New run directory")
    parser.add_argument("--importable", type=Path, default=ROOT / "data" / "importable_sqlite")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args(argv)
    res = run_coursework_study(
        args.dataset,
        args.out,
        importable_dir=args.importable,
        quick=args.quick,
        workers=args.workers,
    )
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
