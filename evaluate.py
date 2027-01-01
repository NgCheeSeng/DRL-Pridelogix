"""Reproducible held-out evaluation, integrity checking, and reporting for DRL-Pridelogix.

Usage:
    python evaluate.py --run PATH --dataset PATH --importable PATH
    python evaluate.py --run PATH --skip-replay  # Refresh charts from sealed rollouts
"""
from __future__ import annotations

import argparse
from io import BytesIO
import json
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from model.staffing.coursework.study import rollout_v4
from model.staffing.coursework.worlds import load_coursework_world
from model.staffing.agents import load_agent_policy
from model.staffing.config import ROOT, read
from model.staffing.data.projection import Ledger
from model.staffing.forecasting.models import predict, train_panels
from model.staffing.forecasting.panel import panel
from model.staffing.simulation.world import World
from pridelogix.history.schema import HISTORY_CONTRACT, file_sha256
from pridelogix.history.validator import validate_history_source
from model.staffing.coursework.reference import load_frozen_reference


PALETTE = {
    "Fixed-4": "#7F8C8D",
    "Random": "#B03A2E",
    "Booking": "#D68910",
    "Forecast": "#2E86C1",
    "Maximum": "#2C3E50",
    "MaskablePPO (Forecast)": "#1B4F72",
    "MaskablePPO (No-Forecast)": "#5499C7",
    "MaskableDoubleDQN (Forecast)": "#117A65",
    "MaskableDoubleDQN (No-Forecast)": "#52BE80",
    "MaskablePPO (Forecast) + CP-SAT": "#6C3483",
    "App-V4 PPO+ (Transferred)": "#AF601A",
}


def _style_matplotlib() -> None:
    plt.rcParams.update({
        "figure.dpi": 150,
        "savefig.dpi": 300,
        "font.family": "DejaVu Sans",
        "font.size": 10,
        "axes.titlesize": 12,
        "axes.titleweight": "bold",
        "axes.labelsize": 10.5,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "grid.alpha": 0.25,
        "grid.linestyle": "--",
        "legend.frameon": True,
        "legend.framealpha": 0.92,
        "legend.fontsize": 9,
    })


def verify_checksums(run_dir: Path) -> int:
    sums_path = run_dir / "SHA256SUMS.txt"
    if not sums_path.is_file():
        raise FileNotFoundError(f"Missing SHA256SUMS.txt in {run_dir}")
    checked = 0
    for line in sums_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        expected, rel = line.split("  ", 1)
        fp = (run_dir / rel).resolve()
        if not fp.is_relative_to(run_dir.resolve()) or not fp.is_file() or file_sha256(fp) != expected:
            raise ValueError(f"SHA-256 checksum mismatch: {rel}")
        checked += 1
    return checked


def replay_verify_heldout(run_dir: Path, dataset: Path | None = None) -> tuple[int, bool]:
    """Return the number of matching replays and whether the dataset digest matches."""
    protocol = read(run_dir / "protocol.json")
    manifest = read(run_dir / "manifest.json")
    # The recorded path is provenance. A relocated coursework archive has its own worlds.
    local = ROOT / "data" / "synthetic" / "coursework-v4"
    ds = dataset if dataset is not None else (
        local if run_dir == ROOT / "results" / "coursework-study" else Path(protocol["dataset"])
    )
    if not (ds / "bundle.json").is_file():
        raise FileNotFoundError(
            f"No bundle.json under {ds}. Run python -m model.staffing.coursework.worlds "
            "or supply --dataset PATH."
        )
    catalog = read(ds / "bundle.json")
    if catalog["config"] != protocol["config"] or catalog["warehouse"] != protocol["warehouse"]:
        raise ValueError("Dataset configuration differs from the frozen study protocol")
    dataset_digest_matches = file_sha256(ds / "bundle.json") == protocol["input_digest"]
    k_val = float(protocol["K"])
    quick = bool(protocol.get("quick", False))
    splits = protocol["config"]["splits"]

    # Refit causal CatBoost forecaster strictly from training worlds
    train_specs = [("training_normal", s) for s in splits["training_normal"]] + [
        ("training_delay", s) for s in splits["training_delay"]
    ]
    if quick:
        train_specs = train_specs[:2] + [train_specs[-1]]
    fc_models = train_panels([panel(Ledger(load_coursework_world(ds, sp, sd)), sd) for sp, sd in train_specs])

    saved = pd.read_csv(run_dir / "paired_per_world.csv")
    if (saved["hard_violations"] > 0).any():
        raise ValueError("Hard constraint violation detected in paired_per_world.csv")

    eval_seeds = [splits["evaluation"][0]] if quick else list(splits["evaluation"])
    delay_seeds = [splits["delay_storm"][0]] if quick else list(splits["delay_storm"])
    checks = 0
    for cohort, split_key, s_list in (("normal", "evaluation", eval_seeds), ("delay_storm", "delay_storm", delay_seeds)):
        for sd in s_list:
            tables = load_coursework_world(ds, split_key, sd)
            issues, _ = predict(panel(Ledger(tables), sd), fc_models)
            w = World(tables, issues, sd, split_key)
            for key, sel in manifest["selected"].items():
                algo, ufc = sel["algorithm"], bool(sel["enabled"])
                pol = load_agent_policy(algo, run_dir / sel["file"])
                env, _ = rollout_v4(w, k_val, ufc, pol, safeguard=False, trace=False)
                pname = f"{'MaskablePPO' if algo == 'ppo' else 'MaskableDoubleDQN'} ({'Forecast' if ufc else 'No-Forecast'})"
                match = saved[(saved["scenario"] == cohort) & (saved["seed"] == sd) & (saved["policy"] == pname)]
                if len(match) != 1:
                    raise ValueError(f"Expected 1 saved row for {cohort}/{sd}/{pname}, got {len(match)}")
                row = match.iloc[0]
                if (
                    int(env.sim.breaches) != int(row["breaches"])
                    or abs(float(env.actual) - float(row["staff_hours"])) > 1e-4
                    or abs(float(env.rewards) - float(row["reward"])) > 1e-5
                    or env.rejected != 0
                ):
                    raise ValueError(f"Deterministic replay mismatch on {cohort}/{sd}/{pname}")
                checks += 1
    return checks, dataset_digest_matches


