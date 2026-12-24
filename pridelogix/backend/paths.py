"""Single authoritative path resolver for PrideLogix App (source & PyInstaller frozen modes).

Keeps the operational database, backups, imported operations logs, blank templates, and logs
structured directly under `<SystemFolder>/database/` unless overridden by `--data-dir` or
`PRIDELOGIX_DATA_DIR`.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"))


def bundle_root() -> Path:
    """Read-only code & bundled assets root (`sys._MEIPASS` in frozen mode, repo root in source mode)."""
    if is_frozen():
        return Path(sys._MEIPASS).resolve()
    return Path(__file__).resolve().parents[2]


def app_root() -> Path:
    """Writable system folder root (folder containing `PrideLogix.exe` when frozen, else project root)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def frontend_dist_dir() -> Path:
    root = bundle_root()
    for cand in (root / "pridelogix" / "frontend" / "dist", root / "frontend_dist"):
        if (cand / "index.html").is_file():
            return cand
    return root / "pridelogix" / "frontend" / "dist"


def ppo_bundle_dir() -> Path:
    env = os.environ.get("PRIDELOGIX_PPO_RUN")
    if env:
        return Path(env).resolve()
    return bundle_root() / "model" / "artifacts" / "ppo-plus"


def models_registry_dir(data_dir: Path | None = None) -> Path:
    """Writable directory holding hot-plugged DRL model bundles (`<database>/models/`)."""
    base = (data_dir or default_user_data_dir()).resolve()
    return base / "models"


def default_user_data_dir() -> Path:
    """Default operational database directory under `<SystemFolder>/database/`."""
    override = os.environ.get("PRIDELOGIX_DATA_DIR")
    if override:
        return Path(override).resolve()
    return (app_root() / "database").resolve()


def template_sqlite_path(data_dir: Path | None = None) -> Path:
    base = (data_dir or default_user_data_dir()).resolve()
    candidate = base / "templates" / "PrideLogix-operations-log-template.sqlite"
    if candidate.is_file():
        return candidate
    if is_frozen():
        bundled = app_root() / "handoff" / "PrideLogix-history-template.sqlite"
        if bundled.is_file():
            return bundled
    return candidate


def ensure_database_layout(data_dir: Path | None = None) -> dict[str, Path]:
    """Create the structured database directory tree inside the system folder.

    Falls back to `%LOCALAPPDATA%\\PrideLogix\\database` if `data_dir` was not explicitly
    supplied and `<AppFolder>\\database` is read-only (e.g., extracted under Program Files).
    """
    base = (data_dir or default_user_data_dir()).resolve()
    try:
        base.mkdir(parents=True, exist_ok=True)
        probe = base / ".write_probe"
        probe.write_text("", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except PermissionError:
        if data_dir is not None or os.environ.get("PRIDELOGIX_DATA_DIR"):
            raise
        local_app = os.environ.get("LOCALAPPDATA")
        base = (Path(local_app) / "PrideLogix" / "database" if local_app else Path.home() / ".pridelogix" / "database").resolve()

    dirs = {
        "root": base,
        "backups": base / "backups",
        "imports": base / "imports",
        "models": base / "models",
        "templates": base / "templates",
        "logs": base / "logs",
    }
    for folder in dirs.values():
        folder.mkdir(parents=True, exist_ok=True)
    dirs["db"] = base / "schedule.db"
    dirs["template"] = dirs["templates"] / "PrideLogix-operations-log-template.sqlite"
    return dirs
