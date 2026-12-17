"""Scoring, every stage's entry condition, and the precedence between stages."""
from dataclasses import replace

import pytest

from crm_etl.config import ConfigError, load_rules
from crm_etl.lifecycle import classify
from crm_etl.scoring import lead_score

from conftest import ROOT, TODAY, activity, facts, lead, opportunity, order, ticket


def route(rules, **kw):
    return classify(facts(rules, **kw), rules)


# ---------------------------------------------------------------- scoring

class TestScore:
    def test_half_life(self, rules):
        hl = int(rules.half_life_days)
        assert lead_score([activity("meeting", 0)], TODAY, rules) == 20
        assert lead_score([activity("meeting", hl)], TODAY, rules) == 10

    def test_lookback_and_future_are_ignored(self, rules):
        old = activity("demo_request", rules.lookback_days + 1)
        future = activity("demo_request", -3)
        assert lead_score([old, future], TODAY, rules) == 0

    def test_cap(self, rules):
        many = [activity("demo_request", 0, n=i) for i in range(10)]
        assert lead_score(many, TODAY, rules) == rules.score_cap


# ---------------------------------------------------------------- customer stages

def test_blocking_ticket_beats_everything(rules):
    # In the renewal window AND an escalated ticket: Service first.
    r = route(rules, orders=[order(300)], tickets=[ticket("Escalated", "Medium")])
    assert (r.stage_key, r.team, r.priority) == ("service_escalation", "Service", "P1")


def test_low_severity_open_ticket_does_not_block(rules):
    r = route(rules, orders=[order(300)], tickets=[ticket("Open", "Low")])
    assert r.stage_key == "renewal_due" and "T1 Low Open" in r.reason


def test_closed_high_ticket_does_not_block(rules):
    assert route(rules, orders=[order(100)], tickets=[ticket("Closed", "High")]).stage_key == "active_customer"


@pytest.mark.parametrize("ordered_days_ago, stage, priority", [
    (365, "renewal_due", "P1"),        # ends today: day 0 is still in the window
    (360, "renewal_due", "P1"),        # 5 days left
    (320, "renewal_due", "P2"),        # 45 days
    (275, "renewal_due", "P3"),        # 90 days: last day in the window
    (274, "active_customer", "P4"),    # 91 days
    (366, "lapsed_customer", "P2"),    # ended yesterday
    (60, "onboarding", "P3"),
    (10, "onboarding", "P2"),
])
def test_customer_stages_and_boundaries(rules, ordered_days_ago, stage, priority):
    r = route(rules, orders=[order(ordered_days_ago)])
    assert (r.stage_key, r.priority) == (stage, priority)


def test_renewal_order_extends_the_contract(rules):
    first, renewal = order(400, oid="O1"), order(35, oid="O2")
    r = route(rules, orders=[first, renewal])
    assert r.stage_key == "active_customer"          # not lapsed, and not onboarding (first order 400 days ago)
    assert "$24,000" in r.reason                     # lifetime value counts both orders


def test_behaviour_beats_status(rules):
    r = route(rules, the_lead=lead(lead_status="New"), orders=[order(100)])
    assert r.stage_key == "active_customer"


def test_high_value_customer_gets_higher_priority(rules):
    assert route(rules, orders=[order(100, amount=120000)]).priority == "P3"
    assert route(rules, orders=[order(100, amount=5000)]).priority == "P4"


# ---------------------------------------------------------------- prospect stages

@pytest.mark.parametrize("stage, close_in, priority", [("Negotiation", 30, "P1"), ("Proposal", 30, "P2"),
                                                        ("Qualification", 30, "P3"), ("Qualification", 7, "P2"),
                                                        ("Qualification", -5, "P2")])
def test_open_opportunity_priority(rules, stage, close_in, priority):
    r = route(rules, opps=[opportunity(stage, close_in=close_in)])
    assert (r.stage_key, r.priority) == ("open_opportunity", priority)


def test_enterprise_by_size_or_by_deal_amount(rules):
    big_company = lead(company_size=1200)
    assert route(rules, the_lead=big_company, opps=[opportunity("Proposal")]).team == "Enterprise Sales"
    assert route(rules, opps=[opportunity("Proposal", amount=60000)]).team == "Enterprise Sales"
    assert route(rules, opps=[opportunity("Proposal", amount=8000)]).team == "Inside Sales"
    assert route(rules, the_lead=lead(company_size=None), opps=[opportunity("Proposal")]).team == "Inside Sales"


