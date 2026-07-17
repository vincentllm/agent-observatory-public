"""SQLite 连接与幂等写入。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_PATH = Path(__file__).parent / "schema.sql"


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    return con


def upsert(con: sqlite3.Connection, table: str, row: dict) -> None:
    """INSERT OR REPLACE：源数据是不可变证据，重复 ingest 覆盖即可。"""
    cols = list(row.keys())
    sql = (
        f"INSERT OR REPLACE INTO {table} ({', '.join(cols)}) "
        f"VALUES ({', '.join('?' for _ in cols)})"
    )
    con.execute(sql, [row[c] for c in cols])


def upsert_client(con: sqlite3.Connection, client_id: str, cli_name: str,
                  cli_version: str | None, seen_ms: int | None) -> None:
    if seen_ms is None:
        return
    con.execute(
        """INSERT INTO cli_clients (client_id, cli_name, cli_version, first_seen_ms, last_seen_ms)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(client_id) DO UPDATE SET
             cli_version = COALESCE(excluded.cli_version, cli_clients.cli_version),
             first_seen_ms = MIN(cli_clients.first_seen_ms, excluded.first_seen_ms),
             last_seen_ms  = MAX(cli_clients.last_seen_ms,  excluded.last_seen_ms)""",
        (client_id, cli_name, cli_version, seen_ms, seen_ms),
    )


def table_counts(con: sqlite3.Connection) -> dict:
    out = {}
    for t in ("cli_clients", "sessions", "turns", "requests", "tool_calls",
              "tasks", "task_sessions", "eval_exports"):
        out[t] = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    return out
