-- Warehouse schema (SQLite). Applied on every run; all statements are idempotent.
--
-- Two kinds of table:
--   * Current state (dim_*, fact_*, lead_id_map, lead_merges, rejects): fully replaced by each run
--     from the latest extract.
--   * History (lead_lifecycle_snapshot): one row per lead per as_of_date. A run replaces only its
--     own as_of_date, so earlier days, and the rule_version that produced them, are never rewritten.
--   * Audit (etl_runs, etl_run_counts): appended once per run, including failed runs.

CREATE TABLE IF NOT EXISTS dim_lead (
  lead_id        TEXT PRIMARY KEY,
  first_name     TEXT NOT NULL,
  last_name      TEXT NOT NULL,
  full_name      TEXT NOT NULL,
  email          TEXT UNIQUE,
  phone          TEXT,
  company        TEXT,
  company_size   INTEGER,
  size_band      TEXT NOT NULL CHECK (size_band IN ('SMB', 'Mid-market', 'Enterprise', 'Unknown')),
  industry       TEXT,
  country        TEXT,
  source         TEXT NOT NULL,
  lead_status    TEXT,
  created_date   TEXT NOT NULL,
  owner          TEXT,
  merged_from    TEXT,          -- comma-separated source lead_ids folded into this lead
  dq_flags       TEXT           -- '; '-separated data-quality notes (kept, not rejected)
);

CREATE TABLE IF NOT EXISTS lead_id_map (
  source_lead_id TEXT PRIMARY KEY,
  master_lead_id TEXT NOT NULL REFERENCES dim_lead(lead_id)
);

CREATE TABLE IF NOT EXISTS lead_merges (
  merged_lead_id TEXT PRIMARY KEY,
  master_lead_id TEXT NOT NULL REFERENCES dim_lead(lead_id),
  match_key      TEXT NOT NULL,
  detail         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fact_activity (
  activity_id    TEXT PRIMARY KEY,
  lead_id        TEXT NOT NULL REFERENCES dim_lead(lead_id),
  source_lead_id TEXT NOT NULL,
  activity_type  TEXT NOT NULL,
  activity_date  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fact_opportunity (
  opp_id         TEXT PRIMARY KEY,
  lead_id        TEXT NOT NULL REFERENCES dim_lead(lead_id),
  source_lead_id TEXT NOT NULL,
  stage          TEXT NOT NULL,
  is_open        INTEGER NOT NULL,
  amount         NUMERIC NOT NULL,
  close_date     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fact_order (
  order_id          TEXT PRIMARY KEY,
  lead_id           TEXT NOT NULL REFERENCES dim_lead(lead_id),
  source_lead_id    TEXT NOT NULL,
  order_date        TEXT NOT NULL,
  amount            NUMERIC NOT NULL,
  contract_end_date TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fact_ticket (
  ticket_id      TEXT PRIMARY KEY,
  lead_id        TEXT NOT NULL REFERENCES dim_lead(lead_id),
  source_lead_id TEXT NOT NULL,
  opened_date    TEXT NOT NULL,
  status         TEXT NOT NULL,
  severity       TEXT NOT NULL,
  is_open        INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS rejects (
  source_file  TEXT NOT NULL,
  source_line  INTEGER NOT NULL,
  record_id    TEXT,
  reason_code  TEXT NOT NULL,
  detail       TEXT NOT NULL,
  raw_record   TEXT NOT NULL,     -- the original row as JSON
  PRIMARY KEY (source_file, source_line)
);

CREATE TABLE IF NOT EXISTS lead_lifecycle_snapshot (
  as_of_date           TEXT NOT NULL,
  lead_id              TEXT NOT NULL,
  stage_key            TEXT NOT NULL,
  stage                TEXT NOT NULL,
  team                 TEXT NOT NULL,
  priority             TEXT NOT NULL CHECK (priority IN ('P1', 'P2', 'P3', 'P4')),
  reason               TEXT NOT NULL,
  lead_score           REAL NOT NULL,
  last_activity_date   TEXT,
  is_customer          INTEGER NOT NULL,
  lifetime_value       NUMERIC NOT NULL,
  first_order_date     TEXT,
  contract_end_date    TEXT,
  days_to_contract_end INTEGER,
  open_tickets         INTEGER NOT NULL,
  blocking_tickets     INTEGER NOT NULL,
  open_opp_id          TEXT,
  rule_version         TEXT NOT NULL,
  run_id               TEXT NOT NULL,
  PRIMARY KEY (as_of_date, lead_id)
);

CREATE TABLE IF NOT EXISTS etl_runs (
  run_id       TEXT PRIMARY KEY,
  as_of_date   TEXT NOT NULL,
  extract_date TEXT NOT NULL,
  rule_version TEXT NOT NULL,
  started_at   TEXT NOT NULL,
  finished_at  TEXT,
  status       TEXT NOT NULL CHECK (status IN ('running', 'succeeded', 'failed')),
  message      TEXT
);

CREATE TABLE IF NOT EXISTS etl_run_counts (
  run_id  TEXT NOT NULL REFERENCES etl_runs(run_id),
  step    TEXT NOT NULL,
  entity  TEXT NOT NULL,
  rows    INTEGER NOT NULL,
  PRIMARY KEY (run_id, step, entity)
);

-- The latest day's lifecycle with lead attributes: what analysts and the queue files use.
DROP VIEW IF EXISTS v_lead_lifecycle;
CREATE VIEW v_lead_lifecycle AS
SELECT s.*, l.full_name, l.email, l.phone, l.company, l.company_size, l.size_band, l.industry, l.country,
       l.source, l.lead_status, l.owner, l.dq_flags
FROM lead_lifecycle_snapshot s
JOIN dim_lead l USING (lead_id)
WHERE s.as_of_date = (SELECT MAX(as_of_date) FROM lead_lifecycle_snapshot);
