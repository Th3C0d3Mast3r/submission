"""Shared fixtures and small builders so each test states only what it is about."""
from __future__ import annotations

import shutil
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from crm_etl.config import load_rules
from crm_etl.lifecycle import LeadFacts
from crm_etl.models import Activity, Lead, Opportunity, Order, Ticket

ROOT = Path(__file__).resolve().parent.parent
TODAY = date(2026, 11, 16)


@pytest.fixture(scope="session")
def rules():
    return load_rules(ROOT / "config" / "rules.toml")


@pytest.fixture
def workdir(tmp_path):
    """A private copy of the raw data, config and output folders for one test."""
    shutil.copytree(ROOT / "data" / "raw", tmp_path / "raw")
    shutil.copy(ROOT / "config" / "rules.toml", tmp_path / "rules.toml")
    return tmp_path


def days_ago(n: int) -> date:
    return TODAY - timedelta(days=n)


def lead(**kw) -> Lead:
    base = Lead(lead_id="L1", first_name="Ada", last_name="Lovelace", email="ada@example.com", phone=None,
                company="Analytical Ltd", company_size=50, industry="Software", country="GB", source="Website",
                lead_status="Working", created_date=days_ago(200), owner="a.rao")
    return replace(base, **kw)


def activity(kind: str, age: int, lead_id: str = "L1", n: int = 1) -> Activity:
    return Activity(f"A{kind}{age}{n}", lead_id, lead_id, kind, days_ago(age))


def order(age: int, *, length: int = 365, amount: int = 12000, lead_id: str = "L1", oid: str = "O1") -> Order:
    return Order(oid, lead_id, lead_id, days_ago(age), Decimal(amount), days_ago(age) + timedelta(days=length))


def opportunity(stage: str, *, close_in: int = 30, amount: int = 10000, lead_id: str = "L1") -> Opportunity:
    return Opportunity("P1", lead_id, lead_id, stage, Decimal(amount), TODAY + timedelta(days=close_in))


def ticket(status: str = "Open", severity: str = "High", age: int = 3, tid: str = "T1", lead_id: str = "L1") -> Ticket:
    return Ticket(tid, lead_id, lead_id, days_ago(age), status, severity)


def facts(rules, *, the_lead=None, activities=(), opps=(), orders=(), tickets=(), as_of=TODAY) -> LeadFacts:
    from crm_etl.lifecycle import build_facts
    l = the_lead or lead()
    return build_facts([l], list(activities), list(opps), list(orders), list(tickets), as_of, rules)[0]
