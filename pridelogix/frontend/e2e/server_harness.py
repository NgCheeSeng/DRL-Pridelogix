"""Isolated disposable FastAPI backend harness for Stage 5 Playwright E2E scenarios.

Creates a fresh temporary SQLite DB seeded with a deterministic synthetic fixture, sets a controlled
test clock (`2026-12-21T09:00:00+08:00`), serves built frontend assets, and never touches any
operational database or pre-existing warehouse server.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import uvicorn

from pridelogix.backend.contracts import CustomerBookingRequest
from pridelogix.backend.database import connect, encode
from pridelogix.backend.history import create_sample_fixture, import_history
from pridelogix.backend.operations import submit_customer_booking
from website_deployment.web import create_app


def build_isolated_db(tmp_dir: Path) -> Path:
    src = tmp_dir / "e2e-fixture.sqlite"
    db = tmp_dir / "e2e-ops.db"
    create_sample_fixture(src, seed=4205)
    import_history(src, db)
    # Use a fresh order for manual milestones. Historical orders already have outcomes.
    order = CustomerBookingRequest(
        requested_day=date(2026, 12, 21), vehicle_type="container", vehicle_format="20ft",
        cargo_type="palletised", reference="E2E-GATE-21", oms_declared=True,
        client_name="Pacific Retail Distributors Sdn Bhd", phone="+60120000000",
        email="gate@example.invalid",
    )
    submit_customer_booking(db, order, "e2e-gate", datetime.fromisoformat("2026-12-18T09:00:00+08:00"))
    with closing(connect(db)) as conn:
        conn.execute(
            """INSERT OR IGNORE INTO calendar_disruptions
               (id, day, kind, label, scope, closed, effective_at, recorded_at)
               VALUES ('E2E-XMAS', '2026-12-25', 'holiday', 'Christmas Day', 'warehouse', 1,
                       '2026-12-01T00:00:00+00:00', '2026-12-01T00:00:00+00:00')"""
        )
        conn.execute(
            """INSERT OR IGNORE INTO customers(id, created_at, segment, metadata)
               VALUES ('C-ALPHA', '2025-01-01T00:00:00+00:00', 'retail', ?)""",
            (encode({"display_name": "ABC Trading Logistics Sdn. Bhd."}),),
        )
        conn.commit()
    return db


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18742)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="pridelogix-e2e-") as directory:
        db_path = build_isolated_db(Path(directory))
        os.environ["PRIDELOGIX_DB"] = str(db_path)
        fixed_now = datetime.fromisoformat("2026-12-21T09:00:00+08:00")
        app = create_app(db_path, daily_refresh=False, clock=lambda: fixed_now)
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
