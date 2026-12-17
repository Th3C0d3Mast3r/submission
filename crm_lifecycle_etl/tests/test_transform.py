"""Record-level cleaning, quarantine and de-duplication."""
from datetime import date

from crm_etl.extract import RawRow
from crm_etl.transform import (BAD_CONTRACT, CONFLICTING_DUPLICATE_ID, DUPLICATE_ROW, FUTURE_DATE, NO_CONTACT, ORPHAN,
                               PARENT_REJECTED, transform)

EXTRACT = date(2026, 11, 16)
LEAD_COLS = ("lead_id", "first_name", "last_name", "email", "phone", "company", "company_size", "industry", "country",
             "source", "lead_status", "created_date", "owner")


def lead_row(line, **kw):
    v = dict(lead_id="L1", first_name="ada", last_name="LOVELACE", email="ada@example.com", phone="", company="X",
             company_size="50", industry="Software", country="UK", source="Website", lead_status="new",
             created_date="2026-01-01", owner="")
    v.update(kw)
    return RawRow(line, {c: v[c] for c in LEAD_COLS})


def raw(leads=(), activities=(), opps=(), orders=(), tickets=()):
    return {"leads.csv": list(leads), "activities.csv": list(activities), "opportunities.csv": list(opps),
            "orders.csv": list(orders), "tickets.csv": list(tickets)}


def act(line, aid, lead_id, kind="web_visit", when="2026-11-01"):
    return RawRow(line, {"activity_id": aid, "lead_id": lead_id, "activity_type": kind, "activity_date": when})


def reasons(data):
    return {(r.record_id, r.reason_code) for r in data.rejects}


def test_lead_is_cleaned():
    data = transform(raw([lead_row(2, email="  ADA@Example.COM ", phone="(885) 555-6147")]), EXTRACT)
    (l,) = data.leads
    assert (l.first_name, l.last_name, l.email, l.phone, l.country, l.lead_status) == \
           ("Ada", "Lovelace", "ada@example.com", "+18855556147", "GB", "New")


def test_lead_without_any_contact_is_quarantined():
    data = transform(raw([lead_row(2, email="", phone="")]), EXTRACT)
    assert data.leads == [] and reasons(data) == {("L1", NO_CONTACT)}


def test_invalid_email_but_valid_phone_is_kept_with_a_flag():
    data = transform(raw([lead_row(2, email="a@b", phone="+91 9876543210")]), EXTRACT)
    (l,) = data.leads
    assert l.email is None and l.phone == "+919876543210"
    assert any(f.startswith("email:invalid") for f in l.dq_flags)


def test_minor_problems_are_flags_not_rejects():
    data = transform(raw([lead_row(2, country="Atlantis", company_size="", lead_status="Maybe")]), EXTRACT)
    (l,) = data.leads
    assert l.country is None and l.company_size is None and l.lead_status is None
    assert {f.split(":")[0] for f in l.dq_flags} == {"country", "company_size", "lead_status"}


def test_future_created_date_is_rejected():
    data = transform(raw([lead_row(2, created_date="2026-12-01")]), EXTRACT)
    assert reasons(data) == {("L1", FUTURE_DATE)}


def test_exact_duplicate_rows_keep_one_and_log_the_rest():
    a = act(2, "A1", "L1")
    data = transform(raw([lead_row(2)], [a, RawRow(9, dict(a.values))]), EXTRACT)
    assert len(data.activities) == 1
    assert reasons(data) == {("A1", DUPLICATE_ROW)}


def test_conflicting_duplicate_ids_reject_every_copy():
    data = transform(raw([lead_row(2)], [act(2, "A1", "L1", "call"), act(3, "A1", "L1", "meeting")]), EXTRACT)
    assert data.activities == []
    assert [r.reason_code for r in data.rejects] == [CONFLICTING_DUPLICATE_ID] * 2


def test_orphans_and_children_of_rejected_leads():
    leads = [lead_row(2), lead_row(3, lead_id="L_BAD", email="", phone="")]
    data = transform(raw(leads, [act(2, "A1", "L_NOPE"), act(3, "A2", "L_BAD")]), EXTRACT)
    assert reasons(data) == {("L_BAD", NO_CONTACT), ("A1", ORPHAN), ("A2", PARENT_REJECTED)}


def test_future_activity_is_rejected():
    data = transform(raw([lead_row(2)], [act(2, "A1", "L1", when="2026-12-23")]), EXTRACT)
    assert reasons(data) == {("A1", FUTURE_DATE)}


def test_duplicate_people_are_merged_and_children_follow():
    original = lead_row(2, lead_id="L0027", email="lucas@x.com", phone="(679) 555-2233", created_date="01/09/2026")
    copy = lead_row(3, lead_id="L9004", email=" LUCAS@X.COM", phone="", owner="m.chen", created_date="2026-11-12")
    data = transform(raw([original, copy], [act(2, "A1", "L9004")]), EXTRACT)
    (l,) = data.leads
    assert l.lead_id == "L0027" and l.merged_from == ("L9004",)
    assert l.phone == "+16795552233" and l.owner == "m.chen"          # blank owner filled from the copy
    assert data.activities[0].lead_id == "L0027" and data.activities[0].source_lead_id == "L9004"
    assert data.id_map == {"L0027": "L0027", "L9004": "L0027"}
    assert data.merges[0].merged_lead_id == "L9004"


def test_conflicting_status_between_duplicates_is_flagged():
    a = lead_row(2, lead_id="A", email="p@x.com", lead_status="New", created_date="2026-01-01")
    b = lead_row(3, lead_id="B", email="p@x.com", lead_status="Converted", created_date="2026-02-01")
    (l,) = transform(raw([a, b]), EXTRACT).leads
    assert l.lead_status == "New" and any("conflict" in f for f in l.dq_flags)


def test_contract_must_end_after_the_order():
    o = RawRow(2, {"order_id": "O1", "lead_id": "L1", "order_date": "2026-05-01", "amount": "100",
                   "contract_end_date": "2026-04-01"})
    data = transform(raw([lead_row(2)], orders=[o]), EXTRACT)
    assert reasons(data) == {("O1", BAD_CONTRACT)}


def test_closed_deal_cannot_close_in_the_future_but_open_deal_can():
    won = RawRow(2, {"opp_id": "P1", "lead_id": "L1", "stage": "Closed Won", "amount": "$5,000", "close_date": "2027-01-01"})
    live = RawRow(3, {"opp_id": "P2", "lead_id": "L1", "stage": "proposal", "amount": "5000", "close_date": "2027-01-01"})
    data = transform(raw([lead_row(2)], opps=[won, live]), EXTRACT)
    assert reasons(data) == {("P1", FUTURE_DATE)}
    assert data.opportunities[0].stage == "Proposal"


def test_reject_detail_lists_every_problem():
    t = RawRow(2, {"ticket_id": "T1", "lead_id": "L1", "opened_date": "soon", "status": "Done", "severity": "Huge"})
    (r,) = transform(raw([lead_row(2)], tickets=[t]), EXTRACT).rejects
    assert "opened_date" in r.detail and "status" in r.detail and "severity" in r.detail
