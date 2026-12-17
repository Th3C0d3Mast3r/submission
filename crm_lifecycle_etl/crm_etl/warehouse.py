"""Load: write the clean data and the day's lifecycle snapshot to SQLite in ONE transaction.

Idempotency: current-state tables are emptied and refilled, and the snapshot for `as_of` is
deleted and re-inserted, all atomically. Running the same day twice gives the same rows; a
failure part-way leaves the previous good state untouched.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from .models import Lead
from .transform import CleanData

SCHEMA = Path(__file__).resolve().parent.parent / "sql" / "schema.sql"

# Children before parents when deleting, parents before children when inserting.
_CURRENT_TABLES = ("fact_activity", "fact_opportunity", "fact_order", "fact_ticket", "lead_merges",
                   "lead_id_map", "dim_lead", "rejects")


@dataclass(frozen=True)
class SnapshotRow:
    lead_id: str
    stage_key: str
    stage: str
    team: str
    priority: str
    reason: str
    lead_score: float
    last_activity_date: str | None
    is_customer: bool
    lifetime_value: Decimal
    first_order_date: str | None
    contract_end_date: str | None
    days_to_contract_end: int | None
    open_tickets: int
    blocking_tickets: int
    open_opp_id: str | None


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: Path | str) -> sqlite3.Connection:
    if str(db_path) != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    return conn


def _num(value: Decimal | None):
    if value is None:
        return None
    return int(value) if value == value.to_integral_value() else float(value)


def size_band(size: int | None) -> str:
    if size is None:
        return "Unknown"
    return "SMB" if size < 100 else "Mid-market" if size < 500 else "Enterprise"


# --------------------------------------------------------------------------- run audit

def start_run(conn, run_id: str, as_of: str, extract_date: str, rule_version: str) -> None:
    with conn:
        conn.execute("INSERT INTO etl_runs (run_id, as_of_date, extract_date, rule_version, started_at, status) "
                     "VALUES (?, ?, ?, ?, ?, 'running')", (run_id, as_of, extract_date, rule_version, now_utc()))


def finish_run(conn, run_id: str, status: str, message: str | None, counts: dict[tuple[str, str], int]) -> None:
    with conn:
        conn.execute("UPDATE etl_runs SET status = ?, message = ?, finished_at = ? WHERE run_id = ?",
                     (status, message, now_utc(), run_id))
        conn.executemany("INSERT OR REPLACE INTO etl_run_counts (run_id, step, entity, rows) VALUES (?, ?, ?, ?)",
                         [(run_id, step, entity, n) for (step, entity), n in counts.items()])


def last_good_count(conn, step: str, entity: str) -> int | None:
    row = conn.execute("""
        SELECT c.rows FROM etl_run_counts c JOIN etl_runs r USING (run_id)
        WHERE r.status = 'succeeded' AND c.step = ? AND c.entity = ?
        ORDER BY r.finished_at DESC, r.run_id DESC LIMIT 1""", (step, entity)).fetchone()
    return row["rows"] if row else None


# --------------------------------------------------------------------------- load

def _lead_row(l: Lead) -> tuple:
    return (l.lead_id, l.first_name, l.last_name, l.full_name, l.email, l.phone, l.company, l.company_size,
            size_band(l.company_size), l.industry, l.country, l.source, l.lead_status, l.created_date.isoformat(),
            l.owner, ",".join(l.merged_from) or None, "; ".join(l.dq_flags) or None)


def load(conn, data: CleanData, snapshot: list[SnapshotRow], as_of: str, run_id: str, rule_version: str) -> None:
    with conn:  # one transaction: all or nothing
        for table in _CURRENT_TABLES:
            conn.execute(f"DELETE FROM {table}")
        conn.execute("DELETE FROM lead_lifecycle_snapshot WHERE as_of_date = ?", (as_of,))

        conn.executemany(f"INSERT INTO dim_lead VALUES ({','.join('?' * 17)})", [_lead_row(l) for l in data.leads])
        conn.executemany("INSERT INTO lead_id_map VALUES (?, ?)", sorted(data.id_map.items()))
        conn.executemany("INSERT INTO lead_merges VALUES (?, ?, ?, ?)",
                         [(m.merged_lead_id, m.master_lead_id, m.match_key, m.detail) for m in data.merges])
        conn.executemany("INSERT INTO fact_activity VALUES (?, ?, ?, ?, ?)",
                         [(a.activity_id, a.lead_id, a.source_lead_id, a.activity_type, a.activity_date.isoformat())
                          for a in data.activities])
        conn.executemany("INSERT INTO fact_opportunity VALUES (?, ?, ?, ?, ?, ?, ?)",
                         [(p.opp_id, p.lead_id, p.source_lead_id, p.stage, int(p.is_open), _num(p.amount),
                           p.close_date.isoformat()) for p in data.opportunities])
        conn.executemany("INSERT INTO fact_order VALUES (?, ?, ?, ?, ?, ?)",
                         [(o.order_id, o.lead_id, o.source_lead_id, o.order_date.isoformat(), _num(o.amount),
                           o.contract_end_date.isoformat()) for o in data.orders])
        conn.executemany("INSERT INTO fact_ticket VALUES (?, ?, ?, ?, ?, ?, ?)",
                         [(t.ticket_id, t.lead_id, t.source_lead_id, t.opened_date.isoformat(), t.status, t.severity,
                           int(t.is_open)) for t in data.tickets])
        conn.executemany("INSERT INTO rejects VALUES (?, ?, ?, ?, ?, ?)",
                         [(r.source_file, r.line, r.record_id, r.reason_code, r.detail,
                           json.dumps(r.raw, ensure_ascii=False)) for r in data.rejects])
        conn.executemany(f"INSERT INTO lead_lifecycle_snapshot VALUES ({','.join('?' * 19)})", [
            (as_of, s.lead_id, s.stage_key, s.stage, s.team, s.priority, s.reason, s.lead_score, s.last_activity_date,
             int(s.is_customer), _num(s.lifetime_value), s.first_order_date, s.contract_end_date,
             s.days_to_contract_end, s.open_tickets, s.blocking_tickets, s.open_opp_id, rule_version, run_id)
            for s in snapshot])
