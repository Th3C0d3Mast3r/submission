"""End to end on the real sample extract: counts, idempotency, history, quality gates, CLI."""
import csv
import hashlib
import sqlite3
from datetime import date

import pytest

from crm_etl.__main__ import main
from crm_etl.analytics import run_analytics
from crm_etl.config import TEAMS
from crm_etl.outputs import team_slug
from crm_etl.pipeline import run
from crm_etl.quality import QualityGateError

TODAY = date(2026, 11, 16)
TABLES = ("dim_lead", "lead_id_map", "lead_merges", "fact_activity", "fact_opportunity", "fact_order", "fact_ticket",
          "rejects", "lead_lifecycle_snapshot")


def run_in(workdir, as_of=TODAY, **kw):
    return run(as_of, data_dir=workdir / "raw", db_path=workdir / "crm.db", out_dir=workdir / "out",
               rules_path=workdir / "rules.toml", **kw)


def table_digest(db):
    conn = sqlite3.connect(db)
    try:
        out = {}
        for t in TABLES:
            cols = "*" if t != "lead_lifecycle_snapshot" else "as_of_date, lead_id, stage, team, priority, reason, lead_score"
            rows = conn.execute(f"SELECT {cols} FROM {t} ORDER BY 1, 2").fetchall()
            out[t] = (len(rows), hashlib.sha256(repr(rows).encode()).hexdigest())
        return out
    finally:
        conn.close()


def file_digest(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def test_every_row_is_accounted_for(workdir):
    c = run_in(workdir).counts
    for f in ("leads.csv", "activities.csv", "opportunities.csv", "orders.csv", "tickets.csv"):
        merged = c.get(("merged", f), 0)
        assert c[("extracted", f)] == c[("clean", f)] + c[("rejected", f)] + merged
    assert (c[("extracted", "leads.csv")], c[("clean", "leads.csv")], c[("merged", "leads.csv")]) == (259, 240, 10)


def test_known_data_problems_are_caught(workdir):
    run_in(workdir)
    rejects = list(csv.DictReader((workdir / "out" / "rejects.csv").open(encoding="utf-8")))
    by_reason = {}
    for r in rejects:
        by_reason.setdefault(r["reason_code"], set()).add(r["record_id"])
    assert by_reason["no_contact_details"] == {"L8000", "L8001", "L8002", "L8003", "L8004",
                                               "L8500", "L8501", "L8502", "L8503"}
    assert by_reason["orphan_lead_id"] >= {"O00067", "O00068", "T00082"}
    assert by_reason["future_date"] == {"A00954", "A00955", "A00956", "A00957"}
    assert len([r for r in rejects if r["reason_code"] == "duplicate_row"]) == 6
    assert all(r["detail"] for r in rejects)


def test_every_lead_gets_exactly_one_stage_and_team(workdir):
    run_in(workdir)
    conn = sqlite3.connect(workdir / "crm.db")
    n_leads = conn.execute("SELECT COUNT(*) FROM dim_lead").fetchone()[0]
    rows = conn.execute("SELECT lead_id, team FROM lead_lifecycle_snapshot WHERE as_of_date = ?",
                        (TODAY.isoformat(),)).fetchall()
    assert len(rows) == len({r[0] for r in rows}) == n_leads
    assert {r[1] for r in rows} <= set(TEAMS)


def test_one_queue_file_per_team_and_they_add_up(workdir):
    result = run_in(workdir)
    total = 0
    for team in TEAMS:
        path = workdir / "out" / "queues" / f"{team_slug(team)}.csv"
        rows = list(csv.DictReader(path.open(encoding="utf-8")))
        assert len(rows) == result.by_team[team]
        assert [r["priority"] for r in rows] == sorted(r["priority"] for r in rows)   # P1 first
        total += len(rows)
    assert total == 240


def test_rerun_is_idempotent(workdir):
    run_in(workdir)
    db_before, files_before = table_digest(workdir / "crm.db"), file_digest(workdir / "out")
    run_in(workdir)
    assert table_digest(workdir / "crm.db") == db_before
    assert file_digest(workdir / "out") == files_before


def test_rule_change_does_not_rewrite_history(workdir):
    run_in(workdir, as_of=date(2026, 11, 9), extract_date=TODAY)
    rules = (workdir / "rules.toml").read_text(encoding="utf-8")
    (workdir / "rules.toml").write_text(rules.replace('version = "2026-11-v1"', 'version = "2026-11-v2"')
                                        .replace("sql_score               = 60", "sql_score = 70"), encoding="utf-8")
    run_in(workdir)
    conn = sqlite3.connect(workdir / "crm.db")
    versions = dict(conn.execute("SELECT as_of_date, GROUP_CONCAT(DISTINCT rule_version) "
                                 "FROM lead_lifecycle_snapshot GROUP BY as_of_date").fetchall())
    assert versions == {"2026-11-09": "2026-11-v1", "2026-11-16": "2026-11-v2"}


def test_quality_gate_stops_the_load_and_keeps_good_data(workdir):
    run_in(workdir)
    before = table_digest(workdir / "crm.db")
    # Simulate a broken extract: most leads lose their email and phone.
    path = workdir / "raw" / "leads.csv"
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    for r in rows[:150]:
        r["email"] = r["phone"] = ""
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    with pytest.raises(QualityGateError, match="leads.csv"):
        run_in(workdir)
    assert table_digest(workdir / "crm.db") == before
    conn = sqlite3.connect(workdir / "crm.db")
    assert conn.execute("SELECT status FROM etl_runs ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()[0] == "failed"


def test_missing_column_fails_fast(workdir):
    path = workdir / "raw" / "tickets.csv"
    path.write_text(path.read_text(encoding="utf-8").replace("severity", "sev", 1), encoding="utf-8")
    assert main(["run", "--as-of", "2026-11-16", "--data-dir", str(workdir / "raw"), "--db", str(workdir / "crm.db"),
                 "--out", str(workdir / "out"), "--rules", str(workdir / "rules.toml")]) == 1


def test_cli_exit_codes(workdir):
    args = ["--data-dir", str(workdir / "raw"), "--db", str(workdir / "crm.db"), "--out", str(workdir / "out"),
            "--rules", str(workdir / "rules.toml")]
    assert main(["run", "--as-of", "2026-11-16", *args]) == 0
    assert main(["run", "--as-of", "2026-11-17", "--extract-date", "2026-11-16", *args]) == 1   # as_of after extract
    assert main(["replay", "--from", "2026-10-19", "--to", "2026-11-16", "--every", "14", *args]) == 0
    conn = sqlite3.connect(workdir / "crm.db")
    days = [r[0] for r in conn.execute("SELECT DISTINCT as_of_date FROM lead_lifecycle_snapshot ORDER BY 1")]
    assert days == ["2026-10-19", "2026-11-02", "2026-11-16"]


def test_analytics_answers(workdir):
    run_in(workdir)
    report = run_analytics(workdir / "crm.db")
    for q in ("Q1", "Q2", "Q3", "Q4", "Q5"):
        assert f"### {q}:" in report
    assert "| Total | 12 | 423,000 |" in report or "| Total | 12 | 423000 |" in report
    assert "| Paid Search | 34 | 19 | 55.9 |" in report