def test_open_deal_beats_a_disqualified_label(rules):
    r = route(rules, the_lead=lead(lead_status="Disqualified"), opps=[opportunity("Proposal")])
    assert r.stage_key == "open_opportunity"


def test_disqualified(rules):
    r = route(rules, the_lead=lead(lead_status="Disqualified"), activities=[activity("demo_request", 1)])
    assert (r.stage_key, r.team, r.priority) == ("disqualified", "Marketing Nurture", "P4")


def test_lost_cools_off_then_reactivates(rules):
    recent = route(rules, opps=[opportunity("Closed Lost", close_in=-20)])
    old = route(rules, opps=[opportunity("Closed Lost", close_in=-200)])
    assert (recent.stage_key, recent.team) == ("lost", "Marketing Nurture")
    assert (old.stage_key, old.team) == ("lost", "Reactivation")


def test_sql_by_score_with_recent_demo_is_p1(rules):
    acts = [activity("demo_request", 2), activity("meeting", 5), activity("form_submit", 8), activity("call", 9)]
    r = route(rules, activities=acts)
    assert (r.stage_key, r.team, r.priority) == ("sales_qualified", "Inside Sales", "P1")


def test_sql_by_status(rules):
    r = route(rules, the_lead=lead(lead_status="Qualified", company_size=800))
    assert (r.stage_key, r.team, r.priority) == ("sales_qualified", "Enterprise Sales", "P2")


def test_new_inbound(rules):
    r = route(rules, the_lead=lead(lead_status="New", created_date=TODAY))
    assert (r.stage_key, r.team, r.priority) == ("new_inbound", "Inside Sales", "P2")


def test_dormant(rules):
    r = route(rules, activities=[activity("web_visit", 150)])
    assert (r.stage_key, r.team) == ("dormant", "Reactivation")


def test_mql(rules):
    r = route(rules, activities=[activity("form_submit", 1), activity("call", 2), activity("web_visit", 3, n=2),
                                 activity("web_visit", 4, n=3)])
    assert r.stage_key == "marketing_qualified" and r.team == "Inside Sales"


def test_subscriber_is_the_catch_all(rules):
    r = route(rules, activities=[activity("email_open", 5)])
    assert (r.stage_key, r.team, r.priority) == ("subscriber", "Marketing Nurture", "P4")


def test_events_after_as_of_are_ignored(rules):
    """Replaying a past date must not see orders that had not happened yet."""
    from conftest import days_ago
    r = classify(facts(rules, orders=[order(10)], as_of=days_ago(30)), rules)
    assert r.stage_key != "onboarding"


def test_leads_created_after_as_of_do_not_exist_yet(rules):
    from conftest import days_ago
    from crm_etl.lifecycle import build_facts
    young = lead(created_date=days_ago(3))
    assert build_facts([young], [], [], [], [], days_ago(10), rules) == []


# ---------------------------------------------------------------- rule changes and config

def test_threshold_change_moves_leads_without_code_changes(rules):
    acts = [activity("meeting", 1), activity("meeting", 2, n=2), activity("form_submit", 3), activity("call", 3),
            activity("web_visit", 1)]
    f = facts(rules, activities=acts)
    assert 60 <= f.score < 70, f.score
    assert classify(f, rules).stage_key == "sales_qualified"
    stricter = replace(rules, t={**rules.t, "sql_score": 70}, version="v2")
    assert classify(f, stricter).stage_key == "marketing_qualified"


def test_bad_config_is_refused(tmp_path):
    text = (ROOT / "config" / "rules.toml").read_text(encoding="utf-8")
    for broken in (text.replace('team = "Service"', 'team = "Nobody"'),
                   text.replace('"subscriber",\n]', "]"),
                   text.replace("mql_score               = 25", "mql_score = 90")):
        (tmp_path / "r.toml").write_text(broken, encoding="utf-8")
        with pytest.raises(ConfigError):
            load_rules(tmp_path / "r.toml")
