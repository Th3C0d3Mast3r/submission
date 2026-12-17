"""Classify every clean lead into exactly one lifecycle stage and route it to one team.

Design (full write-up in docs/lifecycle_design.md):
  * Facts first: everything about a lead is reduced to a LeadFacts object, as of a given date.
    Events dated after `as_of` are ignored, so a past date can be replayed for snapshots.
  * Behaviour beats labels: a lead with an order is a customer even if lead_status says "New";
    lead_status is used only where the data has nothing better (Qualified / Lost / Disqualified).
  * One stage per lead: stage rules are evaluated in the configured precedence order and the
    first match wins. The order encodes "who must act first" (an escalated ticket outranks a
    renewal, a renewal outranks onboarding, a live deal outranks a marketing score...).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Callable

from .config import Rules
from .models import Activity, Lead, Opportunity, Order, Ticket
from .scoring import lead_score

INTENT_WINDOW_DAYS = 14   # a demo request this recent makes an SQL a P1


@dataclass(frozen=True)
class LeadFacts:
    lead: Lead
    as_of: date
    score: float
    last_activity: date | None
    recent_demo_request: date | None
    orders: tuple[Order, ...]
    open_opportunity: Opportunity | None
    lost_opportunity: Opportunity | None
    open_tickets: tuple[Ticket, ...]

    @property
    def is_customer(self) -> bool:
        return bool(self.orders)

    @property
    def first_order_date(self) -> date | None:
        return min((o.order_date for o in self.orders), default=None)

    @property
    def contract_end(self) -> date | None:
        """The latest contract end: a renewal order extends the relationship."""
        return max((o.contract_end_date for o in self.orders), default=None)

    @property
    def days_to_contract_end(self) -> int | None:
        return (self.contract_end - self.as_of).days if self.contract_end else None

    @property
    def lifetime_value(self) -> Decimal:
        return sum((o.amount for o in self.orders), Decimal(0))

    @property
    def blocking_tickets(self) -> tuple[Ticket, ...]:
        return tuple(t for t in self.open_tickets if t.is_blocking)


@dataclass(frozen=True)
class Routing:
    stage_key: str
    stage: str
    team: str
    priority: str
    reason: str


# --------------------------------------------------------------------------- facts

def build_facts(leads: list[Lead], activities: list[Activity], opportunities: list[Opportunity],
                orders: list[Order], tickets: list[Ticket], as_of: date, rules: Rules) -> list[LeadFacts]:
    acts, opps, ords, tks = (defaultdict(list) for _ in range(4))
    for a in activities:
        if a.activity_date <= as_of:
            acts[a.lead_id].append(a)
    for p in opportunities:
        opps[p.lead_id].append(p)
    for o in orders:
        if o.order_date <= as_of:
            ords[o.lead_id].append(o)
    for t in tickets:
        if t.opened_date <= as_of:
            tks[t.lead_id].append(t)

    facts = []
    for lead in leads:
        if lead.created_date > as_of:
            continue  # replaying a past day: this lead did not exist yet
        la = acts[lead.lead_id]
        demos = [a.activity_date for a in la
                 if a.activity_type == "demo_request" and (as_of - a.activity_date).days <= INTENT_WINDOW_DAYS]
        open_opps = sorted((p for p in opps[lead.lead_id] if p.is_open), key=lambda p: (p.close_date, p.opp_id))
        lost = sorted((p for p in opps[lead.lead_id] if p.stage == "Closed Lost"), key=lambda p: p.close_date)
        facts.append(LeadFacts(
            lead=lead,
            as_of=as_of,
            score=lead_score(la, as_of, rules),
            last_activity=max((a.activity_date for a in la), default=None),
            recent_demo_request=max(demos, default=None),
            orders=tuple(sorted(ords[lead.lead_id], key=lambda o: (o.order_date, o.order_id))),
            open_opportunity=open_opps[0] if open_opps else None,
            lost_opportunity=lost[-1] if lost else None,
            open_tickets=tuple(sorted((t for t in tks[lead.lead_id] if t.is_open), key=lambda t: t.opened_date)),
        ))
    return facts


# --------------------------------------------------------------------------- helpers

def _money(value: Decimal | float) -> str:
    return f"${value:,.0f}"


def _sales_team(f: LeadFacts, rules: Rules, deal_amount: Decimal | None = None) -> tuple[str, str]:
    size = f.lead.company_size
    if size is not None and size >= rules.threshold("enterprise_company_size"):
        return "Enterprise Sales", f"{size:,} employees"
    if deal_amount is not None and deal_amount >= rules.threshold("enterprise_deal_amount"):
        return "Enterprise Sales", f"deal of {_money(deal_amount)}"
    return "Inside Sales", f"{size:,} employees" if size is not None else "company size unknown"


def _bump(priority: int, steps: int = 1) -> int:
    return max(1, priority - steps)


def _ticket_summary(tickets: tuple[Ticket, ...]) -> str:
    return ", ".join(f"{t.ticket_id} {t.severity} {t.status} since {t.opened_date}" for t in tickets)


def _since_last_touch(f: LeadFacts) -> int:
    return (f.as_of - (f.last_activity or f.lead.created_date)).days


# --------------------------------------------------------------------------- stage rules
# Each returns (priority 1-4, team or None to use the stage's team, reason) when the lead
# matches the stage's entry condition, or None when it does not.

Match = tuple[int, str | None, str] | None


def service_escalation(f: LeadFacts, r: Rules) -> Match:
    blocking = f.blocking_tickets
    if not blocking:
        return None
    who = "customer" if f.is_customer else "contact (not a customer yet)"
    return 1, None, (f"Unresolved high-severity or escalated ticket for this {who}: {_ticket_summary(blocking)}. "
                     "Resolve it before any sales, renewal or marketing contact.")


def renewal_due(f: LeadFacts, r: Rules) -> Match:
    days = f.days_to_contract_end
    if not f.is_customer or days is None or not 0 <= days <= r.threshold("renewal_window_days"):
        return None
    priority = 1 if days <= 30 else 2 if days <= 60 else 3
    extra = f" Also has open lower-severity ticket(s): {_ticket_summary(f.open_tickets)}." if f.open_tickets else ""
    return priority, None, (f"Contract ends {f.contract_end} (in {days} days). Lifetime value "
                            f"{_money(f.lifetime_value)} over {len(f.orders)} order(s).{extra}")


def lapsed_customer(f: LeadFacts, r: Rules) -> Match:
    days = f.days_to_contract_end
    if not f.is_customer or days is None or days >= 0:
        return None
    lapsed = -days
    priority = 2 if lapsed <= 90 else 3 if lapsed <= 365 else 4
    return priority, None, (f"Contract ended {f.contract_end} ({lapsed} days ago) and was not renewed. "
                            f"Lifetime value {_money(f.lifetime_value)}.")


def onboarding(f: LeadFacts, r: Rules) -> Match:
    if not f.is_customer:
        return None
    age = (f.as_of - f.first_order_date).days
    if age > r.threshold("onboarding_days"):
        return None
    return (2 if age <= 30 else 3), None, (f"New customer: first order {f.first_order_date} ({age} days ago), "
                                           f"{_money(f.lifetime_value)}. Contract runs to {f.contract_end}.")


def active_customer(f: LeadFacts, r: Rules) -> Match:
    if not f.is_customer:
        return None
    high = f.lifetime_value >= Decimal(str(r.threshold("high_value_customer")))
    note = f" Open ticket(s): {_ticket_summary(f.open_tickets)}." if f.open_tickets else ""
    return (3 if high else 4), None, (f"Active customer, contract to {f.contract_end} "
                                      f"({f.days_to_contract_end} days). Lifetime value {_money(f.lifetime_value)}"
                                      f"{' (high value)' if high else ''}.{note}")


def open_opportunity(f: LeadFacts, r: Rules) -> Match:
    opp = f.open_opportunity
    if opp is None:
        return None
    team, why_team = _sales_team(f, r, opp.amount)
    priority = {"Negotiation": 1, "Proposal": 2, "Qualification": 3}[opp.stage]
    days = (opp.close_date - f.as_of).days
    if days < 0:
        timing = f"expected close {opp.close_date} has passed; update or close the deal"
        priority = min(priority, 2)
    else:
        timing = f"expected close {opp.close_date} (in {days} days)"
        if days <= 14:
            priority = _bump(priority)
    return priority, team, (f"Open {opp.stage} deal {opp.opp_id} for {_money(opp.amount)}, {timing}. "
                            f"{team}: {why_team}. Lead score {f.score:g}.")


def disqualified(f: LeadFacts, r: Rules) -> Match:
    if f.lead.lead_status != "Disqualified":
        return None
    return 4, None, ("Disqualified by sales: not a fit. No sales outreach; marketing emails only, "
                     "and only if the contact has opted in.")


def lost(f: LeadFacts, r: Rules) -> Match:
    if f.lead.lead_status != "Lost" and f.lost_opportunity is None:
        return None
    lost_on = f.lost_opportunity.close_date if f.lost_opportunity else (f.last_activity or f.lead.created_date)
    days = (f.as_of - lost_on).days
    cooloff = int(r.threshold("lost_cooloff_days"))
    what = (f"Lost deal {f.lost_opportunity.opp_id} ({_money(f.lost_opportunity.amount)}) closed {lost_on}"
            if f.lost_opportunity else f"Marked Lost; last touch {lost_on}")
    if days < cooloff:
        return 4, "Marketing Nurture", f"{what} ({days} days ago). Cooling off for {cooloff} days before re-approach."
    return 3, "Reactivation", f"{what} ({days} days ago). Cool-off over: worth a fresh approach. Lead score {f.score:g}."


def sales_qualified(f: LeadFacts, r: Rules) -> Match:
    by_score = f.score >= r.threshold("sql_score")
    by_status = f.lead.lead_status == "Qualified"
    if not (by_score or by_status):
        return None
    team, why_team = _sales_team(f, r)
    why = f"lead score {f.score:g} (SQL at {r.threshold('sql_score'):g})" if by_score else "qualified by sales"
    hot = f.recent_demo_request is not None or f.score >= 80
    demo = f", demo requested {f.recent_demo_request}" if f.recent_demo_request else ""
    return (1 if hot else 2), team, f"Sales-ready: {why}{demo}. No open deal yet: create one. {team}: {why_team}."


def new_inbound(f: LeadFacts, r: Rules) -> Match:
    age = (f.as_of - f.lead.created_date).days
    if age > r.threshold("new_lead_days") or f.lead.lead_status not in (None, "New"):
        return None
    return 2, None, f"New lead captured {f.lead.created_date} ({age} days ago) via {f.lead.source}: call within a day."


def dormant(f: LeadFacts, r: Rules) -> Match:
    quiet = _since_last_touch(f)
    if quiet < r.threshold("dormant_after_days"):
        return None
    last = f"last activity {f.last_activity}" if f.last_activity else f"no activity since created {f.lead.created_date}"
    return 4, None, f"Dormant: {last} ({quiet} days). Re-engagement campaign."


def marketing_qualified(f: LeadFacts, r: Rules) -> Match:
    if f.score < r.threshold("mql_score"):
        return None
    return 3, None, (f"Marketing-qualified: lead score {f.score:g} (MQL at {r.threshold('mql_score'):g}, "
                     f"SQL at {r.threshold('sql_score'):g}). Qualification call.")


def subscriber(f: LeadFacts, r: Rules) -> Match:
    return 4, None, f"Early stage: lead score {f.score:g}, last touch {_since_last_touch(f)} days ago. Nurture by email."


STAGE_RULES: dict[str, Callable[[LeadFacts, Rules], Match]] = {
    fn.__name__: fn for fn in (service_escalation, renewal_due, lapsed_customer, onboarding, active_customer,
                               open_opportunity, disqualified, lost, sales_qualified, new_inbound, dormant,
                               marketing_qualified, subscriber)
}


def classify(f: LeadFacts, rules: Rules) -> Routing:
    for key in rules.precedence:
        match = STAGE_RULES[key](f, rules)
        if match is not None:
            priority, team, reason = match
            stage = rules.stages[key]
            return Routing(key, stage.name, team or stage.team, f"P{priority}", reason)
    raise AssertionError("the last stage in precedence must match every lead")  # 'subscriber' always matches
