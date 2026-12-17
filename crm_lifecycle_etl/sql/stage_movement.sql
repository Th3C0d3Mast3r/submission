-- Stretch: how leads move between stages over time.
-- Needs snapshots for several days, e.g.:
--   python -m crm_etl replay --from 2026-10-19 --to 2026-11-16 --every 7
-- Then run:  sqlite3 warehouse/crm.db < sql/stage_movement.sql   (or any SQLite client)

-- Q6: Stage transitions between consecutive snapshots (who moved, from where, to where).
WITH ordered AS (
  SELECT as_of_date, lead_id, stage, rule_version,
         LAG(stage)      OVER (PARTITION BY lead_id ORDER BY as_of_date) AS previous_stage,
         LAG(as_of_date) OVER (PARTITION BY lead_id ORDER BY as_of_date) AS previous_date
  FROM lead_lifecycle_snapshot
)
SELECT previous_date AS from_date, as_of_date AS to_date, previous_stage AS from_stage, stage AS to_stage,
       COUNT(*) AS leads
FROM ordered
WHERE previous_stage IS NOT NULL AND previous_stage <> stage
GROUP BY 1, 2, 3, 4
ORDER BY 1, leads DESC;

-- Q7: One lead's journey (change the id).
SELECT as_of_date, stage, team, priority, lead_score, rule_version, reason
FROM lead_lifecycle_snapshot
WHERE lead_id = 'L0009'
ORDER BY as_of_date;
