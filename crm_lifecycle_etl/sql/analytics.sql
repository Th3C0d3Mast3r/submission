-- Part C: analytics on the warehouse (SQLite).
-- Run all of them with:  python -m crm_etl analytics
-- All queries read v_lead_lifecycle = the latest as_of_date snapshot joined to dim_lead.
-- Results for as_of 2026-11-16 (rules 2026-11-v1) are under each query, and as full tables in
-- sql/analytics_results.md (regenerate: python -m crm_etl analytics --write sql/analytics_results.md).


-- Q1: How many leads sit in each lifecycle stage?
-- Ordered along the lifecycle (prospect stages, then customer stages), not by size.
SELECT stage,
       team_or_teams AS owning_team,
       leads,
       ROUND(100.0 * leads / SUM(leads) OVER (), 1) AS pct_of_leads
FROM (
  SELECT stage, stage_key, COUNT(*) AS leads, GROUP_CONCAT(DISTINCT team) AS team_or_teams
  FROM v_lead_lifecycle
  GROUP BY stage, stage_key
)
ORDER BY CASE stage_key
  WHEN 'subscriber' THEN 1 WHEN 'new_inbound' THEN 2 WHEN 'marketing_qualified' THEN 3
  WHEN 'sales_qualified' THEN 4 WHEN 'open_opportunity' THEN 5 WHEN 'onboarding' THEN 6
  WHEN 'active_customer' THEN 7 WHEN 'renewal_due' THEN 8 WHEN 'service_escalation' THEN 9
  WHEN 'lapsed_customer' THEN 10 WHEN 'lost' THEN 11 WHEN 'dormant' THEN 12 WHEN 'disqualified' THEN 13 END;
-- Result (240 leads):
--   Subscriber 69 (28.8%) | New Lead 2 | MQL 30 | SQL 26 | Opportunity 23
--   Customer - Onboarding 16 | Active 15 | Renewal Due 9 | At Risk 7 | Former Customer 15
--   Lost 7 | Dormant 10 | Disqualified 11
--   -> 62 customers (25.8%), 49 leads in sales' hands (SQL + Opportunity).


-- Q2: What is the workload (lead count) per team and priority?
SELECT team,
       SUM(priority = 'P1') AS p1,
       SUM(priority = 'P2') AS p2,
       SUM(priority = 'P3') AS p3,
       SUM(priority = 'P4') AS p4,
       COUNT(*)             AS total
FROM v_lead_lifecycle
GROUP BY team
ORDER BY p1 DESC, p2 DESC, total DESC;
-- Result:
--   team                           P1  P2  P3  P4  total
--   Inside Sales                   12  18  36   0     66
--   Service                         7   0   0   0      7
--   Enterprise Sales                6   6   3   0     15
--   Renewals                        5   4   0   0      9
--   Customer Success (Onboarding)   0  15   1   0     16
--   Win-back                        0   5  10   0     15
--   Marketing Nurture               0   0   0  82     82
--   Account Management              0   0   4  11     15
--   Reactivation                    0   0   5  10     15
--   -> 30 P1s today, spread over four teams; Marketing Nurture holds the long tail at P4.


-- Q3: How much customer lifetime value is in the renewal window?
-- Renewal window = active contract ending in the next 90 days (0-90, as in config/rules.toml).
-- Counted by contract date, not by stage: a customer in the window whose escalated ticket puts
-- them in Service is still revenue up for renewal. Split into 30-day buckets to show urgency.
SELECT CASE WHEN days_to_contract_end <= 30 THEN '1. 0-30 days'
            WHEN days_to_contract_end <= 60 THEN '2. 31-60 days'
            ELSE '3. 61-90 days' END              AS ends_in,
       COUNT(*)                                   AS customers,
       SUM(lifetime_value)                        AS lifetime_value,
       GROUP_CONCAT(lead_id || ' (' || team || ')', ', ') AS customers_and_owning_team
FROM v_lead_lifecycle
WHERE is_customer = 1 AND days_to_contract_end BETWEEN 0 AND 90
GROUP BY 1
UNION ALL
SELECT 'Total', COUNT(*), SUM(lifetime_value), NULL
FROM v_lead_lifecycle
WHERE is_customer = 1 AND days_to_contract_end BETWEEN 0 AND 90
ORDER BY 1;
-- Result: $423,000 of lifetime value across 12 customers.
--   0-30 days : 7 customers, $166,000 (L0139 and L0175 are with Service: open High/Escalated ticket)
--   31-60 days: 5 customers, $257,000 (L0123 is with Service)
--   61-90 days: none in this extract


-- Q4: Which lead source produces the best share of SQL-or-better leads?
-- SQL-or-better = currently SQL, in an open opportunity, or a customer in any customer stage
-- (including former and at-risk customers: they bought, so the source delivered).
-- Lost deals are excluded: they reached the opportunity stage but did not deliver.
SELECT source,
       COUNT(*)                                            AS leads,
       SUM(sql_or_better)                                  AS sql_or_better,
       ROUND(100.0 * SUM(sql_or_better) / COUNT(*), 1)     AS pct_sql_or_better,
       SUM(is_customer)                                    AS became_customers,
       RANK() OVER (ORDER BY 1.0 * SUM(sql_or_better) / COUNT(*) DESC) AS rank
FROM (
  SELECT source, is_customer,
         (is_customer = 1 OR stage_key IN ('sales_qualified', 'open_opportunity')) AS sql_or_better
  FROM v_lead_lifecycle
)
GROUP BY source
ORDER BY rank, leads DESC;
-- Result: Paid Search is best, 19 of 34 leads (55.9%) SQL-or-better, and 12 became customers.
--   Trade Show 53.3% | Referral 50.0% | Website 47.5% | Webinar 44.1% | Outbound 37.5% | Partner 36.1%
--   Caveat: 30-40 leads per source, so one lead moves a share by ~3 points; treat the top three as close.


-- Q5: Which customers have a high-severity open ticket, ranked by value?
-- Open = Open, Pending or Escalated. Value = lifetime value (sum of all orders).
SELECT RANK() OVER (ORDER BY v.lifetime_value DESC)  AS rank,
       v.lead_id, v.full_name, v.company,
       v.lifetime_value,
       GROUP_CONCAT(t.ticket_id || ' ' || t.status || ' since ' || t.opened_date, '; ') AS high_open_tickets,
       v.contract_end_date,
       v.stage, v.team
FROM v_lead_lifecycle v
JOIN fact_ticket t ON t.lead_id = v.lead_id AND t.is_open = 1 AND t.severity = 'High'
WHERE v.is_customer = 1
GROUP BY v.lead_id
ORDER BY rank, v.lead_id;
-- Result: 7 customers, all routed to Service (P1).
--   1 L0118 Pioneer Finance 91   $120,000  T00042 Open      (new customer, ordered 2026-11-10)
--   2 L0139 Apex Foods 36         $60,000  T00053 Escalated (contract ends 2026-12-15: renewal at risk)
--   2 L0175 Summit Labs 79        $60,000  T00065 Open      (contract ends 2026-11-28: renewal at risk)
--   4 L0228 Apex Health 48        $24,000  T00079 Escalated (former customer, lapsed 2026-08-03)
--   5 L0133 Cedar Studio 72       $12,000  T00049 Escalated (former customer; merged with duplicate L9006)
--   6 L0037 Pioneer Logistics 58   $5,000  T00017 Open      (former customer)
--   6 L0123 North Finance 65       $5,000  T00044 Open      (contract ends 2026-12-21)
