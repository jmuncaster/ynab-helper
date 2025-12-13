"""Database module for storing preferences."""

import sqlite3
from pathlib import Path


def get_db_path() -> Path:
    """Get the path to the database file."""
    config_dir = Path.home() / ".config" / "ynab-helper"
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir / "config.db"


def get_connection() -> sqlite3.Connection:
    """Get a database connection, creating tables if needed."""
    db_path = get_db_path()
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    _init_tables(conn)
    return conn


def _init_tables(conn: sqlite3.Connection) -> None:
    """Initialize database tables."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS preferences (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    """)
    conn.commit()


def get_preference(key: str, default: str | None = None) -> str | None:
    """Get a preference value."""
    with get_connection() as conn:
        row = conn.execute("SELECT value FROM preferences WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_preference(key: str, value: str) -> None:
    """Set a preference value."""
    with get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO preferences (key, value) VALUES (?, ?)",
            (key, value),
        )
        conn.commit()


def delete_preference(key: str) -> bool:
    """Delete a preference. Returns True if it existed."""
    with get_connection() as conn:
        cursor = conn.execute("DELETE FROM preferences WHERE key = ?", (key,))
        conn.commit()
        return cursor.rowcount > 0


def get_all_preferences() -> dict[str, str]:
    """Get all preferences as a dictionary."""
    with get_connection() as conn:
        rows = conn.execute("SELECT key, value FROM preferences").fetchall()
        return {row["key"]: row["value"] for row in rows}


# Convenience functions for common preferences
def get_default_budget() -> str | None:
    """Get the default budget name or ID."""
    return get_preference("default_budget")


def set_default_budget(budget: str) -> None:
    """Set the default budget name or ID."""
    set_preference("default_budget", budget)


def get_working_dir() -> Path:
    """Get the working directory for temporary files."""
    custom = get_preference("working_dir")
    if custom:
        path = Path(custom)
        path.mkdir(parents=True, exist_ok=True)
        return path
    # Default to config dir / work
    work_dir = Path.home() / ".config" / "ynab-helper" / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    return work_dir


def set_working_dir(path: str) -> None:
    """Set the working directory."""
    set_preference("working_dir", path)
