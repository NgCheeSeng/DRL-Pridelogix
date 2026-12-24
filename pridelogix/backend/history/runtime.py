"""Warehouse change notifications and durable clock state shared by readers and writers."""
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
from typing import Any

from ..database import connect, encode
from .schema import LOCAL_TZ, to_utc_iso


def get_state(conn, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value FROM runtime_state WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def set_state(conn, key: str, value: Any, now_utc: str) -> None:
    conn.execute(
        """INSERT INTO runtime_state(key, value, updated_at) VALUES (?, ?, ?)
           ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
        (key, encode(value), now_utc),
    )


def bump_change_version(conn, now: datetime, reason: str) -> int:
    """Increment monotonic invalidation counter inside the caller's write transaction."""
    now_utc = to_utc_iso(now)
    current = get_state(conn, "change_version", {"version": 0})
    next_v = int(current.get("version", 0)) + 1
    set_state(
        conn,
        "change_version",
        {"version": next_v, "reason": reason, "updated_at": now.astimezone(LOCAL_TZ).isoformat()},
        now_utc,
    )
    return next_v


def read_runtime_status(db_path: Path, now: datetime) -> dict[str, Any]:
    """Side-effect-free read of clock state, change version, anomalies, and coverage status."""
    now_myt = now.astimezone(LOCAL_TZ)
    with closing(connect(db_path, readonly=True)) as conn:
        cv = get_state(conn, "change_version", {"version": 0, "reason": "init"})
        last_refresh = get_state(conn, "last_refresh", None)
        anomalies = get_state(conn, "clock_anomalies", [])
        gaps = get_state(conn, "staffing_gaps", [])
        coverage = get_state(conn, "history_coverage", None)
        opening_state = get_state(conn, f"opening_status:{now_myt.date().isoformat()}", None)

    coverage_ended = False
    if coverage and coverage.get("last_month"):
        coverage_ended = now_myt.strftime("%Y-%m") > str(coverage["last_month"])

    return {
        "as_of": now_myt.isoformat(),
        "business_day": now_myt.date().isoformat(),
        "timezone": "Asia/Kuala_Lumpur",
        "change_version": int(cv.get("version", 0)),
        "last_change_reason": cv.get("reason", ""),
        "last_refresh": last_refresh,
        "opening_status": opening_state,
        "clock_anomalies": anomalies[-10:],
        "staffing_gaps": gaps[-10:],
        "history_coverage": coverage,
        "history_coverage_ended": coverage_ended,
    }
