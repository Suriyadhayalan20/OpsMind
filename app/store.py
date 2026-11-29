"""Step 6: a small pretend company database (SQLite, one file: data/opsmind.db).

Real companies have their own systems (core banking, order system, HR system).
For learning, we fake them with a few sample rows, created automatically on first use.
"""

import sqlite3
from datetime import datetime
from pathlib import Path

from app.config import BASE_DIR

DB_PATH = BASE_DIR / "data" / "opsmind.db"

SEED = """
CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, item TEXT, status TEXT, expected TEXT, amount INTEGER, paid_by TEXT);
CREATE TABLE IF NOT EXISTS claims (id TEXT PRIMARY KEY, policy TEXT, kind TEXT, status TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS leave_balance (employee_id TEXT, leave_type TEXT, days_left INTEGER, PRIMARY KEY (employee_id, leave_type));
CREATE TABLE IF NOT EXISTS cards (last4 TEXT PRIMARY KEY, holder TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS tickets (id INTEGER PRIMARY KEY AUTOINCREMENT, industry TEXT, category TEXT, priority TEXT,
                                    summary TEXT, status TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS actions (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, detail TEXT, created TEXT);
"""

ROWS = {
    "orders": [
        ("OD1001", "Bluetooth speaker", "shipped", "2026-12-02", 2499, "UPI"),
        ("OD1002", "Mixer grinder", "delivered", "2026-11-25", 3999, "card"),
        ("OD1003", "Running shoes", "out for delivery", "2026-11-30", 1799, "COD"),
    ],
    "claims": [
        ("CL5001", "MOT-778812", "car accident", "surveyor visit scheduled", "Surveyor visits on 2 Dec"),
        ("CL5002", "HLT-112233", "hospital bill", "approved", "Rs 42,000 paid to hospital"),
    ],
    "leave_balance": [
        ("E101", "casual", 7), ("E101", "sick", 10), ("E101", "earned", 12),
        ("E102", "casual", 2), ("E102", "sick", 4), ("E102", "earned", 20),
    ],
    "cards": [("4321", "Suriya", "active"), ("9876", "Priya", "active")],
}


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or DB_PATH
    new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SEED)
    if new:
        for table, rows in ROWS.items():
            marks = ",".join("?" * len(rows[0]))
            con.executemany(f"INSERT INTO {table} VALUES ({marks})", rows)
        con.commit()
    return con


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")
