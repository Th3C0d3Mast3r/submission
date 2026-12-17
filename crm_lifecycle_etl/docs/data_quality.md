# Data quality (Part B)

What the 2026-11-16 extract contains, and what the pipeline does with each problem. Each row is handled one of three ways:

- **Fixed:** the value is normalised, and nothing is lost.
- **Flagged:** the row is kept, the bad field is blanked, and the problem is written to `dim_lead.dq_flags` and to the `data_quality_flags` column of the queue files.
- **Quarantined:** the row is rejected. It goes to the `rejects` table and `output/rejects.csv` with its file, line number, reason code, every problem found and the raw row.

A row is quarantined only when it **can't be used safely**. A lead with a bad phone but a good email still gets worked; it just carries a flag.

## Findings and handling

| Problem | Where | Count | Handling |
|---|---|---|---|
| Three date formats: `2026-11-16`, `16/11/2026`, `16-Nov-2026` | all files | many | **Fixed.** Slash dates are **day-first**: the dictionary says DD/MM, and on that reading every contract in `orders.csv` is exactly 365 days. Month names are parsed without relying on the OS locale. Impossible dates (31/02) are errors |
| Same person, different `lead_id` (email in different case or with padding) | leads | 10 (L9000–L9009) | **Merged** into the oldest record. Blank fields are filled from the copy. Children are re-pointed to the survivor, and `source_lead_id` is kept. Logged in `lead_merges` / `output/lead_merges.csv` |
| Anonymous leads: no email and no phone | leads | 5 (L8000–L8004) | **Quarantined** `no_contact_details`. No team can work them |
| Invalid email (`john.doe@@mail.com`) and no phone | leads | 4 (L8500–L8503) | **Quarantined** `no_contact_details` |
| Placeholder phone `12345` | leads | 66 | **Flagged** `phone:invalid`; the email still works |
| Missing `company_size` | leads | 12 | **Flagged**. Routed to Inside Sales, since Enterprise needs evidence of size |
| Country written 10 ways (`USA`, `US`, `United States`, `india`, `UK`, …) | leads | 5 countries | **Fixed** to ISO-2 codes (US, IN, GB, DE, AE) |
| Status and stage casing (`NEW`, `new`, `proposal`) | leads, opportunities | many | **Fixed** to the dictionary's spelling |
| Phone formats (`(885) 555-6147`, `+91 98778 34855`) | leads | all | **Fixed** to E.164 (`+18855556147`). Ten digits with no prefix are read as North American |
| Amounts with `$` and thousands separators | opportunities, orders | many | **Fixed** to exact decimals; zero or negative amounts are errors |
| Names in all caps or all lower case | leads | some | **Fixed** to title case; mixed-case names (`McDonald`) are left alone |
| Exact duplicate rows | activities | 6 | **Quarantined** `duplicate_row` (the first copy is kept) |
| Activities for leads that don't exist (L777x) | activities | 6 | **Quarantined** `orphan_lead_id` |
| Activities belonging to quarantined leads | activities | 5 | **Quarantined** `parent_lead_rejected`, kept apart from orphans because the fix is different |
| Activities dated after the extract date | activities | 4 | **Quarantined** `future_date`. This is a clock or entry error, not a forecast |
| Orders and tickets for leads that don't exist | orders 2, tickets 1 | 3 | **Quarantined** `orphan_lead_id`. The orders are real revenue, so they're worth chasing in the CRM |
| Activities dated before their lead's `created_date` | activities | 64 | **Kept.** Usually tracking from before the form fill (web visits, opens); a CRM record is created later than the first touch |

**Totals (rows in → clean + rejected + merged):**

| File | In | Clean | Rejected | Merged |
|---|---|---|---|---|
| leads.csv | 259 | 240 | 9 | 10 |
| activities.csv | 963 | 942 | 21 | |
| opportunities.csv | 99 | 99 | 0 | |
| orders.csv | 68 | 66 | 2 | |
| tickets.csv | 82 | 81 | 1 | |

The pipeline asserts these totals reconcile on every run, so no row can disappear without being counted.

## Reason codes

| Code | Meaning |
|---|---|
| `missing_id` | Primary key is blank |
| `duplicate_row` | Exact copy of an earlier row (first copy kept) |
| `conflicting_duplicate_id` | Same ID, different content. **Every** copy is rejected, because we can't know which is right |
| `no_contact_details` | Lead with neither a valid email nor a valid phone |
| `invalid_value` | A required field can't be parsed (bad date, unknown status, bad amount). The detail lists every problem in the row, not just the first |
| `future_date` | Event dated after the extract date (or a closed deal closing in the future) |
| `orphan_lead_id` | Points at a lead that isn't in the extract |
| `parent_lead_rejected` | Points at a lead that was quarantined |
| `contract_end_not_after_order` | Contract ends on or before its order date |

## Gates on the whole run

Checked after cleaning and **before** anything is loaded (`crm_etl/quality.py`, limits in `config/rules.toml`):

- No file may reject more than 20% of its rows (today's worst is 3.5%).
- At least one clean lead.
- Clean leads may not drop by more than 50% against the last successful run.

If a gate fails, the run is recorded as `failed` in `etl_runs`, the warehouse and queue files keep the last good data, and the process exits with code 2.
