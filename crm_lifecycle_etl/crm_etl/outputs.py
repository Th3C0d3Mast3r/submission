"""File outputs: one work queue per team, the rejects file and the merge log.

Files are written to a temporary name and then renamed, so a reader never sees half a file, and
their content depends only on the data and the rules (no timestamps), so re-runs are byte-identical.
"""
from __future__ import annotations

import csv
import json
import os
import re
from pathlib import Path
from typing import Iterable, Sequence

from .config import TEAMS
from .models import LeadMerge, Reject

QUEUE_COLUMNS = ("priority", "lead_id", "full_name", "company", "email", "phone", "country", "owner", "stage",
                 "reason", "lead_score", "lifetime_value", "contract_end_date", "days_to_contract_end",
                 "last_activity_date", "data_quality_flags")


def team_slug(team: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", team.lower()).strip("_")


def _write_csv(path: Path, header: Sequence[str], rows: Iterable[Sequence]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    count = 0
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(header)
        for row in rows:
            writer.writerow(row)
            count += 1
    os.replace(tmp, path)
    return count


def queue_sort_key(row: dict) -> tuple:
    """P1 first; within a priority, the most urgent contract, then the most valuable, then the hottest lead."""
    days = row["days_to_contract_end"]
    return (row["priority"], days if days is not None and days >= 0 else 10**6,
            -float(row["lifetime_value"] or 0), -row["lead_score"], row["lead_id"])


def write_queues(rows: list[dict], out_dir: Path) -> dict[str, int]:
    """Every team gets a file, even an empty one, so 'no work today' is explicit."""
    counts = {}
    for team in TEAMS:
        team_rows = sorted((r for r in rows if r["team"] == team), key=queue_sort_key)
        counts[team] = _write_csv(out_dir / "queues" / f"{team_slug(team)}.csv", QUEUE_COLUMNS,
                                  ([r[c] if r[c] is not None else "" for c in QUEUE_COLUMNS] for r in team_rows))
    return counts


def write_rejects(rejects: list[Reject], out_dir: Path) -> int:
    ordered = sorted(rejects, key=lambda r: (r.source_file, r.line))
    return _write_csv(out_dir / "rejects.csv", ("source_file", "source_line", "record_id", "reason_code", "detail",
                                                 "raw_record"),
                      ((r.source_file, r.line, r.record_id or "", r.reason_code, r.detail,
                        json.dumps(r.raw, ensure_ascii=False)) for r in ordered))


def write_merges(merges: list[LeadMerge], out_dir: Path) -> int:
    return _write_csv(out_dir / "lead_merges.csv", ("master_lead_id", "merged_lead_id", "match_key", "detail"),
                      ((m.master_lead_id, m.merged_lead_id, m.match_key, m.detail)
                       for m in sorted(merges, key=lambda m: m.merged_lead_id)))


def write_summary(summary: dict, out_dir: Path) -> None:
    path = out_dir / "run_summary.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)
