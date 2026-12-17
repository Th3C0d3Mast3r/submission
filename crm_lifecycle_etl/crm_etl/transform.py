"""Transform: validate and clean every record, de-duplicate leads, and quarantine what we cannot
trust. Nothing is dropped silently: every row that does not reach the warehouse becomes a Reject
with a reason code and a human-readable detail.

Policy
  Leads are rejected only when they cannot be used at all: no id, no valid created_date, or
  *no way to contact them* (neither a valid email nor a valid phone). Smaller problems (a bad
  country, a missing company size) keep the lead and are recorded as data-quality flags.
  Child records are rejected when they cannot be attached to a lead or a core field is broken.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date
from typing import Callable, Iterable

from .extract import RawRow
from .models import Activity, Lead, LeadMerge, Opportunity, Order, Reject, Ticket
from .parsers import (ACTIVITY_TYPES, LEAD_STATUSES, OPP_STAGES, SEVERITIES, TICKET_STATUSES, InvalidValue, blank,
                      clean_name, clean_text, parse_amount, parse_choice, parse_company_size, parse_country,
                      parse_date, parse_email, parse_phone)

# Reason codes used in the rejects file (documented in docs/data_quality.md).
MISSING_ID = "missing_id"
DUPLICATE_ROW = "duplicate_row"
CONFLICTING_DUPLICATE_ID = "conflicting_duplicate_id"
NO_CONTACT = "no_contact_details"
INVALID_VALUE = "invalid_value"
FUTURE_DATE = "future_date"
ORPHAN = "orphan_lead_id"
PARENT_REJECTED = "parent_lead_rejected"
BAD_CONTRACT = "contract_end_not_after_order"


# --------------------------------------------------------------------------- duplicate ids

def resolve_duplicate_ids(rows: list[RawRow], id_field: str, file: str) -> tuple[list[RawRow], list[Reject]]:
    """Exact copies: keep the first, reject the rest as duplicate_row.
    Same id, different content: reject every copy (we cannot know which one is right)."""
    groups: dict[str, list[RawRow]] = defaultdict(list)
    kept: list[RawRow] = []
    rejects: list[Reject] = []
    for row in rows:
        key = row.values[id_field].strip()
        if not key:
            rejects.append(Reject(file, row.line, None, MISSING_ID, f"{id_field} is blank", row.values))
        else:
            groups[key].append(row)
    for key, copies in groups.items():
        if len(copies) == 1:
            kept.append(copies[0])
            continue
        lines = [r.line for r in copies]
        if all(r.values == copies[0].values for r in copies):
            kept.append(copies[0])
            rejects.extend(Reject(file, r.line, key, DUPLICATE_ROW,
                                  f"exact copy of line {copies[0].line}; one copy kept", r.values)
                           for r in copies[1:])
        else:
            rejects.extend(Reject(file, r.line, key, CONFLICTING_DUPLICATE_ID,
                                  f"{id_field} {key} appears on lines {lines} with different content", r.values)
                           for r in copies)
    kept.sort(key=lambda r: r.line)
    return kept, rejects


class _Collector:
    """Gathers per-field problems for one row so the reject detail lists all of them at once."""

    def __init__(self):
        self.problems: list[tuple[str, str]] = []

    def take(self, fn: Callable, *args, code: str = INVALID_VALUE, field: str = ""):
        try:
            return fn(*args)
        except InvalidValue as exc:
            self.problems.append((code, f"{field}: {exc}" if field else str(exc)))
            return None

    def reject(self, file: str, row: RawRow, record_id: str) -> Reject | None:
        if not self.problems:
            return None
        return Reject(file, row.line, record_id, self.problems[0][0], "; ".join(d for _, d in self.problems), row.values)


def _not_future(value: date | None, extract_date: date, field: str, c: _Collector) -> date | None:
    if value is not None and value > extract_date:
        c.problems.append((FUTURE_DATE, f"{field}: {value.isoformat()} is after the extract date {extract_date.isoformat()}"))
        return None
    return value


# --------------------------------------------------------------------------- leads

def clean_leads(rows: list[RawRow], extract_date: date) -> tuple[list[Lead], list[Reject]]:
    rows, rejects = resolve_duplicate_ids(rows, "lead_id", "leads.csv")
    leads: list[Lead] = []
    for row in rows:
        v = row.values
        lead_id = v["lead_id"].strip()
        c = _Collector()
        created = _not_future(c.take(parse_date, v["created_date"], field="created_date"), extract_date, "created_date", c)

        flags: list[str] = []

        def optional(fn, raw, field):
            if blank(raw):
                flags.append(f"{field}:missing")
                return None
            try:
                return fn(raw)
            except InvalidValue as exc:
                flags.append(f"{field}:invalid ({exc})")
                return None

        email = optional(parse_email, v["email"], "email")
        phone = optional(parse_phone, v["phone"], "phone")
        if email is None and phone is None:
            problems = [f for f in flags if f.startswith(("email", "phone"))]
            c.problems.append((NO_CONTACT, "no valid email or phone: " + "; ".join(problems)))

        if reject := c.reject("leads.csv", row, lead_id):
            rejects.append(reject)
            continue

        leads.append(Lead(
            lead_id=lead_id,
            first_name=clean_name(v["first_name"]),
            last_name=clean_name(v["last_name"]),
            email=email,
            phone=phone,
            company=clean_text(v["company"]),
            company_size=optional(parse_company_size, v["company_size"], "company_size"),
            industry=clean_text(v["industry"]),
            country=optional(parse_country, v["country"], "country"),
            source=clean_text(v["source"]) or "Unknown",
            lead_status=optional(lambda r: parse_choice(r, LEAD_STATUSES, "lead_status"), v["lead_status"], "lead_status"),
            created_date=created,
            owner=clean_text(v["owner"]),
            dq_flags=tuple(f for f in flags if not f.startswith("phone:missing")),  # most leads have no phone; not news
        ))
    return leads, rejects


# --------------------------------------------------------------------------- de-duplication

_FILLABLE = ("phone", "company", "company_size", "industry", "country", "owner", "lead_status")


def dedupe_leads(leads: list[Lead]) -> tuple[list[Lead], dict[str, str], list[LeadMerge]]:
    """The same person (same cleaned email) captured more than once becomes one lead.

    Survivor = the earliest-created record (ties: lowest lead_id): it is the original relationship,
    and in this extract the copies are recent re-captures. Blank fields on the survivor are filled
    from the copies. Returns (master leads, source_id -> master_id for every lead, merge log).
    """
    by_email: dict[str, list[Lead]] = defaultdict(list)
    masters: list[Lead] = []
    for lead in leads:
        (by_email[lead.email].append(lead) if lead.email else masters.append(lead))

    merges: list[LeadMerge] = []
    for email, group in by_email.items():
        group.sort(key=lambda l: (l.created_date, l.lead_id))
        survivor, copies = group[0], group[1:]
        if not copies:
            masters.append(survivor)
            continue
        filled = {}
        notes = []
        for field in _FILLABLE:
            if getattr(survivor, field) is None:
                donor = next((getattr(c, field) for c in copies if getattr(c, field) is not None), None)
                if donor is not None:
                    filled[field] = donor
                    notes.append(f"{field} taken from a copy")
        statuses = {l.lead_status for l in group if l.lead_status}
        flags = [f for f in survivor.dq_flags if f.split(":")[0] not in filled]
        if len(statuses) > 1:
            flags.append(f"lead_status:conflict between duplicates ({', '.join(sorted(statuses))})")
        masters.append(replace(survivor, **filled, dq_flags=tuple(flags),
                               merged_from=tuple(c.lead_id for c in copies)))
        for c in copies:
            merges.append(LeadMerge(survivor.lead_id, c.lead_id, email,
                                    f"same email; kept {survivor.lead_id} (created {survivor.created_date}, earliest)"
                                    + (f"; {', '.join(notes)}" if notes else "")))

    id_map = {l.lead_id: l.lead_id for l in masters}
    id_map.update({m.merged_lead_id: m.master_lead_id for m in merges})
    masters.sort(key=lambda l: l.lead_id)
    return masters, id_map, merges


# --------------------------------------------------------------------------- children

@dataclass(frozen=True)
class LeadIndex:
    master_of: dict[str, str]          # every accepted source lead_id -> master lead_id
    rejected: frozenset[str]           # lead_ids that were quarantined

    def resolve(self, raw_lead_id: str, c: _Collector) -> str | None:
        lead_id = raw_lead_id.strip()
        if not lead_id:
            c.problems.insert(0, (ORPHAN, "lead_id is blank"))
        elif lead_id in self.rejected:
            c.problems.insert(0, (PARENT_REJECTED, f"lead {lead_id} was quarantined (see its own reject row)"))
        elif lead_id not in self.master_of:
            c.problems.insert(0, (ORPHAN, f"lead {lead_id} does not exist in leads.csv"))
        else:
            return self.master_of[lead_id]
        return None


def _clean_children(rows: list[RawRow], file: str, id_field: str, build: Callable[[dict, _Collector], dict],
                    make: Callable[..., object], index: LeadIndex) -> tuple[list, list[Reject]]:
    rows, rejects = resolve_duplicate_ids(rows, id_field, file)
    out = []
    for row in rows:
        c = _Collector()
        fields = build(row.values, c)
        master = index.resolve(row.values["lead_id"], c)
        record_id = row.values[id_field].strip()
        if reject := c.reject(file, row, record_id):
            rejects.append(reject)
        else:
            out.append(make(**{id_field: record_id, "lead_id": master,
                               "source_lead_id": row.values["lead_id"].strip(), **fields}))
    return out, rejects


def clean_activities(rows: list[RawRow], index: LeadIndex, extract_date: date):
    def build(v, c):
        return {
            "activity_type": c.take(parse_choice, v["activity_type"], ACTIVITY_TYPES, "activity_type"),
            "activity_date": _not_future(c.take(parse_date, v["activity_date"], field="activity_date"),
                                         extract_date, "activity_date", c),
        }
    return _clean_children(rows, "activities.csv", "activity_id", build, Activity, index)


def clean_opportunities(rows: list[RawRow], index: LeadIndex, extract_date: date):
    def build(v, c):
        stage = c.take(parse_choice, v["stage"], OPP_STAGES, "stage")
        close = c.take(parse_date, v["close_date"], field="close_date")
        if stage and stage.startswith("Closed"):  # a deal cannot have closed in the future
            close = _not_future(close, extract_date, "close_date", c)
        return {"stage": stage, "amount": c.take(parse_amount, v["amount"], field="amount"), "close_date": close}
    return _clean_children(rows, "opportunities.csv", "opp_id", build, Opportunity, index)


def clean_orders(rows: list[RawRow], index: LeadIndex, extract_date: date):
    def build(v, c):
        ordered = _not_future(c.take(parse_date, v["order_date"], field="order_date"), extract_date, "order_date", c)
        ends = c.take(parse_date, v["contract_end_date"], field="contract_end_date")
        if ordered and ends and ends <= ordered:
            c.problems.append((BAD_CONTRACT, f"contract ends {ends} on or before the order date {ordered}"))
        return {"order_date": ordered, "amount": c.take(parse_amount, v["amount"], field="amount"),
                "contract_end_date": ends}
    return _clean_children(rows, "orders.csv", "order_id", build, Order, index)


def clean_tickets(rows: list[RawRow], index: LeadIndex, extract_date: date):
    def build(v, c):
        return {
            "opened_date": _not_future(c.take(parse_date, v["opened_date"], field="opened_date"),
                                       extract_date, "opened_date", c),
            "status": c.take(parse_choice, v["status"], TICKET_STATUSES, "status"),
            "severity": c.take(parse_choice, v["severity"], SEVERITIES, "severity"),
        }
    return _clean_children(rows, "tickets.csv", "ticket_id", build, Ticket, index)


# --------------------------------------------------------------------------- all together

@dataclass(frozen=True)
class CleanData:
    leads: list[Lead]
    activities: list[Activity]
    opportunities: list[Opportunity]
    orders: list[Order]
    tickets: list[Ticket]
    id_map: dict[str, str]
    merges: list[LeadMerge]
    rejects: list[Reject]


def transform(raw: dict[str, list[RawRow]], extract_date: date) -> CleanData:
    leads, rejects = clean_leads(raw["leads.csv"], extract_date)
    masters, id_map, merges = dedupe_leads(leads)
    rejected_ids = frozenset(r.record_id for r in rejects if r.record_id) - set(id_map)
    index = LeadIndex(master_of=id_map, rejected=rejected_ids)

    activities, r_a = clean_activities(raw["activities.csv"], index, extract_date)
    opportunities, r_p = clean_opportunities(raw["opportunities.csv"], index, extract_date)
    orders, r_o = clean_orders(raw["orders.csv"], index, extract_date)
    tickets, r_t = clean_tickets(raw["tickets.csv"], index, extract_date)
    return CleanData(masters, activities, opportunities, orders, tickets, id_map, merges,
                     rejects + r_a + r_p + r_o + r_t)


def ids(records: Iterable, attr: str) -> list[str]:
    return [getattr(r, attr) for r in records]
