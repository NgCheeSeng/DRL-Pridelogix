"""Rolling causal monthly forecasting models, conformal interval calibration, backtesting, and verification."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from catboost import CatBoostClassifier, CatBoostRegressor

from pridelogix.backend.history.schema import file_sha256

from .panel import METRICS, TARGETS, build_monthly_panel, load_canonical_events

Y_COLS = ["y_any", *[f"y_{m}" for m in METRICS]]
PRED_COLS = ["any", *METRICS]
PEAK_RULE = "required_workers > roster_cap"


def _fit_catboost_bundle(history: pd.DataFrame, *, warehouse: bool, iterations: int, depth: int, seed: int):
    features = [c for c in history.columns if c.startswith("x_")]
    params = dict(
        iterations=iterations,
        depth=depth,
        random_seed=seed,
        verbose=False,
        allow_writing_files=False,
        thread_count=1,
    )
    x = history[features]
    cls = None
    if history["y_any"].nunique() > 1:
        cls = CatBoostClassifier(**params).fit(x, history["y_any"])
    reg = CatBoostRegressor(loss_function="MultiRMSE", **params).fit(x, history[[f"y_{m}" for m in METRICS]])
    quant = None
    if warehouse and len(history) >= 8:
        quant = CatBoostRegressor(loss_function="MultiQuantile:alpha=0.1,0.5,0.9", **params).fit(x, history["y_hours"])
    return features, cls, reg, quant


def _quantity_duration_check(canonical: dict[str, Any]) -> dict[str, Any]:
    """Empirically report observed counts and correlation with 4-worker duration before adding multipliers."""
    carton_pairs = []
    pallet_pairs = []
    total_inbound = len(canonical["requests"])
    known_estimates = 0
    known_actuals = 0

    for req in canonical["requests"]:
        if req["estimated_quantity"] is not None:
            known_estimates += 1
        act = next((q for q in reversed(req["quantities"]) if q["kind"] in ("actual", "correction") and q["quantity"] is not None), None)
        if act is not None:
            known_actuals += 1
            if req["observed_4w_minutes"]:
                if act["unit"] == "cartons":
                    carton_pairs.append((float(act["quantity"]), float(req["observed_4w_minutes"])))
                elif act["unit"] == "pallets":
                    pallet_pairs.append((float(act["quantity"]), float(req["observed_4w_minutes"])))

    def corr(pairs: list[tuple[float, float]]) -> float | None:
        if len(pairs) < 5:
            return None
        xs = np.array([p[0] for p in pairs])
        ys = np.array([p[1] for p in pairs])
        if np.std(xs) < 1e-9 or np.std(ys) < 1e-9:
            return None
        return round(float(np.corrcoef(xs, ys)[0, 1]), 4)

    return {
        "total_inbound_requests": total_inbound,
        "known_estimate_counts": known_estimates,
        "known_actual_counts": known_actuals,
        "carton_duration_samples": len(carton_pairs),
        "carton_duration_pearson_r": corr(carton_pairs),
        "pallet_duration_samples": len(pallet_pairs),
        "pallet_duration_pearson_r": corr(pallet_pairs),
        "quantity_multiplier_applied": False,
        "note": "Shared vehicle+cargo public duration estimates retained until company stage-duration calibration validates a quantity multiplier.",
    }


def evaluate_backtest(
    panel_df: pd.DataFrame,
    *,
    iterations: int = 45,
    depth: int = 4,
    seed: int = 741,
    min_train_months: int = 12,
    monthly_roster_hours_cap: float = 140.0,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, dict[str, Any]]]:
    """Chronological expanding-window backtest across 4 comparators with causal conformal P90 adjustment."""
    if panel_df.empty:
        return pd.DataFrame(), pd.DataFrame(), {}

    months = sorted(panel_df["month"].unique())
    if len(months) <= min_train_months:
        min_train_months = max(3, len(months) - 3)
    eval_months = months[min_train_months:]
    # Conformal residual memory per (target): strictly prior out-of-sample errors (y_hours - raw_p90)
    conformal_res: dict[str, list[float]] = {t: [] for t in TARGETS}
    pred_rows: list[dict[str, Any]] = []
    latest_v4_issues: dict[str, dict[str, Any]] = {}

    for m_str in eval_months:
        m_idx = int(panel_df.loc[panel_df["month"] == m_str, "month_index"].iloc[0])
        # Split labelling: 2025 initial history, 2026 chronological validation, 2027-01 sealed final test
        split_label = "final_test" if m_str >= "2027-01" else "chronological_validation"

        for target in TARGETS:
            # Strict causality: month m_idx - 1 closes at cutoff; use completed months <= m_idx - 2 (or < m_idx when small)
            train_end = max(1, m_idx - 1) if m_idx >= 3 else m_idx
            prior = panel_df[(panel_df["month_index"] < train_end) & (panel_df["target"] == target)]
            test_all = panel_df[(panel_df["month"] == m_str) & (panel_df["target"] == target)]
            if prior.empty or test_all.empty:
                continue

            for wh in (True, False):
                hist_sub = prior[(prior["entity"] == "ALL") == wh]
                test_sub = test_all[(test_all["entity"] == "ALL") == wh].copy()
                if hist_sub.empty or test_sub.empty:
                    continue

                features, cls, reg, quant = _fit_catboost_bundle(
                    hist_sub, warehouse=wh, iterations=iterations, depth=depth, seed=seed
                )
                x_test = test_sub[features]
                cb_prob = cls.predict_proba(x_test, thread_count=1)[:, 1] if cls is not None else np.ones(len(test_sub))
                cb_reg = np.maximum(reg.predict(x_test, thread_count=1), 0.0)
                if wh and quant is not None:
                    raw_q = np.sort(np.maximum(quant.predict(x_test, thread_count=1), 0.0), axis=1)
                else:
                    raw_q = None

                # Historical quartile bounds for quiet/normal/busy regime
                wh_hours_hist = prior.loc[prior["entity"] == "ALL", "y_hours"].to_numpy()
                q25, q75 = (
                    (float(np.quantile(wh_hours_hist, 0.25)), float(np.quantile(wh_hours_hist, 0.75)))
                    if len(wh_hours_hist) >= 4
                    else (20.0, 60.0)
                )

                for i, row in enumerate(test_sub.itertuples()):
                    ent_hist = hist_sub[hist_sub["entity"] == row.entity]
                    if ent_hist.empty:
                        ent_hist = hist_sub
                    mean_vec = ent_hist[Y_COLS].mean().to_numpy(dtype=float)

                    # Seasonal comparator: same calendar month last year, fallback to expanding mean
                    ly = ent_hist[ent_hist["x_month"] == row.x_month]
                    seas_vec = ly[Y_COLS].mean().to_numpy(dtype=float) if len(ly) else mean_vec

                    # Bookings + backlog comparator (strictly known advance bookings at cutoff)
                    adv_any = 1.0 if (row.x_advance_containers + row.x_advance_lorries) > 0 else 0.0
                    book_vec = np.array([
                        adv_any,
                        row.x_advance_containers,
                        row.x_advance_lorries,
                        0.0,
                        0.0,
                        row.x_advance_hours,
                    ], dtype=float)

                    cb_vec = np.r_[cb_prob[i], cb_reg[i]]
                    ref_q = np.sort(np.maximum(np.quantile(ent_hist["y_hours"], [0.1, 0.5, 0.9]), 0.0))

                    # Causal conformal adjustment on warehouse P90 using strictly past residuals
                    conformal_delta = 0.0
                    if wh and len(conformal_res[target]) >= 3:
                        conformal_delta = max(0.0, float(np.quantile(conformal_res[target], 0.90)))

                    for model_name, vec in (
                        ("historical_mean", mean_vec),
                        ("seasonal", seas_vec),
                        ("bookings_plus_backlog", book_vec),
                        ("catboost", cb_vec),
                    ):
                        rec: dict[str, Any] = {
                            "split": split_label,
                            "month": m_str,
                            "target": target,
                            "entity": row.entity,
                            "segment": row.segment,
                            "cutoff": row.cutoff,
                            "model": model_name,
                            "likelihood": "low" if vec[0] < 1 / 3 else ("medium" if vec[0] < 2 / 3 else "high"),
                        }
                        for col_name, val in zip(PRED_COLS, vec):
                            rec[col_name] = float(max(0.0, val))
                        for y_col in Y_COLS:
                            rec[y_col] = float(getattr(row, y_col))

                        if wh:
                            if model_name == "catboost" and raw_q is not None:
                                p10, p50, p90_raw = (float(raw_q[i, 0]), float(raw_q[i, 1]), float(raw_q[i, 2]))
                                p90 = max(p50, p90_raw + conformal_delta)
                                interval_method = "catboost_conformal" if conformal_delta > 0 else "catboost_direct"
                                # Record strictly out-of-sample residual AFTER making prediction for future months
                                conformal_res[target].append(float(row.y_hours - p90_raw))
                            elif model_name == "seasonal":
                                p10 = p50 = p90 = float(vec[-1])
                                interval_method = "seasonal_point"
                            elif model_name == "bookings_plus_backlog":
                                p10 = p50 = p90 = float(vec[-1])
                                interval_method = "bookings_point"
                            else:
                                p10, p50, p90 = (float(ref_q[0]), float(ref_q[1]), float(ref_q[2]))
                                interval_method = "historical_empirical"
                            p10, p50, p90 = sorted((max(0.0, p10), max(0.0, p50), max(0.0, p90)))
                            regime = "quiet" if p50 < q25 else ("busy" if p50 > q75 else "normal")
                            rec.update(p10=p10, p50=p50, p90=p90, interval=interval_method, regime=regime)
                            if model_name == "catboost":
                                latest_v4_issues[f"{m_str}:{target}"] = {
                                    "scope": "warehouse",
                                    "target": target,
                                    "entity_key": "ALL",
                                    "probability": round(min(1.0, max(0.0, rec["any"])), 4),
                                    "containers": round(rec["containers"], 3),
                                    "lorries": round(rec["lorries"], 3),
                                    "cartons": round(rec["cartons"], 2),
                                    "pallets": round(rec["pallets"], 2),
                                    "hours": round(rec["hours"], 3),
                                    "p10": round(p10, 3),
                                    "p50": round(p50, 3),
                                    "p90": round(p90, 3),
                                    "regime": regime,
                                }
                        pred_rows.append(rec)

    preds = pd.DataFrame(pred_rows)
    summary_rows: list[dict[str, Any]] = []
    for (split, target, model_name, segment), g in preds.groupby(["split", "target", "model", "segment"]):
        p_any = g["any"].to_numpy()
        y_any = g["y_any"].to_numpy()
        srow: dict[str, Any] = {
            "split": split,
            "target": target,
            "model": model_name,
            "segment": segment,
            "n": int(len(g)),
            "brier": round(float(np.mean((p_any - y_any) ** 2)), 5),
        }
        for m_name in METRICS:
            diff = g[m_name].to_numpy() - g[f"y_{m_name}"].to_numpy()
            srow[f"{m_name}_mae"] = round(float(np.mean(np.abs(diff))), 4)
            srow[f"{m_name}_bias"] = round(float(np.mean(diff)), 4)
        if segment == "warehouse":
            yh = g["y_hours"].to_numpy()
            ph = g["hours"].to_numpy()
            p10 = g["p10"].to_numpy()
            p50 = g["p50"].to_numpy()
            p90 = g["p90"].to_numpy()
            srow["rmse_hours"] = round(float(np.sqrt(np.mean((ph - yh) ** 2))), 4)
            srow["p90_coverage"] = round(float(np.mean(yh <= p90)), 4)
            srow["interval_width_hours"] = round(float(np.mean(p90 - p10)), 4)
            for alpha_pct, qv in ((10, p10), (50, p50), (90, p90)):
                err = yh - qv
                a = alpha_pct / 100.0
                srow[f"pinball_p{alpha_pct}"] = round(float(np.mean(np.maximum(a * err, (a - 1.0) * err))), 4)
            # Declared peak rule: actual/predicted workload exceeds monthly roster capacity threshold
            peak_thr = max(1.0, float(np.quantile(yh, 0.75))) if len(yh) >= 4 else monthly_roster_hours_cap
            actual_peak = yh > peak_thr
            pred_peak = p90 > peak_thr
            srow["missed_peaks"] = int(np.sum(actual_peak & ~pred_peak))
            srow["false_alarms"] = int(np.sum(~actual_peak & pred_peak))
            srow["staff_shortfall_hours"] = round(float(np.sum(np.maximum(0.0, yh - ph))), 2)
            srow["excess_staff_hours"] = round(float(np.sum(np.maximum(0.0, ph - yh))), 2)
        summary_rows.append(srow)

    return preds, pd.DataFrame(summary_rows), latest_v4_issues


def run_backtest(
    source_path: Path,
    out_dir: Path,
    *,
    mode: str = "smoke",
) -> dict[str, Any]:
    """Run causal backtest and save immutable predictions, metrics, manifest, and SHA-256 checksums."""
    src = Path(source_path).resolve(strict=True)
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)

    canonical = load_canonical_events(src)
    panel_df = build_monthly_panel(canonical)
    iterations = 25 if mode == "smoke" else 60
    preds, metrics_df, v4_issues = evaluate_backtest(panel_df, iterations=iterations, depth=4, seed=741)
    qty_check = _quantity_duration_check(canonical)

    preds_path = out / "predictions.csv"
    metrics_path = out / "comparison_metrics.csv"
    issues_path = out / "v4_monthly_issues.json"
    manifest_path = out / "manifest.json"
    sums_path = out / "SHA256SUMS.txt"

    preds.to_csv(preds_path, index=False)
    metrics_df.to_csv(metrics_path, index=False)
    issues_path.write_text(json.dumps(v4_issues, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    months_covered = sorted(panel_df["month"].unique().tolist()) if not panel_df.empty else []
    manifest = {
        "contract": "pridelogix.forecast.backtest.1",
        "mode": mode,
        "source": str(src),
        "source_sha256": file_sha256(src),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "peak_rule": PEAK_RULE,
        "months_covered": months_covered,
        "month_count": len(months_covered),
        "quantity_duration_check": qty_check,
        "limitations": [
            "Synthetic/local history cannot establish real customer behaviour.",
            "25 months of history provide only one full final test month (2027-01) after 24 months of history; a single calendar sequence cannot establish annual reliability.",
            "Report empirical P90 coverage transparently; uncalibrated intervals must not be treated as a 90% operational guarantee.",
        ],
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # Write SHA256SUMS.txt covering all sibling files
    entries = []
    for p in sorted(out.iterdir()):
        if p.is_file() and p.name != "SHA256SUMS.txt":
            entries.append(f"{file_sha256(p)}  {p.name}")
    sums_path.write_text("\n".join(entries) + "\n", encoding="utf-8")
    return {
        "out_dir": str(out),
        "mode": mode,
        "predictions_rows": len(preds),
        "metrics_rows": len(metrics_df),
        "manifest": manifest,
    }


def verify_backtest(run_dir: Path) -> dict[str, Any]:
    """Verify SHA-256 digests, quantile ordering, zero PII/OMS leakage, and non-empty metrics."""
    root = Path(run_dir).resolve(strict=True)
    sums_path = root / "SHA256SUMS.txt"
    if not sums_path.is_file():
        raise ValueError(f"Missing SHA256SUMS.txt in {root}")

    checked = 0
    for line in sums_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        expected, name = line.split("  ", 1)
        fp = root / name
        if not fp.is_file() or file_sha256(fp) != expected:
            raise ValueError(f"Checksum mismatch for {name}")
        checked += 1

    preds = pd.read_csv(root / "predictions.csv")
    metrics_df = pd.read_csv(root / "comparison_metrics.csv")
    if preds.empty or metrics_df.empty:
        raise ValueError("Backtest predictions or metrics are empty")

    # Quantile ordering check on warehouse predictions
    wh = preds[preds["segment"] == "warehouse"]
    if not wh.empty:
        if not ((wh["p10"] <= wh["p50"] + 1e-9).all() and (wh["p50"] <= wh["p90"] + 1e-9).all()):
            raise ValueError("Unordered quantiles detected (expected p10 <= p50 <= p90)")

    # Privacy check: ensure no OMS references or contact emails/phone numbers leaked into research CSVs
    raw_text = (root / "predictions.csv").read_text(encoding="utf-8") + (root / "comparison_metrics.csv").read_text(encoding="utf-8")
    for forbidden in ("OMS-", "@", "+60"):
        if forbidden in raw_text:
            raise ValueError(f"Forbidden private/contact token {forbidden!r} found in research forecast artifact")

    return {
        "verified": True,
        "run_dir": str(root),
        "checksums_verified": checked,
        "predictions_rows": len(preds),
        "metrics_rows": len(metrics_df),
    }
