# Decisions, trade-offs and operations (Part D)

## Stack

| Choice | Why |
|---|---|
| Python 3.11+ **standard library only** (`csv`, `sqlite3`, `tomllib`, `decimal`) | Runs anywhere with no installs. With ~1,500 rows, pandas or Spark would add weight and nothing else |
| **SQLite** warehouse | One file, real SQL (window functions, views, CHECK and foreign-key constraints), easy to inspect. The schema is plain ANSI, so moving to Postgres, DuckDB or BigQuery means changing the connection only |
| Rules in **TOML** (`config/rules.toml`) | Thresholds and precedence are business decisions, so they're kept out of code and reviewed like config |
| `Decimal` for money | No float rounding in lifetime value |
| pytest | Unit tests for every parser and stage, end-to-end tests on the real extract |

## Key decisions and assumptions

1. **"Today" is a parameter** (`--as-of`), never the system clock. Runs are reproducible, and past days can be replayed.
2. **Point in time is honoured.** A run for day D ignores leads, activities, orders, deals and tickets dated after D. A separate `--extract-date` decides what counts as a "future" (invalid) date.
3. **Identity = cleaned email.** The oldest record survives, and the duplicates' IDs are kept in `lead_id_map`, so any old ID still resolves. *Risk:* shared inboxes (info@…) would wrongly merge two people. Phone isn't used as a key because 66 phones are placeholders.
4. **Behaviour over labels.** Orders, deals and tickets outrank `lead_status`. See `lifecycle_design.md`.
5. **Quarantine instead of guessing.** A row is rejected only if using it could mislead (an orphan, a future date, an impossible contract). Otherwise the bad field is blanked and flagged, so the lead can still be worked.
6. **Contract end = latest end across orders.** A renewal order extends the relationship instead of creating a "lapsed" customer.
7. **The day-first date reading was verified, not assumed.** Under DD/MM every contract is exactly 365 days; under MM/DD many dates are impossible.

## Idempotency

Rerunning the same day gives **byte-identical** output files and identical warehouse tables (tested in `test_rerun_is_idempotent`):

- The current-state tables (`dim_lead`, `fact_*`, `rejects`, `lead_merges`, `lead_id_map`) are replaced in full.
- The snapshot for that `as_of_date` is deleted and re-inserted.
- All of it happens in **one transaction**, so a crash halfway leaves yesterday's data, never half of today's.
- Output files are written to a temp file and renamed into place, so a reader never sees a half-written queue.
- Output order is deterministic (priority, then urgency, then `lead_id`), with no timestamps in the files.
- The only thing that differs between reruns is the audit trail: each run adds a row to `etl_runs` with its own `run_id`.

## Running it nightly

```
python -m crm_etl run --as-of $(date +%F)
```

- **Schedule:** cron or any scheduler, after the CRM export lands. The exit code is the contract: `0` succeeded, `2` a quality gate failed (nothing loaded), `1` any other error (a missing column, bad config, a crash). Alert on anything other than 0.
- **Audit:** `etl_runs` records each run's status, rule version, timings and error message. `etl_run_counts` records the row count per file at each step (extracted, rejected, merged, clean, loaded). Both can be queried with SQL.
- **Retries:** safe, because the run is idempotent. A failed run can simply be rerun once the input is fixed.
- **Backfill:** `python -m crm_etl replay --from … --to …` builds past snapshots from the current extract.

## Detecting a bad run

- **Before loading** (the run stops, and the last good data stays live):
  - Missing or renamed columns: the extract fails fast with the file name.
  - More than 20% of rows rejected in any file.
  - No clean leads.
  - Clean leads down by more than 50% against the last successful run.
- **After loading** (worth watching, but not blocking): per-stage and per-team counts are in `output/run_summary.json` and the snapshot table. A sudden jump, say Service going from 7 to 70, points to an upstream change. The next step would be alerting on day-over-day stage changes beyond a set threshold.
- **Row reconciliation:** the pipeline asserts that every input row ends up clean, rejected or merged.

## Changing a rule (e.g. SQL threshold 60 → 70)

1. Edit `config/rules.toml`: change `sql_score` and bump `version` (e.g. `2026-12-v2`). The config is validated on load: unknown teams, stages missing from the precedence list, or MQL ≥ SQL are all refused.
2. Get it reviewed like code. `test_threshold_change_moves_leads_without_code_changes` shows that the change moves leads with no code edits.
3. The next run uses the new rule. **History isn't rewritten:** every snapshot row stores the `rule_version` that produced it, so last month's stages stay as they were (`test_rule_change_does_not_rewrite_history`).
4. To see the impact before going live, run a past day into a scratch warehouse (`--db scratch.db`) and compare stage counts.

## Trade-offs I made

- **Full refresh, not incremental.** With a daily full extract this is simpler and always correct. At millions of rows I'd switch to incremental loads keyed on `updated_at`, with merge/upsert.
- **Rules in config, logic in Python.** Thresholds are configurable, but adding a new *kind* of condition still needs code. A rules engine or DSL would be over-engineering for 13 stages.
- **One stage per lead.** This is simple for the teams, but it hides secondary needs (an Opportunity lead who also has a Low ticket). The `reason` column surfaces those.
- **Replay uses today's extract.** It's accurate for event dates, but it can't know what a lead's `lead_status` or owner was in the past, because the CRM extract only has the current value.

## What I'd do with more time

- Add a `contacts_suppressed` list (unsubscribed or bounced) so Marketing Nurture never emails people who opted out.
- Fuzzy matching on name + company for duplicate people without a matching email, sent to review instead of merged automatically.
- Slowly changing dimension (SCD2) history on `dim_lead`, so a replay knows past statuses and owners.
- Alerting on day-over-day stage movements and a small dashboard on `etl_runs`.
- Move to Postgres or DuckDB with dbt for the SQL layer once there are more consumers.
- Ask the business the questions in `lifecycle_design.md` and calibrate the score against real conversion data instead of intuition.
