"""Clean records. Children carry both the master lead_id (after de-duplication) and the
lead_id they arrived with, so a merge can always be traced back to the source row."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from .parsers import OPEN_OPP_STAGES, OPEN_TICKET_STATUSES


@dataclass(frozen=True)
class Lead:
    lead_id: str
    first_name: str
    last_name: str
    email: str | None
    phone: str | None
    company: str | None
    company_size: int | None
    industry: str | None
    country: str | None
    source: str
    lead_status: str | None
    created_date: date
    owner: str | None
    dq_flags: tuple[str, ...] = ()
    merged_from: tuple[str, ...] = ()   # source lead_ids folded into this one

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.first_name, self.last_name) if p)


@dataclass(frozen=True)
class Activity:
    activity_id: str
    lead_id: str
    source_lead_id: str
    activity_type: str
    activity_date: date


@dataclass(frozen=True)
class Opportunity:
    opp_id: str
    lead_id: str
    source_lead_id: str
    stage: str
    amount: Decimal
    close_date: date

    @property
    def is_open(self) -> bool:
        return self.stage in OPEN_OPP_STAGES


@dataclass(frozen=True)
class Order:
    order_id: str
    lead_id: str
    source_lead_id: str
    order_date: date
    amount: Decimal
    contract_end_date: date


@dataclass(frozen=True)
class Ticket:
    ticket_id: str
    lead_id: str
    source_lead_id: str
    opened_date: date
    status: str
    severity: str

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_TICKET_STATUSES

    @property
    def is_blocking(self) -> bool:
        """An unresolved issue serious enough that nobody should try to sell to this person."""
        return self.is_open and (self.severity == "High" or self.status == "Escalated")


@dataclass(frozen=True)
class Reject:
    source_file: str
    line: int
    record_id: str | None
    reason_code: str
    detail: str
    raw: dict = field(hash=False, compare=False)


@dataclass(frozen=True)
class LeadMerge:
    master_lead_id: str
    merged_lead_id: str
    match_key: str
    detail: str
