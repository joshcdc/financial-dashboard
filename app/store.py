from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

DB_PATH = Path(os.environ.get("FIN_DASH_DB", "data/dashboard.sqlite"))


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback) -> bool:
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, factory=ClosingConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def migrate() -> None:
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS holdings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                market TEXT NOT NULL CHECK (market IN ('US', 'MY')),
                symbol TEXT NOT NULL,
                display_name TEXT,
                quantity REAL NOT NULL CHECK (quantity > 0),
                total_cost_basis REAL NOT NULL CHECK (total_cost_basis >= 0),
                manual_price REAL,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (market, symbol)
            );

            CREATE TABLE IF NOT EXISTS prices (
                market TEXT NOT NULL,
                symbol TEXT NOT NULL,
                price REAL,
                currency TEXT NOT NULL,
                as_of_date TEXT NOT NULL,
                provider TEXT NOT NULL,
                fetched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                status TEXT NOT NULL DEFAULT 'ok',
                error TEXT,
                PRIMARY KEY (market, symbol, as_of_date)
            );

            CREATE TABLE IF NOT EXISTS fx_rates (
                base TEXT NOT NULL,
                quote TEXT NOT NULL,
                rate REAL NOT NULL,
                as_of_date TEXT NOT NULL,
                provider TEXT NOT NULL,
                fetched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (base, quote, as_of_date)
            );

            CREATE TABLE IF NOT EXISTS cash_balances (
                source TEXT NOT NULL,
                currency TEXT NOT NULL,
                amount REAL NOT NULL,
                as_of_date TEXT NOT NULL,
                fetched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (source, currency)
            );

            CREATE TABLE IF NOT EXISTS refresh_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                attempted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                status TEXT NOT NULL,
                refreshed_count INTEGER NOT NULL DEFAULT 0,
                stale_count INTEGER NOT NULL DEFAULT 0,
                failed_count INTEGER NOT NULL DEFAULT 0,
                message TEXT
            );
            """
        )
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(holdings)").fetchall()}
        if "display_name" not in columns:
            conn.execute("ALTER TABLE holdings ADD COLUMN display_name TEXT")


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]