def generate_figures(run_dir: Path, fig_dir: Path) -> list[Path]:
    _style_matplotlib()
    fig_dir.mkdir(parents=True, exist_ok=True)
    generated: list[Path] = []

    curves = read(run_dir / "learning_curves.json")
    agg = pd.read_csv(run_dir / "paired_aggregate.csv")
    ms_agg = pd.read_csv(run_dir / "multiseed_summary.csv")
    ab_path = run_dir / "single_factor_ablations.csv"
    ab_df = pd.read_csv(ab_path) if (ab_path.is_file() and ab_path.stat().st_size > 10) else pd.DataFrame()
    disp_df = pd.read_csv(run_dir / "dispatch_fcfs_vs_priority.csv")
    fc_v4 = pd.read_csv(run_dir / "forecast_v4_comparison.csv")
    replays = read(run_dir / "weekly_replay.json")

    # ── Figure 1: 5-Seed Learning Curves (Reward & Breaches ± 1 SD) ─────────────────────────
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.8))
    groups = [
        ("ppo-on", "MaskablePPO (Forecast)", PALETTE["MaskablePPO (Forecast)"], "-"),
        ("ppo-off", "MaskablePPO (No-Forecast)", PALETTE["MaskablePPO (No-Forecast)"], "--"),
        ("dqn-on", "MaskableDoubleDQN (Forecast)", PALETTE["MaskableDoubleDQN (Forecast)"], "-"),
        ("dqn-off", "MaskableDoubleDQN (No-Forecast)", PALETTE["MaskableDoubleDQN (No-Forecast)"], "--"),
    ]
    for prefix, label, color, ls in groups:
        seed_curves = [v for k, v in sorted(curves.items()) if k.startswith(prefix + "-") and v]
        if not seed_curves:
            continue
        min_len = min(len(c) for c in seed_curves)
        xs = np.array([seed_curves[0][i]["timesteps"] / 1000.0 for i in range(min_len)])
        rews = np.array([[c[i]["mean_reward"] for i in range(min_len)] for c in seed_curves])
        brs = np.array([[c[i]["mean_breaches"] for i in range(min_len)] for c in seed_curves])
        for ax, mat in ((axes[0], rews), (axes[1], brs)):
            mu = mat.mean(axis=0)
            sd = mat.std(axis=0, ddof=1) if mat.shape[0] > 1 else np.zeros_like(mu)
            ax.plot(xs, mu, label=label, color=color, linestyle=ls, linewidth=2.2)
            ax.fill_between(xs, mu - sd, mu + sd, color=color, alpha=0.14)

    axes[0].set_title("(a) Training Episode Return (5 Seeds, Mean ± 1 SD)")
    axes[0].set_xlabel("Training Environment Timesteps (thousands)")
    axes[0].set_ylabel("Episode Return  R = -(B + C/(C+K))")
    axes[1].set_title("(b) Training 48h Container Breaches (5 Seeds, Mean ± 1 SD)")
    axes[1].set_xlabel("Training Environment Timesteps (thousands)")
    axes[1].set_ylabel("48h Container Breaches / Year")
    axes[0].legend(loc="lower right")
    axes[1].legend(loc="upper right")
    fig.suptitle("DRL Learning Convergence on 10 Training Worlds (8 Normal + 2 Delay-Enriched)", fontsize=13, fontweight="bold", y=1.01)
    fig.tight_layout()
    p1 = fig_dir / "fig1_learning_curves.png"
    fig.savefig(p1, bbox_inches="tight")
    plt.close(fig)
    generated.append(p1)

    # ── Figure 2: Cost vs Service-Level Pareto Frontier (Overview + Zoomed Frontier) ───────
    norm = agg[agg["scenario"] == "normal"].copy()
    fig, (ax_all, ax_zoom) = plt.subplots(1, 2, figsize=(13.6, 5.4), gridspec_kw={"width_ratios": [1.0, 1.25]})
    markers = {
        "Random": "X", "Fixed-4": "s", "Booking": "^", "Forecast": "D", "Maximum": "P",
        "MaskablePPO (Forecast)": "o", "MaskablePPO (No-Forecast)": "o",
        "MaskableDoubleDQN (Forecast)": "v", "MaskableDoubleDQN (No-Forecast)": "v",
        "MaskablePPO (Forecast) + CP-SAT": "*", "App-V4 PPO+ (Transferred)": "p",
    }
    overview_pols = {"Random", "Fixed-4", "Booking", "Forecast", "MaskableDoubleDQN (Forecast)", "MaskablePPO (Forecast)", "Maximum"}
    ov_offsets = {
        "Random": (10, -4), "Fixed-4": (10, 2), "Booking": (-4, 14),
        "Forecast": (-8, 22), "MaskableDoubleDQN (Forecast)": (-22, 24),
        "MaskablePPO (Forecast)": (-6, -24), "Maximum": (-54, 24),
    }
    for _, r in norm.iterrows():
        pol = r["policy"]
        if pol not in overview_pols:
            continue
        x, xerr = float(r["weighted_mean"]) / 1000.0, float(r["weighted_std"] or 0.0) / 1000.0
        y, yerr = float(r["breaches_mean"]), float(r["breaches_std"] or 0.0)
        color = PALETTE.get(pol, "#34495E")
        ax_all.errorbar(x, y, xerr=xerr, yerr=yerr, fmt=markers.get(pol, "o"), color=color,
                        markersize=9.5, capsize=3, elinewidth=1.2, zorder=4)
        short = pol.replace(" (Forecast)", "+")
        dx, dy = ov_offsets.get(pol, (8, 6))
        ax_all.annotate(f"{short}\n({y:.1f}, {x:.1f}k)", (x, y), xytext=(dx, dy),
                        textcoords="offset points", fontsize=8.1, color=color, fontweight="bold")
    ax_all.axhspan(0, 15, color="#EBF5FB", alpha=0.55, zorder=0)
    ax_all.text(25.1, 35.0, "Shaded band\nzoomed in (b) →", ha="right", fontsize=8.3, color="#1B4F72", fontweight="bold")
    ax_all.set_title("(a) All Policies (Full Scale)")
    ax_all.set_xlabel("Weighted Paid Staff-Hours (thousands / year)")
    ax_all.set_ylabel("48h Container Breaches / Year  ← Better")
    ax_all.set_xlim(7.5, 25.6)
    ax_all.set_ylim(-10, 128)

    # Right panel: Zoomed Pareto Frontier (0..15 breaches) with clean non-overlapping leader callouts
    zoom_specs = {
        "Booking": (10.1, 13.4),
        "Forecast": (11.5, 9.8),
        "MaskableDoubleDQN (Forecast)": (14.0, 2.2),
        "MaskableDoubleDQN (No-Forecast)": (15.6, 11.4),
        "MaskablePPO (Forecast)": (18.9, 9.2),
        "App-V4 PPO+ (Transferred)": (19.3, 2.1),
        "MaskablePPO (No-Forecast)": (22.8, 12.2),
        "Maximum": (23.3, 2.1),
    }
    for _, r in norm.iterrows():
        pol = r["policy"]
        if pol not in zoom_specs:
            continue
        x, xerr = float(r["weighted_mean"]) / 1000.0, float(r["weighted_std"] or 0.0) / 1000.0
        y, yerr = float(r["breaches_mean"]), float(r["breaches_std"] or 0.0)
        color = PALETTE.get(pol, "#34495E")
        ax_zoom.errorbar(x, y, xerr=xerr, yerr=yerr, fmt=markers.get(pol, "o"), color=color,
                         markersize=10, capsize=3, elinewidth=1.3, zorder=5)
        tx, ty = zoom_specs[pol]
        lbl = pol.replace("MaskableDoubleDQN", "DoubleDQN").replace("MaskablePPO", "PPO").replace(" (Transferred)", "")
        if pol == "MaskablePPO (Forecast)":
            lbl = "PPO (Forecast) / +CP-SAT"
        ax_zoom.annotate(
            f"{lbl}\n{y:.1f} br · {x:.1f}k h",
            xy=(x, y), xytext=(tx, ty),
            fontsize=8.2, color=color, fontweight="bold", ha="center",
            bbox=dict(boxstyle="round,pad=0.25", fc="white", ec=color, alpha=0.92, lw=0.9),
            arrowprops=dict(arrowstyle="-", color=color, lw=0.9, shrinkA=2, shrinkB=6),
            zorder=6,
        )
    ax_zoom.set_title("(b) Zoomed High-Compliance Frontier (0–15 Breaches)")
    ax_zoom.set_xlabel("Weighted Paid Staff-Hours (thousands / year)  ← Lower Cost")
    ax_zoom.set_ylabel("48h Container Breaches / Year")
    ax_zoom.set_xlim(7.8, 25.4)
    ax_zoom.set_ylim(0.2, 15.2)
    fig.suptitle("Held-Out Normal Evaluation: Cost vs. 48h SLA Compliance Frontier (5 Unseen Worlds)", fontsize=13, fontweight="bold", y=1.01)
    fig.tight_layout()
    p2 = fig_dir / "fig2_pareto_frontier.png"
    fig.savefig(p2, bbox_inches="tight")
    plt.close(fig)
    generated.append(p2)

    # ── Figure 3: Delay-Storm, Overload (1.6x & 2.0x) & Compound Stress Robustness ───────────
    scenarios_order = ["normal", "delay_storm", "overload_16", "overload_20", "compound_shock"]
    scenario_labels = ["Normal\n(1.0×, 6% delay)", "Delay Storm\n(28% customs\n+ late gates)", "Overload\n1.6× Demand", "Severe Surge\n2.0× Demand", "Compound Shock\n(1.6× + 25% delay\n+ 25% absences)"]
    plot_policies = [
        "Fixed-4",
        "Booking",
        "Forecast",
        "MaskableDoubleDQN (Forecast)",
        "MaskablePPO (Forecast)",
        "Maximum",
    ]
    fig, axes = plt.subplots(1, 2, figsize=(14.0, 5.4))
    x = np.arange(len(scenarios_order))
    width = 0.13
    for i, pol in enumerate(plot_policies):
        sub = agg[agg["policy"] == pol].set_index("scenario")
        b_vals = [float(sub.loc[s, "breaches_mean"]) if s in sub.index else np.nan for s in scenarios_order]
        c_vals = [float(sub.loc[s, "compliance_mean"]) * 100.0 if s in sub.index else np.nan for s in scenarios_order]
        offset = (i - (len(plot_policies) - 1) / 2.0) * width
        axes[0].bar(x + offset, b_vals, width, label=pol, color=PALETTE[pol], alpha=0.92)
        axes[1].bar(x + offset, c_vals, width, label=pol, color=PALETTE[pol], alpha=0.92)

    axes[0].set_title("(a) Mean 48h Container Breaches Across Escalating Stress")
    axes[0].set_xticks(x)
    axes[0].set_xticklabels(scenario_labels, fontsize=8.8)
    axes[0].set_ylabel("48h Container Breaches / Year (Lower = Better)")

    axes[1].set_title("(b) 48h Container SLA Compliance (%) Across Escalating Stress")
    axes[1].set_xticks(x)
    axes[1].set_xticklabels(scenario_labels, fontsize=8.8)
    axes[1].set_ylabel("48h SLA Compliance (%) (Higher = Better)")
    axes[1].set_ylim(0, 108)
    axes[1].axhline(95.0, color="#27AE60", linestyle=":", linewidth=1.4, label="95% SLA Target")
    handles, labels = axes[1].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 0.965), ncol=7, fontsize=8.5, frameon=True)
    fig.suptitle("Delay Cascade & Peak-Demand Stress Robustness (5 Unseen Worlds per Regime)", fontsize=13, fontweight="bold", y=1.02)
    fig.tight_layout(rect=[0, 0, 1, 0.90])
    p3 = fig_dir / "fig3_delay_and_stress_robustness.png"
    fig.savefig(p3, bbox_inches="tight")
    plt.close(fig)
    generated.append(p3)

    # ── Figure 4: Single-Factor Sensitivity & Priority vs FCFS Dispatch ────────────────────
    fig, axes = plt.subplots(1, 2, figsize=(13.5, 5.0), gridspec_kw={"width_ratios": [1.55, 1.0]})
    if not ab_df.empty:
        ab_order = ["absences", "closures", "no_reserves", "yard_pressure", "alpha50", "alpha80"]
        ab_labels = ["Severe\nAbsences", "2-Day\nClosures", "Zero\nReserves", "4h Yard\nPickup Lag", "Low Crew\nScale α=0.50", "High Crew\nScale α=0.80"]
        ab_pols = ["Fixed-4", "Booking", "Forecast", "MaskableDoubleDQN (Forecast)", "MaskablePPO (Forecast)", "Maximum"]
        ab_piv = ab_df.groupby(["scenario", "policy"])["breaches"].mean().unstack()
        xa = np.arange(len(ab_order))
        w2 = 0.13
        for i, pol in enumerate(ab_pols):
            vals = [float(ab_piv.loc[s, pol]) if (s in ab_piv.index and pol in ab_piv.columns) else 0.0 for s in ab_order]
            axes[0].bar(xa + (i - (len(ab_pols) - 1) / 2.0) * w2, vals, w2, label=pol, color=PALETTE[pol], alpha=0.92)
        axes[0].set_title("(a) Controlled Single-Factor Sensitivity (48h Breaches)")
        axes[0].set_xticks(xa)
        axes[0].set_xticklabels(ab_labels, fontsize=8.6)
        axes[0].set_ylabel("Mean 48h Container Breaches / Year")
        axes[0].legend(loc="upper right", fontsize=8)
    else:
        axes[0].text(0.5, 0.5, "Single-factor ablations skipped in quick mode", ha="center", va="center")

    # Dispatch comparison (Priority vs FCFS on Fixed-4 & PPO+)
    dp = disp_df.groupby(["policy", "dispatch"])[["turnaround", "breaches"]].mean().reset_index()
    d_pols = ["Fixed-4", "MaskablePPO (Forecast)"]
    xd = np.arange(len(d_pols))
    prio_t = [float(dp[(dp["policy"] == p) & (dp["dispatch"] == "priority")]["turnaround"].iloc[0]) for p in d_pols]
    fcfs_t = [float(dp[(dp["policy"] == p) & (dp["dispatch"] == "fcfs")]["turnaround"].iloc[0]) for p in d_pols]
    axes[1].bar(xd - 0.18, fcfs_t, 0.34, label="FCFS Dispatch", color="#95A5A6")
    axes[1].bar(xd + 0.18, prio_t, 0.34, label="Priority Dispatch (Lorry + Risk Bonus)", color="#1F618D")
    for idx_d, (fv, pv) in enumerate(zip(fcfs_t, prio_t)):
        axes[1].text(idx_d - 0.18, fv + 12, f"{fv:.0f}m", ha="center", fontsize=8.5, fontweight="bold")
        axes[1].text(idx_d + 0.18, pv + 12, f"{pv:.0f}m", ha="center", fontsize=8.5, fontweight="bold", color="#1F618D")
    axes[1].set_title("(b) Dispatch Rule Effect on Lorry Driver Turnaround")
    axes[1].set_xticks(xd)
    axes[1].set_xticklabels(["Fixed-4\nStaffing", "MaskablePPO+\nStaffing"])
    axes[1].set_ylabel("Mean Lorry Turnaround (minutes)")
    axes[1].set_ylim(0, 860)
    axes[1].legend(loc="upper right")
    fig.tight_layout()
    p4 = fig_dir / "fig4_sensitivity_and_dispatch.png"
    fig.savefig(p4, bbox_inches="tight")
    plt.close(fig)
    generated.append(p4)

    # ── Figure 5: Monthly Demand Forecasting & Conformal P90 Backtest ──────────────────────
    fig, axes = plt.subplots(1, 2, figsize=(12.8, 4.8))
    wh_fc = fc_v4[(fc_v4["segment"] == "warehouse") & (fc_v4["target"] == "arrival") & (fc_v4["split"].isin(["normal", "delay_storm", "overload_16"]))]
    fc_splits = ["normal", "delay_storm", "overload_16"]
    fc_labels = ["Normal\n(Held-Out)", "Delay Storm\n(28% Customs)", "Overload\n(1.6× Demand)"]
    xf = np.arange(len(fc_splits))
    for i, (mkey, mlabel, mcol) in enumerate((
        ("catboost", "CatBoost Quantile", "#1B4F72"),
        ("mean", "Historical Mean", "#D68910"),
        ("seasonal", "Same-Month Seasonal", "#95A5A6"),
    )):
        vals = []
        for sp in fc_splits:
            srow = wh_fc[(wh_fc["split"] == sp) & (wh_fc["model"] == mkey)]
            vals.append(float(srow["rmse"].iloc[0]) if len(srow) else 0.0)
        axes[0].bar(xf + (i - 1) * 0.24, vals, 0.22, label=mlabel, color=mcol)
    axes[0].set_title("(a) Warehouse Monthly Workload RMSE (Arrival Target)")
    axes[0].set_xticks(xf)
    axes[0].set_xticklabels(fc_labels)
    axes[0].set_ylabel("Monthly Workload RMSE (hours, Lower = Better)")
    axes[0].legend(loc="upper left")

    # Conformal P90 backtest comparison if available
    bt_csv = run_dir / "conformal_backtest" / "normal_train_01" / "comparison_metrics.csv"
    if bt_csv.is_file():
        bt = pd.read_csv(bt_csv)
        bt_wh = bt[(bt["segment"] == "warehouse") & (bt["target"] == "arrival") & (bt["split"] == "chronological_validation")]
        m_order = ["catboost", "historical_mean", "seasonal", "bookings_plus_backlog"]
        m_names = ["CatBoost\n+ Conformal", "Historical\nMean", "Seasonal\nNaive", "Bookings\n+ Backlog"]
        covs = [float(bt_wh[bt_wh["model"] == m]["p90_coverage"].iloc[0]) * 100.0 if len(bt_wh[bt_wh["model"] == m]) else 0.0 for m in m_order]
        cols_b = ["#117A65", "#D68910", "#95A5A6", "#B03A2E"]
        bars = axes[1].bar(m_names, covs, color=cols_b, width=0.52)
        axes[1].axhline(90.0, color="#1B4F72", linestyle="--", linewidth=1.4, label="90% Target Coverage")
        for b, v in zip(bars, covs):
            axes[1].text(b.get_x() + b.get_width() / 2.0, v + 2.0, f"{v:.1f}%", ha="center", fontsize=9, fontweight="bold")
        axes[1].set_title("(b) Causal Chronological P90 Coverage (24-Month SQLite)")
        axes[1].set_ylabel("Empirical P90 Interval Coverage (%)")
        axes[1].set_ylim(0, 112)
        axes[1].legend(loc="upper right")
    else:
        axes[1].text(0.5, 0.5, "Conformal backtest not run", ha="center", va="center")
    fig.tight_layout()
    p5 = fig_dir / "fig5_forecast_backtest.png"
    fig.savefig(p5, bbox_inches="tight")
    plt.close(fig)
    generated.append(p5)

    # ── Figure 6: Business-Terms Policy Explainability (Weekly Delay-Storm Replay) ─────────
    delay_reps = {r["tag"]["policy"]: r for r in replays if r["tag"]["scenario"] == "delay_storm"}
    if not delay_reps:
        delay_reps = {r["tag"]["policy"]: r for r in replays if r["tag"]["scenario"] == "normal"}
    rep_pols = [p for p in ("Fixed-4", "Forecast", "MaskableDoubleDQN (Forecast)", "MaskablePPO (Forecast)") if p in delay_reps]
    if rep_pols:
        ref_decs = [d for d in delay_reps[rep_pols[0]]["decisions"] if d["phase"] == "REVISE"]
        days_lbl = [d["day"][5:] for d in ref_decs]
        xr = np.arange(len(days_lbl))
        fig, (ax_top, ax_bot) = plt.subplots(2, 1, figsize=(11.5, 6.4), sharex=True, gridspec_kw={"height_ratios": [1.0, 1.35]})
        backlog_h = [float(d["backlog_work"]) / 60.0 for d in ref_decs]
        delayed_c = [float(d["delayed_containers"]) for d in ref_decs]
        ax_top.bar(xr - 0.18, backlog_h, 0.36, color="#E67E22", alpha=0.85, label="Carried Backlog Work (ref hours)")
        ax_top2 = ax_top.twinx()
        ax_top2.plot(xr, delayed_c, color="#C0392B", marker="o", linewidth=2.0, label="Delayed Containers Pending")
        ax_top.set_ylabel("Backlog Work (hours)", color="#B9770E")
        ax_top2.set_ylabel("Delayed Containers", color="#C0392B")
        ax_top.set_title("Delay-Storm Week Replay (World 24401): How Learned DRL Policies Respond to Arrival Bunching")
        h1, l1 = ax_top.get_legend_handles_labels()
        h2, l2 = ax_top2.get_legend_handles_labels()
        ax_top.legend(h1 + h2, l1 + l2, loc="upper left", fontsize=8.5)

        w3 = 0.19
        for i, pol in enumerate(rep_pols):
            revs = [d for d in delay_reps[pol]["decisions"] if d["phase"] == "REVISE"]
            finals = [int(d["final"] or 0) for d in revs[: len(xr)]]
            called = [int(d["called"] or 0) for d in revs[: len(xr)]]
            att = [f - c for f, c in zip(finals, called)]
            pos = xr + (i - (len(rep_pols) - 1) / 2.0) * w3
            ax_bot.bar(pos, att, w3, color=PALETTE[pol], alpha=0.92, label=pol)
            ax_bot.bar(pos, called, w3, bottom=att, color=PALETTE[pol], alpha=0.45, hatch="//", edgecolor="white")
        ax_bot.set_xticks(xr)
        ax_bot.set_xticklabels(days_lbl)
        ax_bot.set_xlabel("Operating Shift Date (MM-DD) — Solid = Regular Attending, Hatched = Reserves Called at 08:00")
        ax_bot.set_ylabel("Final Deployed Headcount (Workers)")
        ax_bot.set_ylim(0, 11.2)
        ax_bot.legend(loc="upper right", ncol=2, fontsize=8.5)
        fig.tight_layout()
        p6 = fig_dir / "fig6_policy_explainability_replay.png"
        fig.savefig(p6, bbox_inches="tight")
        plt.close(fig)
        generated.append(p6)

    return generated


