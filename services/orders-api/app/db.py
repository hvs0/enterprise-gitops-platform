import os
import sqlite3
from contextlib import contextmanager

# If DATABASE_URL is set (e.g. a Neon Postgres URL), use Postgres.
# Otherwise fall back to a local SQLite file, which the tests rely on.
DATABASE_URL = os.environ.get("DATABASE_URL")
DATABASE_PATH = os.environ.get("DATABASE_PATH", "orders.db")

SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    status TEXT NOT NULL DEFAULT 'pending'
)
"""

POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id BIGSERIAL PRIMARY KEY,
    item TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    status TEXT NOT NULL DEFAULT 'pending'
)
"""


def is_postgres() -> bool:
    return bool(DATABASE_URL)


def param(sql: str) -> str:
    """Convert '?' placeholders to the driver's style (psycopg uses %s)."""
    return sql.replace("?", "%s") if is_postgres() else sql


def connect():
    if is_postgres():
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(DATABASE_URL, row_factory=dict_row)
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(conn) -> None:
    conn.execute(POSTGRES_SCHEMA if is_postgres() else SQLITE_SCHEMA)
    conn.commit()


@contextmanager
def transaction(conn):
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
