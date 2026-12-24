"""Create a blank, validated PrideLogix SQLite history exchange template."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .schema import (
    HISTORY_CONTRACT,
    HISTORY_SCHEMA_VERSION,
    TEMPLATE_DDL,
    TEMPLATE_TABLES,
    assert_safe_generator_target,
    file_sha256,
)


def create_blank_template(
    out_path: Path,
    *,
    dataset_id: str = "BLANK-TEMPLATE",
    version: str = "1.0.0",
    seed: int | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    target = assert_safe_generator_target(Path(out_path))
    if target.exists():
        if not overwrite:
            raise FileExistsError(f"Template path already exists: {target}")
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)

    with closing(sqlite3.connect(target)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        with conn:
            for ddl in TEMPLATE_DDL:
                conn.execute(ddl)
            conn.executemany(
                "INSERT INTO metadata(key, value) VALUES (?, ?)",
                [
                    ("contract", HISTORY_CONTRACT),
                    ("schema_version", str(HISTORY_SCHEMA_VERSION)),
                    ("dataset_id", dataset_id),
                    ("version", version),
                    ("seed", "" if seed is None else str(seed)),
                    ("timezone", "Asia/Kuala_Lumpur"),
                    ("generated_at", datetime.now(timezone.utc).isoformat(timespec="seconds")),
                    ("synthetic_label", "synthetic-template"),
                ],
            )
            conn.execute(f"PRAGMA user_version = {HISTORY_SCHEMA_VERSION}")
        if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Blank template failed PRAGMA integrity_check")
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("Blank template failed PRAGMA foreign_key_check")

    return {
        "path": str(target),
        "contract": HISTORY_CONTRACT,
        "schema_version": HISTORY_SCHEMA_VERSION,
        "dataset_id": dataset_id,
        "tables": list(TEMPLATE_TABLES),
        "operational_rows": 0,
        "sha256": file_sha256(target),
    }
