"""Standalone Windows desktop launcher for PrideLogix (dev & PyInstaller frozen modes).

- Binds strictly to loopback `127.0.0.1`.
- Uses per-user writable data dir (`%LOCALAPPDATA%\\PrideLogix\\data` or `--data-dir`/`PRIDELOGIX_DATA_DIR`),
  never writing into the read-only distribution folder.
- Enforces single-instance ownership per database via verified identity lockfile.
- Waits for server readiness & migrations before opening the browser.
- Provides `--check-inference` for deterministic real PPO+ / CP-SAT parity verification inside the bundle.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pridelogix.backend.clock_engine import drain_due_events
from pridelogix.backend.crew_scheduler import SOLVER_NAME, job_from_vehicle, solve_shift_schedule
from pridelogix.backend.database import digest, initialize
from pridelogix.backend.forecasting import publish_causal_monthly_forecasts
from pridelogix.backend.history import import_history
from pridelogix.backend.history.schema import LOCAL_TZ
from pridelogix.backend.history.template import create_blank_template
from pridelogix.backend.paths import default_user_data_dir, ensure_database_layout, is_frozen, ppo_bundle_dir
from pridelogix.backend.staffing_service import load_verified_transferred_ppo


def _setup_logging(log_dir: Path) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "pridelogix.log"
    logger = logging.getLogger("pridelogix.launcher")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(fh)
    return logger


_LOOPBACK_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _probe_json(url: str, timeout: float = 1.5) -> dict[str, Any] | None:
    try:
        with _LOOPBACK_OPENER.open(url, timeout=timeout) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    return None


def _is_port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def pick_loopback_port(preferred: int = 8000) -> int:
    if preferred > 0 and _is_port_free("127.0.0.1", preferred):
        return preferred
    for candidate in range(max(8001, preferred + 1), max(8001, preferred + 1) + 40):
        if _is_port_free("127.0.0.1", candidate):
            return candidate
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def check_existing_instance(lock_path: Path, db_path: Path) -> dict[str, Any] | None:
    """Return running instance info ONLY if verified as PrideLogix owning the exact same DB."""
    if not lock_path.is_file():
        return None
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        port = int(lock["port"])
        expected_id = str(lock["instance_id"])
    except (OSError, ValueError, KeyError, TypeError):
        return None

    ident = _probe_json(f"http://127.0.0.1:{port}/api/v1/system/identity", timeout=1.5)
    if (
        ident
        and ident.get("app_name") == "PrideLogix"
        and ident.get("instance_id") == expected_id
        and Path(str(ident.get("db_path", ""))).resolve() == db_path.resolve()
    ):
        return {"url": f"http://127.0.0.1:{port}", "port": port, "instance_id": expected_id, "pid": lock.get("pid")}
    return None


def run_known_input_inference_check(
    model_dir: Path | None = None,
    selector: str | None = None,
) -> dict[str, Any]:
    """Run a deterministic real DRL forward pass + OR-Tools CP-SAT check using the app's own loaders."""
    bundle = load_verified_transferred_ppo(model_dir, selector=selector)
    features = list(bundle["features"])

    # Known deterministic observation vector matching a busy Monday COMMIT cutoff
    known_obs = {name: 0.0 for name in features}
    known_obs.update(
        {
            "phase": 0.0,
            "weekday": 0.0,
            "month": 12.0,
            "hours": 10.0,
            "cap": 7.0,
            "limit": 7.0,
            "backlog_fixed": 40.0,
            "backlog_work": 320.0,
            "today_containers": 2.0,
            "today_lorries": 1.0,
            "today_hours": 11.5,
            "est_fixed": 55.0,
            "est_work": 410.0,
            "oldest_slack": 1440.0,
            "monthly_containers": 34.2,
            "monthly_lorries": 37.0,
            "monthly_p50": 195.1,
            "monthly_p90": 263.4,
            "busy": 1.0,
            "quiet": 0.0,
            "remaining_days": 20.0,
        }
    )
    if "min_bound" in known_obs:
        known_obs["min_bound"] = 2.0
    if "reserve_pool" in known_obs:
        known_obs["reserve_pool"] = 2.0

    action = int(bundle["choose"](bundle["policy"], known_obs, 2, 7))

    # Also verify OR-Tools CP-SAT native solve inside the frozen bundle
    jobs = [
        job_from_vehicle("CHK-1", "container", "40ft", "loose", earliest_min=0, deadline_min=600, submitted_order=0),
        job_from_vehicle("CHK-2", "lorry", "truck_lorry", "palletised", earliest_min=60, deadline_min=600, submitted_order=1),
    ]
    cp = solve_shift_schedule(jobs, action, shift_minutes=600, time_budget_s=1.0)
    return {
        "packaged": is_frozen(),
        "ppo_bundle_dir": str(bundle["bundle_dir"]),
        "algorithm": bundle["algorithm"],
        "short_name": bundle["short_name"],
        "tag": bundle["tag"],
        "contract_id": bundle["contract_id"],
        "checkpoint_sha256": bundle["checkpoint_sha256"],
        "protocol_sha256": bundle["protocol_sha256"],
        "obs_digest": digest(known_obs),
        "recommended_workers": action,
        "solver": SOLVER_NAME,
        "solver_feasible": cp.feasible,
        "solver_verified": cp.verified,
        "solver_status": cp.solver_status,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="PrideLogix", description="PrideLogix offline inbound booking & staffing workspace")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--import-history", type=Path, default=None)
    parser.add_argument("--model-dir", type=Path, default=None)
    parser.add_argument("--model-selector", type=str, default=None)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--check-inference", action="store_true")
    parser.add_argument("--ready-file", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.check_inference:
        result = run_known_input_inference_check(args.model_dir, args.model_selector)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0

    if args.host not in ("127.0.0.1", "localhost"):
        print(json.dumps({"error": "PrideLogix binds only to local loopback (127.0.0.1)."}), file=sys.stderr)
        return 2

    layout = ensure_database_layout(args.data_dir or default_user_data_dir())
    data_dir = layout["root"]
    db_path = layout["db"]
    lock_path = data_dir / "pridelogix.instance.json"
    logger = _setup_logging(layout["logs"])

    # 1. Single-instance check before touching DB or starting uvicorn
    existing = check_existing_instance(lock_path, db_path)
    if existing is not None:
        logger.info("Reopening existing verified PrideLogix instance at %s", existing["url"])
        if not args.no_browser:
            webbrowser.open(existing["url"])
        print(json.dumps({"status": "already_running", **existing}), flush=True)
        return 0

    # 2. Initialize plain structured DB + blank operations log template (never overwrites existing data)
    os.environ["PRIDELOGIX_DB"] = str(db_path)
    initialize(db_path, allow_populated=True)
    if not layout["template"].is_file():
        create_blank_template(layout["template"], overwrite=True)
    now_myt = datetime.now(LOCAL_TZ)
    if args.import_history is not None:
        imp = import_history(args.import_history, db_path, now=now_myt)
        logger.info("Operations log import completed: dataset=%s status=%s", imp.get("dataset_id"), imp.get("status"))
        published = publish_causal_monthly_forecasts(db_path, now_myt, months_ahead=2)
        logger.info("Published %d causal monthly forecast issue(s) for PPO+", len(published))

    # Run initial clock recovery before serving
    drain_due_events(db_path, now_myt)

    # 3. Pick loopback port & boot Uvicorn with clean shutdown hook
    chosen_port = pick_loopback_port(args.port)
    instance_id = f"plx-{uuid4().hex[:12]}"
    url = f"http://127.0.0.1:{chosen_port}"

    import uvicorn
    from website_deployment.web import create_app

    server_holder: dict[str, Any] = {}

    def request_shutdown():
        srv = server_holder.get("server")
        if srv is not None:
            srv.should_exit = True

    app = create_app(db_path, daily_refresh=True, instance_id=instance_id, shutdown_hook=request_shutdown)
    config = uvicorn.Config(app, host="127.0.0.1", port=chosen_port, log_level="warning")
    server = uvicorn.Server(config)
    server_holder["server"] = server

    def _on_signal(_signum, _frame):
        server.should_exit = True

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    def _watch_ready():
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline and not server.should_exit:
            hc = _probe_json(f"{url}/health", timeout=1.0)
            if hc and hc.get("status") == "ok":
                lock_payload = {
                    "app_name": "PrideLogix",
                    "pid": os.getpid(),
                    "port": chosen_port,
                    "url": url,
                    "instance_id": instance_id,
                    "db_path": str(db_path),
                    "packaged": is_frozen(),
                }
                lock_path.write_text(json.dumps(lock_payload, indent=2) + "\n", encoding="utf-8")
                if args.ready_file is not None:
                    args.ready_file.parent.mkdir(parents=True, exist_ok=True)
                    args.ready_file.write_text(json.dumps(lock_payload, indent=2) + "\n", encoding="utf-8")
                logger.info("PrideLogix ready at %s (db=%s)", url, db_path)
                print(json.dumps({"status": "ready", **lock_payload}), flush=True)
                if not args.no_browser:
                    webbrowser.open(url)
                return
            time.sleep(0.2)

    watcher = threading.Thread(target=_watch_ready, daemon=True)
    watcher.start()
    try:
        server.run()
    finally:
        try:
            if lock_path.is_file():
                cur = json.loads(lock_path.read_text(encoding="utf-8"))
                if cur.get("instance_id") == instance_id:
                    lock_path.unlink(missing_ok=True)
        except Exception:
            pass
        logger.info("PrideLogix stopped cleanly")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        import traceback
        traceback.print_exc()
        if is_frozen() and sys.stdin and sys.stdin.isatty():
            print(f"\nPrideLogix encountered an error during startup: {exc}", file=sys.stderr)
            input("Press Enter to close this window...")
        raise SystemExit(1)