def _mean_and_sd(mean: float, sd: float, decimals: int) -> str:
    value = f"{mean:,.{decimals}f}"
    return f"{value} ± {sd:,.{decimals}f}" if np.isfinite(sd) else value


def format_markdown_report(run_dir: Path, verification: list[str]) -> str:
    agg = pd.read_csv(run_dir / "paired_aggregate.csv")
    ms = pd.read_csv(run_dir / "multiseed_summary.csv")
    disp = pd.read_csv(run_dir / "dispatch_fcfs_vs_priority.csv")
    fc_v4 = pd.read_csv(run_dir / "forecast_v4_comparison.csv")
    ab_path = run_dir / "single_factor_ablations.csv"
    ab = pd.read_csv(ab_path) if ab_path.is_file() and ab_path.stat().st_size > 10 else pd.DataFrame()
    proto = read(run_dir / "protocol.json")
    manifest = read(run_dir / "manifest.json")
    candidates = manifest["candidates"]
    normal_seeds = proto["config"]["splits"]["evaluation"]
    if proto["quick"]:
        normal_seeds = normal_seeds[:1]
    summary_file = run_dir / "run_summary.json"
    summary = read(summary_file) if summary_file.is_file() else {}
    versions = ", ".join(f"{name} {version}" for name, version in sorted(proto["versions"].items()))
    training_seeds = ", ".join(map(str, proto["seeds"]))
    elapsed = summary.get("elapsed_seconds")

    lines = [
        "# PrideLogix coursework evaluation",
        "",
        f"Run `{run_dir.name}` · {'Smoke study' if proto['quick'] else 'Full study'}",
        "",
        "## Verification",
        "",
        *verification,
        "",
        "## Training protocol",
        "",
        f"- Contract `{proto['contract']['id']}` uses {len(proto['contract']['features'])} causal features, "
        f"legal actions `{proto['contract']['mask']}`, γ = {proto['settings']['gamma']}, and K = {proto['K']:,.2f}.",
        f"- {len(candidates)} fits across seeds {training_seeds}, with {proto['steps']:,} configured transitions per fit.",
        f"- {proto['training_world_count']} training worlds and {len(proto['validation_worlds'])} validation worlds.",
        f"- Recorded scenario bundle SHA-256 `{proto['input_digest']}`.",
        f"- Training used Python {proto['python']} and {proto['workers']} {proto['device'].upper()} workers.",
    ]
    if elapsed is not None:
        lines.append(f"- Study training and evaluation took {elapsed:,.1f} seconds.")
    lines += [
        f"- The training environment used {versions}.",
        "",
        "### Validation-selected checkpoints",
        "",
        "| Selector | Checkpoint | Training seed | Validation breaches |",
        "| --- | --- | ---: | ---: |",
    ]
    for selector, entry in manifest["selected"].items():
        breaches = sum(row["breaches"] for row in entry["validation"])
        lines.append(f"| {selector} | {entry['tag']} | {entry['optimizer']} | {breaches} |")

    lines += [
        "",
        "## 1. Held-out results across training seeds",
        "",
        "Tables show means and standard deviations where available. Weighted hours include the reserve premium. "
        "The study uses synthetic demand and one active unloading bay.",
        "",
        "| Cohort | Algorithm | Forecast | 48h Breaches | Compliance (%) | Weighted Staff-Hours | Mean C6 Cost | Hard Violations |",
        "| --- | --- | :---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for _, r in ms.iterrows():
        lines.append(
            f"| {r['cohort']} | {r['policy']} | {'On' if r['forecast'] else 'Off'} | "
            f"{_mean_and_sd(r['breaches_mean'], r['breaches_std'], 2)} | "
            f"{_mean_and_sd(r['compliance_mean'] * 100, r['compliance_std'] * 100, 2)} | "
            f"{_mean_and_sd(r['weighted_mean'], r['weighted_std'], 1)} | "
            f"{_mean_and_sd(r['C6_mean'], r['C6_std'], 1)} | {r['hard_violations_mean']:.0f} |"
        )

    lines += [
        "",
        "## 2. Held-out normal scenarios",
        "",
        f"Scenario seeds {', '.join(map(str, normal_seeds))}.",
        "",
        "| Policy | 48h Breaches | Compliance (%) | Weighted Staff-Hours | Mean Lorry Turnaround (m) | Same-Day (%) | Mean C6 | Hard Viol. |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    norm = agg[agg["scenario"] == "normal"].sort_values(["breaches_mean", "weighted_mean"])
    for _, r in norm.iterrows():
        lines.append(
            f"| {r['policy']} | {_mean_and_sd(r['breaches_mean'], r['breaches_std'], 2)} | "
            f"{_mean_and_sd(r['compliance_mean'] * 100, r['compliance_std'] * 100, 2)} | "
            f"{_mean_and_sd(r['weighted_mean'], r['weighted_std'], 1)} | "
            f"{_mean_and_sd(r['turnaround_mean'], r['turnaround_std'], 1)} | "
            f"{r['same_day_mean']*100:.1f} | {r['C6_mean']:,.1f} | {r['hard_violations_mean']:.0f} |"
        )

    lines += [
        "",
        "## 3. Delay and demand stress tests",
        "",
        "Each cell shows mean 48-hour breaches and the share of containers completed within the deadline.",
        "",
        "| Policy | Normal | Delay Storm (28% customs + late gates) | Overload 1.6× | Overload 2.0× | Compound Shock (1.6× + delays + absences) |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    pol_order = [
        "Maximum", "MaskablePPO (Forecast) + CP-SAT", "MaskablePPO (Forecast)", "MaskablePPO (No-Forecast)",
        "App-V4 PPO+ (Transferred)", "MaskableDoubleDQN (Forecast)", "MaskableDoubleDQN (No-Forecast)",
        "Forecast", "Booking", "Fixed-4", "Random",
    ]
    for pol in pol_order:
        sub = agg[agg["policy"] == pol].set_index("scenario")
        if sub.empty:
            continue
        cells = []
        for sc in ("normal", "delay_storm", "overload_16", "overload_20", "compound_shock"):
            if sc in sub.index:
                cells.append(f"{sub.loc[sc, 'breaches_mean']:.1f} ({sub.loc[sc, 'compliance_mean']*100:.1f}%)")
            else:
                cells.append("—")
        lines.append(f"| {pol} | " + " | ".join(cells) + " |")

    if not ab.empty:
        lines += [
            "",
            "## 4. Single-factor sensitivity",
            "",
            "| Scenario | Fixed-4 | Booking | Forecast | DoubleDQN+ | PPO+ | Maximum |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        piv = ab.groupby(["scenario", "policy"])["breaches"].mean().unstack()
        for sc in ("absences", "closures", "no_reserves", "yard_pressure", "alpha50", "alpha80"):
            if sc in piv.index:
                vals = [f"{piv.loc[sc, p]:.1f}" for p in ("Fixed-4", "Booking", "Forecast", "MaskableDoubleDQN (Forecast)", "MaskablePPO (Forecast)", "Maximum")]
                lines.append(f"| {sc} | " + " | ".join(vals) + " |")

    lines += [
        "",
        "## 5. Dispatch comparison",
        "",
        "| Staffing Policy | Dispatch Rule | Mean 48h Breaches | Mean Lorry Turnaround (min) | Same-Day (%) | Mean C6 |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for (pol, rule), grp in disp.groupby(["policy", "dispatch"]):
        lines.append(
            f"| {pol} | {rule} | {grp['breaches'].mean():.2f} | {grp['turnaround'].mean():.1f} | "
            f"{grp['same_day'].mean()*100:.1f} | {grp['C6'].mean():,.1f} |"
        )

    lines += [
        "",
        "## 6. Monthly demand forecasting",
        "",
        "The policy uses direct CatBoost forecasts. The rolling conformal tables below evaluate calibration separately on exported SQLite histories.",
        "",
        "| Split | Model | RMSE (hours) | P10 Loss | P50 Loss | P90 Loss | P90 Coverage (%) |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    wh_fc = fc_v4[(fc_v4["segment"] == "warehouse") & (fc_v4["target"] == "arrival")]
    for _, r in wh_fc.iterrows():
        lines.append(
            f"| {r['split']} | {r['model']} | {r['rmse']:.2f} | {r['pinball10']:.2f} | "
            f"{r['pinball50']:.2f} | {r['pinball90']:.2f} | {r['coverage']*100:.1f} |"
        )

    backtests = run_dir / "conformal_backtest"
    for bt_csv in sorted(backtests.glob("*/comparison_metrics.csv")):
        bt = pd.read_csv(bt_csv)
        bt_wh = bt[(bt["segment"] == "warehouse") & (bt["target"] == "arrival") & (bt["split"] == "chronological_validation")]
        if bt_wh.empty:
            continue
        lines += [
            "",
            f"### Rolling conformal P90 for `{bt_csv.parent.name}`",
            "",
            f"Warehouse arrival workload over {int(bt_wh['n'].max())} scored months.",
            "",
            "| Model | RMSE (hours) | P90 Coverage (%) | Interval Width (h) | Missed Peaks | False Alarms |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for _, r in bt_wh.iterrows():
            lines.append(
                f"| {r['model']} | {r['rmse_hours']:.2f} | {r['p90_coverage']*100:.1f} | "
                f"{r['interval_width_hours']:.1f} | {int(r['missed_peaks'])} | {int(r['false_alarms'])} |"
            )

    return "\n".join(lines) + "\n"


def verify_importable_histories(directory: Path) -> int:
    """Verify the manifest and read-only validation of each SQLite exchange file."""
    manifest = read(directory / "manifest.json")
    files = {Path(entry["path"]).name: entry["sha256"] for entry in manifest["files"]}
    sqlites = {path.name: path for path in directory.glob("*.sqlite")}
    if (
        manifest["contract"] != HISTORY_CONTRACT or not files
        or len(manifest["files"]) != manifest["exported_count"] or len(manifest["files"]) != len(files)
        or set(files) != set(sqlites)
    ):
        raise ValueError(f"SQLite exchange inventory differs from the manifest in {directory}")
    for name, path in sorted(sqlites.items()):
        if file_sha256(path) != files[name]:
            raise ValueError(f"Importable SQLite checksum mismatch: {name}")
        report = validate_history_source(path)
        if not report["valid"] or report["contract"] != HISTORY_CONTRACT:
            raise ValueError(f"Importable SQLite failed validation: {name}: {report['errors'][:3]}")
    return len(sqlites)


def export_selected(run_dir: Path, out: Path) -> None:
    """Package the exact validation winners and their frozen protocol for the app loader."""
    protocol_file = run_dir / "protocol.json"
    protocol = read(protocol_file)
    run_manifest = read(run_dir / "manifest.json")
    if protocol["quick"] or file_sha256(protocol_file) != run_manifest["protocol"]:
        raise ValueError("A verified full-run protocol is required to export checkpoints")
    selected = run_manifest["selected"]
    if set(selected) != {"ppo-0", "ppo-1", "dqn-0", "dqn-1"}:
        raise ValueError("The manifest must select all four learner variants")
    manifest = {
        "active_model": "ppo-1",
        "contract": run_manifest["contract"],
        "protocol": run_manifest["protocol"],
        "selected": selected,
    }
    buffer = BytesIO()
    with ZipFile(buffer, "w") as bundle:
        bundle.write(protocol_file, "protocol.json")
        bundle.writestr("manifest.json", json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        for selector, entry in selected.items():
            name = entry["file"]
            checkpoint = (run_dir / name).resolve(strict=True)
            family = [
                row for row in run_manifest["candidates"]
                if f"{row['algorithm']}-{int(row['enabled'])}" == selector
            ]
            if (
                not family or entry != min(family, key=lambda row: tuple(row["rank"]))
                or name != f"checkpoints/{checkpoint.name}" or not checkpoint.is_relative_to(run_dir)
                or entry["sha256"] != file_sha256(checkpoint)
            ):
                raise ValueError(f"Invalid validation winner for {selector}")
            bundle.write(checkpoint, name)
    with out.open("xb") as export:
        export.write(buffer.getbuffer())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DRL-Pridelogix reproducible evaluation & figure verifier")
    parser.add_argument("--run", type=Path, required=True, help="Completed study directory")
    parser.add_argument("--dataset", type=Path, help="Regenerated synthetic worlds containing bundle.json")
    parser.add_argument("--importable", type=Path, help="SQLite exchange directory with manifest.json")
    parser.add_argument("--skip-replay", action="store_true")
    parser.add_argument("--export", type=Path, help="New portable ZIP with the four validation-selected checkpoints")
    args = parser.parse_args(argv)
    if args.export is not None:
        if args.skip_replay:
            parser.error("--export requires held-out replay")
        if args.export.exists() or args.export.suffix.lower() != ".zip":
            parser.error("--export must be a new .zip path")

    run_dir = args.run.resolve(strict=True)
    verification = [f"- Verified {verify_checksums(run_dir)} SHA-256 checksums against the run manifest."]
    if args.skip_replay:
        verification.append("- Held-out checkpoint replays skipped by `--skip-replay`.")
    else:
        n_rep, digest_matches = replay_verify_heldout(run_dir, args.dataset)
        verification.append(
            f"- Matched {n_rep} normal and delay-storm rollouts on 48-hour breaches, staffing hours, "
            "and reward. Replays produced zero rejected actions."
        )
        if not digest_matches:
            verification.append(
                "- The regenerated bundle digest differs from the recorded digest. "
                "Loaded world manifests and replay results matched their checks."
            )

    # Verify frozen Pridelogix-App drop-in reference bundle
    app_bundle = load_frozen_reference()
    verification.append(
        f"- Verified the frozen app PPO+ reference for contract `{app_bundle['contract_id']}` "
        f"with checkpoint SHA-256 `{app_bundle['checkpoint_sha256']}`."
    )

    histories = args.importable or ROOT / "data" / "importable_sqlite"
    if args.importable is not None or args.export is not None or histories.is_dir():
        history_count = verify_importable_histories(histories)
        verification.append(f"- Validated {history_count} importable SQLite histories against their manifest.")
    else:
        verification.append("- SQLite validation skipped. The default history directory was unavailable.")

    figs = generate_figures(run_dir, run_dir / "figures")
    verification.append(f"- Generated {len(figs)} figures in the run's `figures/` directory.")
    if args.export is not None:
        export_selected(run_dir, args.export)
        verification.append(f"- Exported `{args.export.name}` with SHA-256 `{file_sha256(args.export)}`.")

    markdown = format_markdown_report(run_dir, verification)
    (run_dir / "evaluation_tables.md").write_text(markdown, encoding="utf-8")
    report_path = ROOT / "docs" / f"pridelogix-evaluation-{run_dir.name}.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(markdown, encoding="utf-8")
    print(f"[report] {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
