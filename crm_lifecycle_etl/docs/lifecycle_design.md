# Lifecycle design (Part A)

Every clean lead gets **exactly one stage and one owning team** each day, plus a priority (P1 = today, P4 = whenever) and a reason a rep can act on.

## Principles

1. **Behaviour beats labels.** Orders, deals, tickets and activity decide the stage. `lead_status` is a rep's manual label. It's used only where the data has nothing better: *Qualified*, *Lost* and *Disqualified*. A lead with an order is a customer even if its status still says "New".
2. **The most urgent need wins.** A lead can match several stages. Stages are checked in a fixed **precedence order** and the first match wins. The order answers one question: *who must act first?*
3. **Only data in the extracts.** Every entry condition below uses only columns we receive. Thresholds live in `config/rules.toml` (version `2026-11-v1`), not in code.

## Lead score (0–100)

Activities decay with a **60-day half-life**, count for a maximum of 365 days, and the total is capped at 100.

| Activity | Points | Why |
|---|---|---|
| demo_request | 30 | Explicit buying intent |
| meeting | 20 | Two-way conversation with sales |
| form_submit | 12 | Gave details on purpose |
| call | 8 | Real contact, but often outbound and one-sided |
| web_visit | 3 | Interest, but cheap |
| email_open | 1 | Weakest signal; inflated by mail privacy tools |

Calibrated on this extract: about 10% of open prospects reach 60 (SQL) and about 30% reach 25 (MQL).

## Stages, in precedence order

"Customer" means at least one order. "Contract end" means the **latest** contract end across all orders, because a renewal order extends the relationship. *Today* is the `--as-of` date.

| # | Stage | Entry condition | Team | Priority |
|---|---|---|---|---|
| 1 | **Customer – At Risk** | Any unresolved ticket (Open, Pending or Escalated) that is High severity *or* Escalated. Applies to prospects too. | Service | P1 |
| 2 | **Customer – Renewal Due** | Customer whose contract ends in 0–90 days | Renewals | P1 ≤30 d, P2 ≤60 d, P3 ≤90 d |
| 3 | **Former Customer** | Customer whose contract has ended, with no renewal | Win-back | P2 ≤90 d ago, P3 ≤1 y, P4 older |
| 4 | **Customer – Onboarding** | Customer whose first order was within 90 days | Customer Success (Onboarding) | P2 first 30 d, then P3 |
| 5 | **Customer – Active** | Any other customer | Account Management | P3 if lifetime value ≥ $100k, else P4 |
| 6 | **Opportunity** | Open deal (Qualification, Proposal or Negotiation) | Enterprise Sales if ≥500 employees or deal ≥ $50k, else Inside Sales | Negotiation P1, Proposal P2, Qualification P3. One level up if closing within 14 days; P2 if the close date has passed |
| 7 | **Disqualified** | `lead_status` = Disqualified | Marketing Nurture (no sales contact) | P4 |
| 8 | **Lost** | `lead_status` = Lost, or a Closed Lost deal | Marketing Nurture for a 90-day cool-off, then Reactivation | P4, then P3 |
| 9 | **SQL** | Score ≥ 60, or `lead_status` = Qualified | Enterprise Sales (≥500 employees) or Inside Sales | P1 if a demo was requested in the last 14 days or score ≥ 80, else P2 |
| 10 | **New Lead** | Created in the last 7 days and status New or blank | Inside Sales (speed to lead) | P2 |
| 11 | **Dormant** | No activity for 90+ days (or none since creation 90+ days ago) | Reactivation | P4 |
| 12 | **MQL** | Score ≥ 25 | Inside Sales (qualification call) | P3 |
| 13 | **Subscriber** | Everything else (catch-all) | Marketing Nurture | P4 |

### Why this order

- **Service first.** The brief's own pain point: "customers with escalated tickets get sales emails". Nobody sells to, renews or nurtures someone whose problem is unresolved. Lower-severity open tickets don't block; they're shown in the reason, so Renewals or Account Management can see them.
- **Renewals before Win-back, Onboarding and Account Management.** Revenue with a deadline beats revenue without one. The brief's second pain point: "renewals are discovered when they have already lapsed".
- **Customer stages before prospect stages.** A customer's relationship belongs to post-sale teams, whatever their score or status says.
- **Open deal before Disqualified or Lost labels.** A live deal is a fact; a status can be stale.
- **Disqualified and Lost before SQL.** A rep's explicit "no" outranks a marketing score, so sales isn't asked to call someone they already ruled out.
- **SQL before New Lead before Dormant before MQL.** Strongest buying signal first. A brand-new lead is called before it goes cold. A lead silent for 90 days is a reactivation case even if an old score lingers.

## Team ownership

| Team | Owns | Why |
|---|---|---|
| Inside Sales | SQL and Opportunity for smaller companies, MQL qualification, New Leads | High-volume, fast-cycle sales |
| Enterprise Sales | SQL and Opportunity for ≥500 employees or deals ≥ $50k | Large deals need senior reps |
| Customer Success (Onboarding) | First 90 days after the first order | Early churn is decided in onboarding |
| Service | Anyone with a High or Escalated unresolved ticket | Fix first, sell later |
| Renewals | Contracts ending in 90 days | Revenue at risk on a date |
| Win-back | Customers whose contract lapsed | They know the product; different pitch from a cold lead |
| Account Management | Healthy customers mid-contract | Expansion and relationship |
| Marketing Nurture | Subscribers, Disqualified, Lost during cool-off | Low-touch, automated |
| Reactivation | Dormant prospects, Lost after cool-off | Targeted campaigns to restart a conversation |

## Assumed business rules (to confirm with the business)

| # | Assumption | Question for the business |
|---|---|---|
| 1 | Renewal window = 90 days before contract end | "How far ahead do Renewals want a contract in their queue: 60, 90 or 120 days?" |
| 2 | High severity *or* Escalated (unresolved) blocks all outreach; Medium and Low don't | "Should a Medium ticket pause a renewal conversation, or only High and Escalated?" |
| 3 | Enterprise = ≥500 employees or a deal ≥ $50k | "What's the Enterprise Sales cut-off: headcount, deal size, or named accounts?" |
| 4 | SQL = score ≥ 60 (score weights above), or a rep marked them Qualified | "Is a demo request alone enough to hand a lead to sales?" |
| 5 | Lost deals get a 90-day cool-off before Reactivation | "How soon after a lost deal may we contact them again?" |
| 6 | Disqualified leads get marketing email only (if opted in), never sales | "Do we keep disqualified contacts at all, or should they be suppressed?" |
| 7 | The same email = the same person, and the oldest record is the survivor | "Is email the right identity key, or can two people share an inbox (info@…)?" |
| 8 | Contract end = latest across orders; contracts are 12 months | "Can a customer hold several overlapping contracts (multiple products)?" |
| 9 | Onboarding lasts 90 days from the first order (renewal orders don't restart it) | "When does Customer Success hand a customer to Account Management?" |
