"""Run sql/analytics.sql against the warehouse and print each answer as a Markdown table."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

ANALYTICS_SQL = Path(__file__).resolve().parent.parent / "sql" / "analytics.sql"


def split_queries(sql: str) -> list[tuple[str, str]]:
    """Queries are separated by '-- Q<n>: <title>' headers; returns [(title, query)]."""
    parts = re.split(r"^-- (Q\d+: .+)$", sql, flags=re.MULTILINE)
    out = []
    for title, body in zip(parts[1::2], parts[2::2]):
        query = "\n".join(l for l in body.splitlines() if not l.strip().startswith("--")).strip()
        if query:
            out.append((title.strip(), query))
    return out


def to_markdown(cursor: sqlite3.Cursor) -> str:
    cols = [d[0] for d in cursor.description]
    rows = cursor.fetchall()
    fmt = lambda v: "" if v is None else f"{v:,.0f}" if isinstance(v, float) and v.is_integer() else str(v)
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(fmt(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


def run_analytics(db_path: Path | str, sql_path: Path = ANALYTICS_SQL) -> str:
    conn = sqlite3.connect(db_path)
    try:
        sections = []
        for title, query in split_queries(sql_path.read_text(encoding="utf-8")):
            sections.append(f"### {title}\n\n{to_markdown(conn.execute(query))}\n")
        return "\n".join(sections)
    finally:
        conn.close()
