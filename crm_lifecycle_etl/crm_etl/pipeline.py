"""Orchestration: extract -> transform -> quality gates -> classify -> load -> outputs.

Every step logs its row counts, and the same counts are stored in etl_run_counts, so a run can
be audited (and compared with the previous one) from SQL.
"""
from __future__ import annotations

import logging
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import outputs, quality, warehouse
from .config import TEAMS, load_rules
from .extract import extract
from .lifecycle import build_facts, classify
from .transform import transform
from .warehouse import SnapshotRow

log = logging.getLogger("crm_etl")

ROOT = Path(__file__).resolve().parent.parent
DEFAULTS = {
    "data_dir": ROOT / "data" / "raw",
    "db_path": ROOT / "warehouse" / "crm.db",
    "out_dir": ROOT / "output",
    "rules_path": ROOT / "config" / "rules.toml",
}


@dataclass
class RunResult:
    run_id: str
    as_of: date
    counts: dict[tuple[str, str], int] = field(default_factory=dict)
    by_stage: dict[str, int] = field(default_factory=dict)
    by_team: dict[str, int] = field(default_factory=dict)


def _snapshot_row(f, routing) -> SnapshotRow:
    return SnapshotRow(
        lead_id=f.lead.lead_id, stage_key=routing.stage_key, stage=routing.stage, team=routing.team,
        priority=routing.priority, reason=routing.reason, lead_score=f.score,
        last_activity_date=f.last_activity.isoformat() if f.last_activity else None,
        is_customer=f.is_customer, lifetime_value=f.lifetime_value,
        first_order_date=f.first_order_date.isoformat() if f.first_order_date else None,
        contract_end_date=f.contract_end.isoformat() if f.contract_end else None,
        days_to_contract_end=f.days_to_contract_end, open_tickets=len(f.open_tickets),
        blocking_tickets=len(f.blocking_tickets),
        open_opp_id=f.open_opportunity.opp_id if f.open_opportunity else None,
    )


def _queue_row(lead, s: SnapshotRow) -> dict:
    return {
        "priority": s.priority, "lead_id": s.lead_id, "full_name": lead.full_name, "company": lead.company,
        "email": lead.email, "phone": lead.phone, "country": lead.country, "owner": lead.owner, "stage": s.stage,
        "team": s.team, "reason": s.reason, "lead_score": s.lead_score,
        "lifetime_value": warehouse._num(s.lifetime_value) if s.is_customer else None,
        "contract_end_date": s.contract_end_date, "days_to_contract_end": s.days_to_contract_end,
        "last_activity_date": s.last_activity_date, "data_quality_flags": "; ".join(lead.dq_flags) or None,
    }


def run(as_of: date, *, extract_date: date | None = None, data_dir: Path | None = None, db_path: Path | str | None = None,
        out_dir: Path | None = None, rules_path: Path | None = None, write_files: bool = True) -> RunResult:
    """Run the whole pipeline for one business date. `extract_date` (default: as_of) is the date the
    extract was taken; anything dated after it is invalid. A smaller as_of replays a past day."""
    extract_date = extract_date or as_of
    if as_of > extract_date:
        raise ValueError(f"as_of {as_of} is after the extract date {extract_date}: that data does not exist yet")
    data_dir, out_dir = data_dir or DEFAULTS["data_dir"], out_dir or DEFAULTS["out_dir"]
    rules = load_rules(rules_path or DEFAULTS["rules_path"])
    conn = warehouse.connect(db_path or DEFAULTS["db_path"])
    result = RunResult(run_id=f"{as_of.isoformat()}-{uuid.uuid4().hex[:8]}", as_of=as_of)
    counts = result.counts
    warehouse.start_run(conn, result.run_id, as_of.isoformat(), extract_date.isoformat(), rules.version)
    log.info("run %s: as_of=%s extract_date=%s rules=%s", result.run_id, as_of, extract_date, rules.version)

    try:
        raw = extract(data_dir)
        for file, rows in raw.items():
            counts[("extracted", file)] = len(rows)
            log.info("extract    %-18s %5d rows", file, len(rows))

        data = transform(raw, extract_date)
        rejected = Counter(r.source_file for r in data.rejects)
        for file in raw:
            counts[("rejected", file)] = rejected[file]
        counts[("merged", "leads.csv")] = len(data.merges)
        clean = {"leads.csv": data.leads, "activities.csv": data.activities,
                 "opportunities.csv": data.opportunities, "orders.csv": data.orders, "tickets.csv": data.tickets}
        for file, records in clean.items():
            counts[("clean", file)] = len(records)
            merged = counts[("merged", file)] if file == "leads.csv" else 0
            log.info("transform  %-18s %5d in -> %5d clean, %3d rejected, %3d merged",
                     file, counts[("extracted", file)], len(records), rejected[file], merged)
            assert counts[("extracted", file)] == len(records) + rejected[file] + merged, f"{file} rows unaccounted for"

        for gate in quality.check(raw, data, rules, warehouse.last_good_count(conn, "clean", "leads.csv")):
            log.info("gate ok    %s", gate)

        facts = build_facts(data.leads, data.activities, data.opportunities, data.orders, data.tickets, as_of, rules)
        snapshot = [_snapshot_row(f, classify(f, rules)) for f in facts]
        result.by_stage = dict(sorted(Counter(s.stage for s in snapshot).items()))
        result.by_team = {t: sum(s.team == t for s in snapshot) for t in TEAMS}
        counts[("classified", "leads")] = len(snapshot)
        log.info("classify   %d leads -> %d stages, %d teams", len(snapshot), len(result.by_stage),
                 sum(1 for n in result.by_team.values() if n))

        warehouse.load(conn, data, snapshot, as_of.isoformat(), result.run_id, rules.version)
        counts[("loaded", "lead_lifecycle_snapshot")] = len(snapshot)
        log.info("load       warehouse updated (snapshot %s: %d rows)", as_of, len(snapshot))

        if write_files:
            leads = {l.lead_id: l for l in data.leads}
            queue_counts = outputs.write_queues([_queue_row(leads[s.lead_id], s) for s in snapshot], out_dir)
            outputs.write_rejects(data.rejects, out_dir)
            outputs.write_merges(data.merges, out_dir)
            outputs.write_summary({
                "as_of_date": as_of.isoformat(), "extract_date": extract_date.isoformat(), "rule_version": rules.version,
                "row_counts": {f"{step}/{entity}": n for (step, entity), n in sorted(counts.items())},
                "leads_by_stage": result.by_stage, "leads_by_team": result.by_team,
                "rejects_by_reason": dict(sorted(Counter(f"{r.source_file}/{r.reason_code}" for r in data.rejects).items())),
            }, out_dir)
            for team, n in queue_counts.items():
                log.info("queue      %-31s %4d leads", team, n)
            log.info("output     %d rejects, %d merges written to %s", len(data.rejects), len(data.merges), out_dir)

        warehouse.finish_run(conn, result.run_id, "succeeded", None, counts)
        return result
    except Exception as exc:
        warehouse.finish_run(conn, result.run_id, "failed", f"{type(exc).__name__}: {exc}", counts)
        log.error("run %s FAILED: %s", result.run_id, exc)
        raise
    finally:
        conn.close()
