"""Extract: read the five CSV files exactly as delivered (every value stays text)."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

EXPECTED_COLUMNS: dict[str, tuple[str, ...]] = {
    "leads.csv": ("lead_id", "first_name", "last_name", "email", "phone", "company", "company_size",
                  "industry", "country", "source", "lead_status", "created_date", "owner"),
    "activities.csv": ("activity_id", "lead_id", "activity_type", "activity_date"),
    "opportunities.csv": ("opp_id", "lead_id", "stage", "amount", "close_date"),
    "orders.csv": ("order_id", "lead_id", "order_date", "amount", "contract_end_date"),
    "tickets.csv": ("ticket_id", "lead_id", "opened_date", "status", "severity"),
}


class SchemaError(RuntimeError):
    """A source file is missing or does not have the columns we rely on. The run must stop."""


@dataclass(frozen=True)
class RawRow:
    line: int          # line number in the source file (header = 1), for the rejects report
    values: dict[str, str]


def read_file(path: Path) -> list[RawRow]:
    if not path.is_file():
        raise SchemaError(f"missing source file: {path}")
    expected = EXPECTED_COLUMNS[path.name]
    with path.open(newline="", encoding="utf-8-sig") as fh:  # -sig: tolerate a byte-order mark
        reader = csv.DictReader(fh)
        header = tuple(h.strip() for h in (reader.fieldnames or ()))
        missing = [c for c in expected if c not in header]
        if missing:
            raise SchemaError(f"{path.name}: missing column(s) {missing}; found {list(header)}")
        reader.fieldnames = list(header)
        rows = []
        for row in reader:
            if all((v or "").strip() == "" for v in row.values()):
                continue  # fully blank line: not a record
            values = {c: (row.get(c) or "") for c in expected}
            rows.append(RawRow(line=reader.line_num, values=values))
    return rows


def extract(data_dir: Path) -> dict[str, list[RawRow]]:
    return {name: read_file(data_dir / name) for name in EXPECTED_COLUMNS}
