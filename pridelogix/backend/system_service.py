"""Runtime status, local backup, operations log import, templates, and hot-plug DRL model management."""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from model.staffing.policy import (
    clear_policy_cache,
    inspect_checkpoint_archive,
    list_bundle_candidates,
    load_policy_bundle,
)
from pridelogix.backend.clock_engine import drain_due_events
from pridelogix.backend.crew_scheduler import SOLVER_NAME, solve_shift_schedule
from pridelogix.backend.database import backup, connect
from pridelogix.backend.forecasting import latest_formal_monthly_issue, publish_causal_monthly_forecasts
from pridelogix.backend.history.importer import HistoryValidationError, import_history
from pridelogix.backend.history.runtime import bump_change_version, get_state, set_state
from pridelogix.backend.history.schema import file_sha256, to_utc_iso
from pridelogix.backend.history.template import create_blank_template
from pridelogix.backend.paths import (
    ensure_database_layout,
    is_frozen,
    models_registry_dir,
    ppo_bundle_dir,
    template_sqlite_path,
)
from pridelogix.backend.staffing_service import load_verified_transferred_ppo, resolve_active_model_config
from pridelogix.backend.transactions import write_transaction

MAX_MODEL_ZIP_BYTES = 250 * 1024 * 1024  # 250 MB upper bound for multi-checkpoint bundles


def ensure_blank_template(db_path: Path) -> Path:
    """Ensure a clean blank operations-log template exists inside `<db_dir>/templates/`."""
    layout = ensure_database_layout(db_path.resolve().parent)
    tpl = layout["template"]
    if not tpl.is_file():
        create_blank_template(tpl, overwrite=True)
    return tpl


