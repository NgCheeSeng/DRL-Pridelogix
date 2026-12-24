"""Atomic operations on one warehouse file, including request replay."""
from contextlib import closing, contextmanager
from pathlib import Path
from sqlite3 import Connection
from typing import Any, Iterator
import json

from website_deployment.manager_service import ManagerError
from .database import connect, encode


@contextmanager
def write_transaction(path: Path) -> Iterator[Connection]:
    # sqlite3 commits or rolls back on context exit, but does not close the file.
    with closing(connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        yield conn


def replay(conn: Connection, scope: str, key: str, fingerprint: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT fingerprint, response FROM manager_retries WHERE scope=? AND key=?", (scope, key)
    ).fetchone()
    if row is None:
        return None
    if row[0] != fingerprint:
        raise ManagerError("idempotency_key_reused", "This key already has a different payload", 409)
    return json.loads(row[1])


def remember(conn: Connection, scope: str, key: str, fingerprint: str, response: dict[str, Any]) -> None:
    conn.execute(
        "INSERT INTO manager_retries(scope, key, fingerprint, response) VALUES (?, ?, ?, ?)",
        (scope, key, fingerprint, encode(response)),
    )


def day_revision(conn: Connection, day: str) -> int:
    row = conn.execute("SELECT revision FROM manager_days WHERE day=?", (day,)).fetchone()
    return row[0] if row else 0


def advance_day(conn: Connection, day: str) -> int:
    return conn.execute(
        """INSERT INTO manager_days(day, revision) VALUES (?, 1)
           ON CONFLICT(day) DO UPDATE SET revision=revision+1 RETURNING revision""",
        (day,),
    ).fetchone()[0]
