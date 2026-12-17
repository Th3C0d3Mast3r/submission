# CRM Lifecycle ETL: Solution

> `README.md` and `ASSIGNMENT.md` in this folder are the original brief, kept unchanged. This file describes the solution.

A nightly pipeline that takes five raw CRM extracts and does three things:

1. Cleans them, de-duplicates people and quarantines bad rows with a reason.
2. Gives every lead **exactly one lifecycle stage**, an **owning team**, a priority and a plain-English reason.
3. Loads a SQLite warehouse and writes one work queue per team.

Standard-library Python only: no installs needed to run it.

## Quick start

Requires Python 3.11+.

```bash
python -m crm_etl run --as-of 2026-11-16      # build the warehouse + output/ (under a second)
python -m crm_etl analytics                   # answers to the five Part C questions
pip install pytest && python -m pytest        # 130 tests
```

Optional, for stage history:

```bash
python -m crm_etl replay --from 2026-10-19 --to 2026-11-16 --every 7
sqlite3 warehouse/crm.db < sql/stage_movement.sql
```

`--as-of` is "today" and is always passed in, never read from the clock. Other options: `--extract-date`, `--data-dir`, `--db`, `--out`, `--rules`. See `python -m crm_etl run --help`.

**Exit codes:**
- `0`: succeeded.
- `2`: a quality gate failed, and nothing was loaded.
- `1`: any other error.

## What a run does

```
data/raw/*.csv
  │ extract    header check, line numbers kept, UTF-8 (BOM-safe)
  │ transform  parse/normalise fields, drop exact dupes, merge duplicate people by email,
  │            re-point children, quarantine bad rows with a reason code
  │ quality    reject-rate / volume gates  → stop here if the extract looks broken
  │ lifecycle  lead score (decayed activity points) → first matching stage in precedence order
  │ load       one transaction: replace current tables + this day's snapshot
  ▼ outputs    output/queues/<team>.csv, rejects.csv, lead_merges.csv, run_summary.json
```

Every step logs its row counts, and they're also stored in `etl_run_counts`. The pipeline asserts that every input row ends up **clean, rejected or merged**:

```
transform  leads.csv            259 in ->   240 clean,   9 rejected,  10 merged
transform  activities.csv       963 in ->   942 clean,  21 rejected,   0 merged
```

## Results for 2026-11-16

| Team | Leads | P1 |
|---|---|---|
| Marketing Nurture | 82 | 0 |
| Inside Sales | 66 | 12 |
| Customer Success (Onboarding) | 16 | 0 |
| Enterprise Sales | 15 | 6 |
| Account Management | 15 | 0 |
| Win-back | 15 | 0 |
| Reactivation | 15 | 0 |
| Renewals | 9 | 5 |
| Service | 7 | 7 |

- **$423,000** of customer lifetime value has a contract ending within 90 days.
- **Paid Search** has the best share of SQL-or-better leads (55.9%).
- **7 customers** have an open High ticket, and all of them are with Service rather than Sales.

All the answers are in [`sql/analytics_results.md`](sql/analytics_results.md).

## Repository layout

| Path | What |
|---|---|
| `crm_etl/extract.py` | Reads CSVs, checks columns |
| `crm_etl/parsers.py` | One function per field type: dates (3 formats), email, phone (E.164), country (ISO-2), amounts, names |
| `crm_etl/transform.py` | Row cleaning, duplicate handling, person merge, quarantine reason codes |
| `crm_etl/scoring.py` | Lead score with time decay |
| `crm_etl/lifecycle.py` | Facts per lead, and one rule per stage, applied in precedence order |
| `crm_etl/quality.py` | Bad-run gates |
| `crm_etl/warehouse.py` | SQLite load (idempotent, transactional) and the run log |
| `crm_etl/outputs.py` | Team queues and report files (atomic writes) |
| `crm_etl/pipeline.py` | Ties the steps together |
| `crm_etl/__main__.py` | Command line: `run`, `replay`, `analytics` |
| `config/rules.toml` | **All business rules:** score weights, thresholds, stage precedence, team per stage, quality limits |
| `sql/schema.sql` | Warehouse tables and the `v_lead_lifecycle` view |
| `sql/analytics.sql` | Part C queries, with results under each one |
| `sql/stage_movement.sql` | Stage transitions across snapshots (stretch) |
| `output/` | Sample output of the 2026-11-16 run (committed on purpose) |
| `tests/` | Parsers, transform, every stage and boundary, and end-to-end runs (idempotency, gates, history) |
| `README.md`, `ASSIGNMENT.md`, `docs/DATA_DICTIONARY.md`, `docx/` | The original brief, unchanged |

## Documentation

- [`docs/lifecycle_design.md`](docs/lifecycle_design.md): **Part A.** Stages, entry conditions, owning teams, precedence and why, and the assumed rules with questions for the business.
- [`docs/data_quality.md`](docs/data_quality.md): **Part B.** Every data problem found, how many rows it affects, how it's handled, and the reason codes.
- [`docs/decisions.md`](docs/decisions.md): **Part D.** Stack choice, assumptions, idempotency, nightly operation, bad-run detection, changing a rule without rewriting history, trade-offs, and what I'd do next.

## Warehouse

| Table | Grain |
|---|---|
| `dim_lead` | One row per clean, de-duplicated person (with `dq_flags`) |
| `lead_id_map`, `lead_merges` | Every source `lead_id` → surviving `lead_id` |
| `fact_activity`, `fact_opportunity`, `fact_order`, `fact_ticket` | Clean events, keyed to the surviving lead (the original ID is kept) |
| `rejects` | Quarantined rows: file, line, reason code, detail, raw row |
| `lead_lifecycle_snapshot` | One row per lead per `as_of_date`: stage, team, priority, reason, score, `rule_version` |
| `etl_runs`, `etl_run_counts` | Audit log of every run and its row counts |
| `v_lead_lifecycle` (view) | The latest snapshot joined to `dim_lead`, which is what the analytics read |