def _sanitize_slug(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", raw.strip().lower()).strip("-_")[:48]
    if not cleaned:
        cleaned = "custom-model"
    if cleaned in ("builtin", "env", "default"):
        cleaned = f"custom-{cleaned}"
    return cleaned


def _run_policy_smoke_test(bundle: dict[str, Any]) -> dict[str, Any]:
    """Run deterministic COMMIT and REVISE forward passes to prove a hot-plugged model executes safely."""
    max_hc = int(bundle["max_headcount"])
    high_c = min(7, max_hc)
    low_c = min(2, high_c)
    obs_c = {name: 0.0 for name in bundle["features"]}
    obs_c.update(
        phase=0.0,
        weekday=0.0,
        month=12.0,
        hours=10.0,
        cap=float(high_c),
        limit=float(high_c),
        today_containers=2.0,
        today_lorries=1.0,
        today_hours=11.5,
        est_fixed=55.0,
        est_work=410.0,
        oldest_slack=1440.0,
        monthly_containers=34.0,
        monthly_lorries=37.0,
        monthly_p50=195.0,
        monthly_p90=260.0,
        busy=1.0,
        remaining_days=20.0,
    )
    if "min_bound" in obs_c:
        obs_c["min_bound"] = float(low_c)
    if "reserve_pool" in obs_c:
        obs_c["reserve_pool"] = 2.0

    act_c = int(bundle["choose"](bundle["policy"], obs_c, low_c, high_c))

    high_r = min(2, max_hc)
    obs_r = dict(obs_c)
    obs_r.update(
        phase=1.0,
        disclosed=1.0,
        committed=float(act_c),
        attending=float(max(0, act_c - 1)),
        absent=1.0,
        offered=float(high_r),
        limit=float(high_r),
    )
    if "min_bound" in obs_r:
        obs_r["min_bound"] = 0.0
    act_r = int(bundle["choose"](bundle["policy"], obs_r, 0, high_r))
    return {"commit_action": act_c, "revise_action": act_r}


def get_system_status(
    db_path: Path,
    now_myt: datetime,
    *,
    writes_enabled: bool = True,
    instance_id: str | None = None,
    can_shutdown: bool = False,
) -> dict[str, Any]:
    from pridelogix.backend.history.runtime import read_runtime_status

    runtime = read_runtime_status(db_path, now_myt)
    try:
        bundle = load_verified_transferred_ppo(db_path=db_path)
        policy_info: dict[str, Any] = {
            "status": "verified",
            "active": bundle["short_name"],
            "label": bundle["label"],
            "tag": bundle["tag"],
            "algorithm": bundle["algorithm"],
            "selector": bundle["selector"],
            "contract_id": bundle["contract_id"],
            "source": bundle["source"],
            "bundle_id": bundle["bundle_id"],
            "use_forecast": bundle["use_forecast"],
            "checkpoint_sha256": bundle["checkpoint_sha256"],
            "protocol_sha256": bundle["protocol_sha256"],
            "bundle_dir": bundle["bundle_dir"],
        }
    except Exception as exc:
        policy_info = {
            "status": "fallback",
            "active": "booking-only",
            "label": "Booking estimate fallback (DRL policy unavailable)",
            "detail": str(exc),
            "bundle_dir": str(ppo_bundle_dir()),
        }

    try:
        probe = solve_shift_schedule([], 4, shift_minutes=600, time_budget_s=0.2)
        solver_info = {"name": SOLVER_NAME, "status": "ready" if probe.verified else "degraded"}
    except Exception as exc:
        solver_info = {"name": SOLVER_NAME, "status": "error", "detail": str(exc)}

    fc_issue = latest_formal_monthly_issue(db_path, now_myt.strftime("%Y-%m"), now_myt)
    forecast_info = (
        {
            "status": "available",
            "issue_id": fc_issue["id"],
            "model": fc_issue["model"],
            "target_month": fc_issue["target_month"],
            "cutoff": fc_issue["cutoff"],
        }
        if fc_issue
        else {"status": "awaiting_operations_log", "target_month": now_myt.strftime("%Y-%m")}
    )

    with closing(connect(db_path, readonly=True)) as conn:
        imports = [
            {
                "dataset_id": r[0],
                "content_digest": r[1],
                "source_name": r[2],
                "status": r[3],
                "imported_at": r[4],
                "summary": json.loads(r[5]),
            }
            for r in conn.execute(
                "SELECT dataset_id, content_digest, source_name, status, imported_at, summary FROM import_journal ORDER BY imported_at DESC LIMIT 10"
            )
        ]

    return {
        "app_name": "PrideLogix",
        "instance_id": instance_id,
        "packaged": is_frozen(),
        "writes_enabled": writes_enabled,
        "can_shutdown": can_shutdown,
        "db_path": str(db_path.resolve()),
        "template_available": template_sqlite_path(db_path.resolve().parent).is_file(),
        "runtime": runtime,
        "policy": policy_info,
        "solver": solver_info,
        "forecast": forecast_info,
        "imports": imports,
    }


def list_installed_models(db_path: Path) -> dict[str, Any]:
    """Return active DRL policy metadata and every available built-in / hot-plugged model bundle."""
    db_dir = db_path.resolve().parent
    reg_dir = models_registry_dir(db_dir)
    reg_dir.mkdir(parents=True, exist_ok=True)

    active_cfg = resolve_active_model_config(db_path)
    try:
        active_loaded = load_verified_transferred_ppo(db_path=db_path)
        active_info: dict[str, Any] = {
            "status": "verified",
            "source": active_loaded["source"],
            "bundle_id": active_loaded["bundle_id"],
            "selector": active_loaded["selector"],
            "short_name": active_loaded["short_name"],
            "label": active_loaded["label"],
            "tag": active_loaded["tag"],
            "algorithm": active_loaded["algorithm"],
            "use_forecast": active_loaded["use_forecast"],
            "contract_id": active_loaded["contract_id"],
            "checkpoint_sha256": active_loaded["checkpoint_sha256"],
            "bundle_dir": active_loaded["bundle_dir"],
        }
    except Exception as exc:
        active_info = {
            "status": "error",
            "source": active_cfg["source"],
            "bundle_id": active_cfg["bundle_id"],
            "selector": active_cfg["selector"],
            "short_name": "booking-only",
            "label": f"Fallback ({exc})",
            "tag": None,
            "algorithm": None,
            "use_forecast": False,
            "contract_id": None,
            "checkpoint_sha256": None,
            "bundle_dir": str(active_cfg["bundle_dir"]),
        }

    bundles: list[dict[str, Any]] = []

    def _inspect_bundle_dir(bundle_id: str, source: str, path: Path, removable: bool) -> dict[str, Any]:
        is_active_bundle = active_info["bundle_id"] == bundle_id and active_info["source"] == source
        try:
            cands = list_bundle_candidates(path)
            enriched = [
                {
                    **c,
                    "is_active": bool(
                        is_active_bundle
                        and active_info["status"] == "verified"
                        and (c["selector"] == active_info["selector"] or c["tag"] == active_info["tag"])
                    ),
                }
                for c in cands
            ]
            contract_id = enriched[0]["contract_id"] if enriched else None
            return {
                "bundle_id": bundle_id,
                "source": source,
                "path": str(path),
                "removable": removable,
                "is_active": is_active_bundle,
                "contract_id": contract_id,
                "candidates": enriched,
                "error": None if enriched else "No valid checkpoint files found in manifest.json",
            }
        except Exception as exc:
            return {
                "bundle_id": bundle_id,
                "source": source,
                "path": str(path),
                "removable": removable,
                "is_active": is_active_bundle,
                "contract_id": None,
                "candidates": [],
                "error": str(exc),
            }

    if os.environ.get("PRIDELOGIX_PPO_RUN"):
        bundles.append(_inspect_bundle_dir("env", "env", Path(os.environ["PRIDELOGIX_PPO_RUN"]).resolve(), False))

    bundles.append(_inspect_bundle_dir("builtin", "builtin", ppo_bundle_dir(), False))

    if reg_dir.is_dir():
        for entry in sorted(reg_dir.iterdir(), key=lambda p: p.name.lower()):
            if entry.is_dir() and (entry / "manifest.json").is_file():
                bundles.append(_inspect_bundle_dir(entry.name, "custom", entry.resolve(), True))

    return {
        "models_dir": str(reg_dir),
        "env_override": bool(os.environ.get("PRIDELOGIX_PPO_RUN")),
        "active": active_info,
        "bundles": bundles,
    }


def install_model_bundle_bytes(
    db_path: Path,
    filename: str,
    content: bytes,
    now_myt: datetime,
    *,
    activate: bool = True,
) -> dict[str, Any]:
    """Validate and hot-install either a full DRL bundle `.zip` or a standalone SB3 checkpoint `.zip`."""
    if not content:
        raise ValueError("Uploaded model file is empty.")
    if len(content) > MAX_MODEL_ZIP_BYTES:
        raise ValueError("Uploaded model archive exceeds the 250 MB safety limit.")

    safe_name = Path(filename or "model.zip").name
    raw_stem = Path(safe_name).stem or "custom-model"
    now_utc = to_utc_iso(now_myt)

    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as exc:
        raise ValueError("Uploaded file is not a valid .zip archive.") from exc

    with zf:
        safe_members: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
        for info in zf.infolist():
            norm = info.filename.replace("\\", "/")
            if not norm or norm.endswith("/"):
                continue
            posix = PurePosixPath(norm)
            if posix.is_absolute() or ".." in posix.parts or (posix.parts and ":" in posix.parts[0]):
                raise ValueError(f"Unsafe archive member path rejected: {info.filename!r}")
            if posix.parts[0] == "__MACOSX" or posix.name == ".DS_Store":
                continue
            safe_members.append((info, posix))

        if not safe_members:
            raise ValueError("Uploaded .zip archive contains no files.")

        top_files = {p.name for _, p in safe_members if len(p.parts) == 1}
        manifest_paths = sorted(
            (p for _, p in safe_members if p.name == "manifest.json" and len(p.parts) <= 2),
            key=lambda p: len(p.parts),
        )

        with tempfile.TemporaryDirectory(prefix="pridelogix-model-stage-") as tmp:
            staged = Path(tmp) / "bundle"
            staged.mkdir(parents=True, exist_ok=True)
            suggested_name = raw_stem

            if manifest_paths:
                m_path = manifest_paths[0]
                prefix_parts = m_path.parts[:-1]
                if prefix_parts:
                    suggested_name = prefix_parts[0]
                for info, posix in safe_members:
                    if prefix_parts and posix.parts[: len(prefix_parts)] != prefix_parts:
                        continue
                    rel_parts = posix.parts[len(prefix_parts) :]
                    if not rel_parts:
                        continue
                    dst = (staged / Path(*rel_parts)).resolve()
                    if not dst.is_relative_to(staged.resolve()):
                        raise ValueError(f"Unsafe extraction target rejected: {info.filename!r}")
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src_f, dst.open("wb") as out_f:
                        shutil.copyfileobj(src_f, out_f)
            elif "data" in top_files and "policy.pth" in top_files:
                # Standalone SB3 MaskablePPO or DQN checkpoint .zip
                ckpt_dir = staged / "checkpoints"
                ckpt_dir.mkdir(parents=True, exist_ok=True)
                ckpt_slug = _sanitize_slug(raw_stem)
                ckpt_path = ckpt_dir / f"{ckpt_slug}.zip"
                ckpt_path.write_bytes(content)

                inspected = inspect_checkpoint_archive(ckpt_path)
                lower_stem = raw_stem.lower()
                use_fc = ("-off" not in lower_stem) and ("_off" not in lower_stem)
                sel_key = f"{inspected['algorithm']}-{'on' if use_fc else 'off'}"
                manifest_payload = {
                    "contract": inspected["contract_id"],
                    "active_model": sel_key,
                    "uploaded_filename": safe_name,
                    "uploaded_at": now_utc,
                    "selected": {
                        sel_key: {
                            "algorithm": inspected["algorithm"],
                            "use_forecast": use_fc,
                            "enabled": use_fc,
                            "file": f"checkpoints/{ckpt_slug}.zip",
                            "sha256": inspected["sha256"],
                            "tag": raw_stem,
                        }
                    },
                }
                (staged / "manifest.json").write_text(
                    json.dumps(manifest_payload, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8",
                )
            else:
                raise ValueError(
                    "Uploaded .zip must be either a PrideLogix model bundle (manifest.json + checkpoints/*.zip) "
                    "or a standalone SB3 MaskablePPO / DQN checkpoint .zip."
                )

            # Strictly verify integrity, observation/action contract, AND live forward pass before installing
            loaded = load_policy_bundle(staged)
            smoke = _run_policy_smoke_test(loaded)

            reg_dir = models_registry_dir(db_path.resolve().parent)
            reg_dir.mkdir(parents=True, exist_ok=True)

            base_slug = _sanitize_slug(suggested_name)
            bundle_id = base_slug
            dest = (reg_dir / bundle_id).resolve()
            if dest.exists():
                existing_same = False
                try:
                    existing_cands = list_bundle_candidates(dest)
                    existing_same = any(c["sha256"] == loaded["checkpoint_sha256"] for c in existing_cands)
                except Exception:
                    existing_same = False
                if not existing_same:
                    bundle_id = f"{base_slug}-{loaded['checkpoint_sha256'][:6]}"
                    dest = (reg_dir / bundle_id).resolve()

            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(staged, dest)

    clear_policy_cache()

    activated = False
    change_version: int | None = None
    if activate and not os.environ.get("PRIDELOGIX_PPO_RUN"):
        with write_transaction(db_path) as conn:
            set_state(
                conn,
                "active_model",
                {
                    "bundle_id": bundle_id,
                    "selector": loaded["selector"],
                    "tag": loaded["tag"],
                    "installed_at": now_utc,
                    "activated_at": now_utc,
                },
                now_utc,
            )
            change_version = bump_change_version(conn, now_myt, f"model_activated:{bundle_id}:{loaded['selector']}")
        refreshed = drain_due_events(db_path, now_myt)
        change_version = refreshed["status"]["change_version"] or change_version
        activated = True

    return {
        "status": "installed",
        "bundle_id": bundle_id,
        "activated": activated,
        "selector": loaded["selector"],
        "short_name": loaded["short_name"],
        "label": loaded["label"],
        "tag": loaded["tag"],
        "algorithm": loaded["algorithm"],
        "contract_id": loaded["contract_id"],
        "checkpoint_sha256": loaded["checkpoint_sha256"],
        "candidates_count": len(loaded["available_models"]),
        "smoke_test": smoke,
        "change_version": change_version,
    }


def activate_model(
    db_path: Path,
    bundle_id: str,
    selector: str | None,
    now_myt: datetime,
) -> dict[str, Any]:
    """Hot-swap the active DRL staffing model without restarting the server."""
    if os.environ.get("PRIDELOGIX_PPO_RUN"):
        raise ValueError("Active model is locked by the PRIDELOGIX_PPO_RUN environment variable.")

    if bundle_id == "builtin":
        target = ppo_bundle_dir()
    else:
        reg_dir = models_registry_dir(db_path.resolve().parent).resolve()
        target = (reg_dir / bundle_id).resolve()
        if not target.is_relative_to(reg_dir) or target == reg_dir or not target.is_dir():
            raise ValueError(f"Model bundle {bundle_id!r} was not found in {reg_dir}.")

    clear_policy_cache()
    loaded = load_policy_bundle(target, selector=selector)
    smoke = _run_policy_smoke_test(loaded)
    now_utc = to_utc_iso(now_myt)

    with write_transaction(db_path) as conn:
        set_state(
            conn,
            "active_model",
            {
                "bundle_id": bundle_id,
                "selector": loaded["selector"],
                "tag": loaded["tag"],
                "activated_at": now_utc,
            },
            now_utc,
        )
        change_version = bump_change_version(conn, now_myt, f"model_activated:{bundle_id}:{loaded['selector']}")

    refreshed = drain_due_events(db_path, now_myt)
    return {
        "status": "activated",
        "bundle_id": bundle_id,
        "selector": loaded["selector"],
        "short_name": loaded["short_name"],
        "label": loaded["label"],
        "tag": loaded["tag"],
        "algorithm": loaded["algorithm"],
        "contract_id": loaded["contract_id"],
        "checkpoint_sha256": loaded["checkpoint_sha256"],
        "smoke_test": smoke,
        "change_version": refreshed["status"]["change_version"] or change_version,
    }


def delete_model_bundle(db_path: Path, bundle_id: str, now_myt: datetime) -> dict[str, Any]:
    """Remove a custom hot-plugged model bundle, automatically falling back to built-in if active."""
    if bundle_id in ("builtin", "env"):
        raise ValueError("The built-in default model bundle cannot be deleted.")

    reg_dir = models_registry_dir(db_path.resolve().parent).resolve()
    target = (reg_dir / bundle_id).resolve()
    if not target.is_relative_to(reg_dir) or target == reg_dir or not target.is_dir():
        raise ValueError(f"Model bundle {bundle_id!r} was not found.")

    shutil.rmtree(target)
    clear_policy_cache()

    now_utc = to_utc_iso(now_myt)
    fell_back = False
    with write_transaction(db_path) as conn:
        cur = get_state(conn, "active_model", None)
        if isinstance(cur, dict) and cur.get("bundle_id") == bundle_id:
            set_state(
                conn,
                "active_model",
                {"bundle_id": "builtin", "selector": None, "activated_at": now_utc},
                now_utc,
            )
            fell_back = True
        change_version = bump_change_version(conn, now_myt, f"model_deleted:{bundle_id}")

    return {
        "status": "deleted",
        "deleted_bundle_id": bundle_id,
        "fell_back_to_builtin": fell_back,
        "change_version": change_version,
    }


def create_local_backup(db_path: Path) -> dict[str, Any]:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    layout = ensure_database_layout(db_path.resolve().parent)
    target = layout["backups"] / f"{db_path.stem}-{ts}.sqlite"
    backup(db_path, target)
    return {
        "status": "created",
        "backup_path": str(target),
        "sha256": file_sha256(target),
        "size_bytes": target.stat().st_size,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def import_history_file(db_path: Path, source_path: Path, now_myt: datetime) -> dict[str, Any]:
    """Validate, import operations log, publish causal monthly forecasts, and refresh DRL staffing decisions."""
    try:
        result = import_history(source_path, db_path, now=now_myt)
    except HistoryValidationError as error:
        return {"status": "invalid", "validation": error.report}
    validation = result.pop("validation")
    change_version = result.pop("change_version")

    # Immediately publish causal monthly forecasts from the imported operations so the DRL policy runs live
    published = publish_causal_monthly_forecasts(db_path, now_myt, months_ahead=2)
    refreshed = drain_due_events(db_path, now_myt)
    return {
        "status": result["status"],
        "result": result,
        "validation": validation,
        "forecasts_published": published,
        "clock_actions": refreshed["actions_taken"],
        "change_version": refreshed["status"]["change_version"] or change_version,
    }


def import_history_bytes(db_path: Path, filename: str, content: bytes, now_myt: datetime) -> dict[str, Any]:
    safe_name = Path(filename).name or "operations-log.sqlite"
    with tempfile.TemporaryDirectory(prefix="pridelogix-upload-") as tmp:
        staged = Path(tmp) / safe_name
        staged.write_bytes(content)
        outcome = import_history_file(db_path, staged, now_myt)
        if outcome["status"] == "applied":
            layout = ensure_database_layout(db_path.resolve().parent)
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            archived = layout["imports"] / f"{ts}-{safe_name}"
            shutil.copy2(staged, archived)
            outcome["archived_path"] = str(archived)
        return outcome
