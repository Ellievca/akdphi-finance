"""
database.py
-----------
All SQLite storage and CRUD (Create / Read / Update / Delete) logic for the
aKDPhi UCF Finance Analyzer.

Design goals:
- One single local file (finance.db) holds everything. No server, no internet.
- Every function is small, documented, and safe to call repeatedly.
- init_db() is idempotent: running it again will not destroy existing data.

Data model (5 tables + settings):
  settings   key/value store (starting balance, semester dates, default dues...)
  members    one row per chapter member
  member_dues  how much each member owes for a given semester
  transactions one row per money movement (income or expense)
  budgets    a planned spending limit per category per semester
  recurring  templates for repeating income/expenses
"""

import os
import sqlite3
from contextlib import contextmanager
from datetime import date

# The database lives next to this file so the app is fully portable.
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "finance.db")


@contextmanager
def get_connection():
    """Yield a SQLite connection with row access by column name.

    Using a context manager guarantees the connection is committed and closed
    even if an error happens midway.
    """
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row          # rows behave like dicts
    conn.execute("PRAGMA foreign_keys = ON")  # enforce relationships
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Schema setup
# ---------------------------------------------------------------------------
def init_db():
    """Create all tables if they do not already exist, then seed defaults."""
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS members (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                name      TEXT NOT NULL,
                email     TEXT,
                status    TEXT NOT NULL DEFAULT 'active',   -- active / inactive
                join_date TEXT
            );

            CREATE TABLE IF NOT EXISTS member_dues (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                member_id   INTEGER NOT NULL,
                semester    TEXT NOT NULL,
                amount_owed REAL NOT NULL DEFAULT 0,
                UNIQUE(member_id, semester),
                FOREIGN KEY (member_id) REFERENCES members(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS transactions (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                date        TEXT NOT NULL,                 -- YYYY-MM-DD
                type        TEXT NOT NULL,                 -- income / expense
                amount      REAL NOT NULL,                 -- always positive
                category    TEXT NOT NULL DEFAULT 'Uncategorized',
                description TEXT,
                member_id   INTEGER,                       -- set for dues payments
                source      TEXT DEFAULT 'manual',         -- manual / csv / recurring
                FOREIGN KEY (member_id) REFERENCES members(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS budgets (
                id       INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,
                semester TEXT NOT NULL,
                amount   REAL NOT NULL DEFAULT 0,
                UNIQUE(category, semester)
            );

            CREATE TABLE IF NOT EXISTS recurring (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                type        TEXT NOT NULL,                 -- income / expense
                amount      REAL NOT NULL,
                category    TEXT NOT NULL,
                description TEXT,
                frequency   TEXT NOT NULL DEFAULT 'monthly',-- monthly / weekly
                day_of_month INTEGER DEFAULT 1,            -- 1-28 for monthly
                active      INTEGER NOT NULL DEFAULT 1      -- 1 = on, 0 = off
            );
            """
        )
    _seed_default_settings()


DEFAULT_SETTINGS = {
    "starting_balance": "0",
    "semester_start": date.today().replace(month=1, day=1).isoformat(),
    "semester_end": date.today().replace(month=5, day=15).isoformat(),
    "default_dues": "120",
    "dues_deadline": date.today().replace(month=2, day=15).isoformat(),
    "semester_label": "Spring " + str(date.today().year),
    "high_spend_warning_pct": "90",   # warn when a category passes this % of budget
}


def _seed_default_settings():
    """Insert default settings only for keys that are missing."""
    with get_connection() as conn:
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )


# ---------------------------------------------------------------------------
# Settings helpers
# ---------------------------------------------------------------------------
def get_setting(key, default=None):
    with get_connection() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key, value):
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )


def get_all_settings():
    with get_connection() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    return {r["key"]: r["value"] for r in rows}


# ---------------------------------------------------------------------------
# Members
# ---------------------------------------------------------------------------
def add_member(name, email="", status="active", join_date=None):
    join_date = join_date or date.today().isoformat()
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO members (name, email, status, join_date) VALUES (?, ?, ?, ?)",
            (name, email, status, join_date),
        )
        return cur.lastrowid


def update_member(member_id, **fields):
    if not fields:
        return
    allowed = {"name", "email", "status", "join_date"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if not sets:
        return
    assignments = ", ".join(f"{k} = ?" for k in sets)
    with get_connection() as conn:
        conn.execute(
            f"UPDATE members SET {assignments} WHERE id = ?",
            (*sets.values(), member_id),
        )


def delete_member(member_id):
    with get_connection() as conn:
        conn.execute("DELETE FROM members WHERE id = ?", (member_id,))


def list_members(active_only=False):
    query = "SELECT * FROM members"
    if active_only:
        query += " WHERE status = 'active'"
    query += " ORDER BY name COLLATE NOCASE"
    with get_connection() as conn:
        return [dict(r) for r in conn.execute(query).fetchall()]


# ---------------------------------------------------------------------------
# Member dues (how much each member owes for a semester)
# ---------------------------------------------------------------------------
def set_member_dues(member_id, semester, amount_owed):
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO member_dues (member_id, semester, amount_owed) VALUES (?, ?, ?) "
            "ON CONFLICT(member_id, semester) DO UPDATE SET amount_owed = excluded.amount_owed",
            (member_id, semester, amount_owed),
        )


def get_member_dues(semester):
    """Return {member_id: amount_owed} for a semester."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT member_id, amount_owed FROM member_dues WHERE semester = ?",
            (semester,),
        ).fetchall()
    return {r["member_id"]: r["amount_owed"] for r in rows}


# ---------------------------------------------------------------------------
# Transactions
# ---------------------------------------------------------------------------
def add_transaction(date_str, type_, amount, category="Uncategorized",
                    description="", member_id=None, source="manual"):
    """Insert a single transaction. amount must be positive; type is the sign."""
    if type_ not in ("income", "expense"):
        raise ValueError("type must be 'income' or 'expense'")
    if amount is None or float(amount) < 0:
        raise ValueError("amount must be a positive number")
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO transactions "
            "(date, type, amount, category, description, member_id, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (date_str, type_, float(amount), category, description, member_id, source),
        )
        return cur.lastrowid


def update_transaction(txn_id, **fields):
    allowed = {"date", "type", "amount", "category", "description", "member_id", "source"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if not sets:
        return
    assignments = ", ".join(f"{k} = ?" for k in sets)
    with get_connection() as conn:
        conn.execute(
            f"UPDATE transactions SET {assignments} WHERE id = ?",
            (*sets.values(), txn_id),
        )


def delete_transaction(txn_id):
    with get_connection() as conn:
        conn.execute("DELETE FROM transactions WHERE id = ?", (txn_id,))


def list_transactions():
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM transactions ORDER BY date DESC, id DESC"
        ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Budgets
# ---------------------------------------------------------------------------
def set_budget(category, semester, amount):
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO budgets (category, semester, amount) VALUES (?, ?, ?) "
            "ON CONFLICT(category, semester) DO UPDATE SET amount = excluded.amount",
            (category, semester, amount),
        )


def list_budgets(semester):
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM budgets WHERE semester = ? ORDER BY category", (semester,)
        ).fetchall()
    return [dict(r) for r in rows]


def delete_budget(budget_id):
    with get_connection() as conn:
        conn.execute("DELETE FROM budgets WHERE id = ?", (budget_id,))


# ---------------------------------------------------------------------------
# Recurring templates
# ---------------------------------------------------------------------------
def add_recurring(type_, amount, category, description="",
                  frequency="monthly", day_of_month=1, active=1):
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO recurring "
            "(type, amount, category, description, frequency, day_of_month, active) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (type_, amount, category, description, frequency, day_of_month, active),
        )
        return cur.lastrowid


def list_recurring(active_only=False):
    query = "SELECT * FROM recurring"
    if active_only:
        query += " WHERE active = 1"
    query += " ORDER BY type, category"
    with get_connection() as conn:
        return [dict(r) for r in conn.execute(query).fetchall()]


def delete_recurring(rec_id):
    with get_connection() as conn:
        conn.execute("DELETE FROM recurring WHERE id = ?", (rec_id,))


def set_recurring_active(rec_id, active):
    with get_connection() as conn:
        conn.execute("UPDATE recurring SET active = ? WHERE id = ?", (1 if active else 0, rec_id))


def reset_database():
    """Delete the database file entirely. Used by sample_data for a clean seed."""
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)


if __name__ == "__main__":
    init_db()
    print("Initialized database at", DB_PATH)
