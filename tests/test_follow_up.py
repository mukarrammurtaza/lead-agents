"""Following up quiet leads: when it happens, what it sends, when it stops, and that every send is checked."""
from datetime import datetime

from sqlalchemy import select

from app import orchestrator
from app.agents.chaser import next_step, working_days_between
from app.db import Claim, Contact, Lead, SessionLocal
from app.llm import FakeLLM

from .conftest import scripted
from .test_flow import make_lead

MON, TUE, WED, THU = "2027-01-11T09:00:00+00:00", "2027-01-12T09:00:00+00:00", "2027-01-13T09:00:00+00:00", \
    "2027-01-14T09:00:00+00:00"
MON2, TUE2 = "2027-01-18T09:00:00+00:00", "2027-01-19T09:00:00+00:00"


def offered(llm=None):
    """A hot lead, offered a call on Monday 11 January, with no reply yet."""
    lid = make_lead()
    orchestrator.process_lead(lid, llm or FakeLLM(scripted()))
    return lid


def state(lid):
    with SessionLocal() as s:
        lead = s.get(Lead, lid)
        claims = s.scalars(select(Claim).where(Claim.lead_id == lid)).all()
        crm = s.scalar(select(Contact).where(Contact.email == lead.email))
        return lead, claims, crm


def text(msg):
    return msg.get_body(("plain",)).get_content()


def test_working_days_skip_the_weekend():
    fri = datetime.fromisoformat("2027-01-15T15:00:00+00:00")
    assert working_days_between(fri, datetime.fromisoformat("2027-01-18T09:00:00+00:00")) == 1  # Monday
    assert working_days_between(fri, datetime.fromisoformat("2027-01-19T09:00:00+00:00")) == 2  # Tuesday
    memory = {"last_contact_at": fri.isoformat(), "follow_ups": 0}
    assert next_step(memory, datetime.fromisoformat("2027-01-18T09:00:00+00:00")) is None
    assert next_step(memory, datetime.fromisoformat("2027-01-19T09:00:00+00:00")) == "follow_up"


def test_nothing_is_sent_before_it_is_due(mailbox, monkeypatch):
    lid = offered()
    monkeypatch.setenv("CLOCK_NOW", TUE)
    assert orchestrator.run_due_follow_ups() == []
    assert len(mailbox.messages) == 1 and state(lid)[0].status == "awaiting_reply"


def test_first_follow_up_after_two_working_days_with_fresh_times(mailbox, monkeypatch):
    lid = offered()
    first = mailbox.messages[0]
    monkeypatch.setenv("CLOCK_NOW", WED)
    assert orchestrator.run_due_follow_ups() == [lid]
    lead, claims, crm = state(lid)
    assert lead.status == "awaiting_reply" and lead.memory["follow_ups"] == 1
    msg = mailbox.messages[-1]
    assert len(mailbox.messages) == 2 and msg["In-Reply-To"] == first["Message-ID"]
    assert text(msg).startswith("Hi Priya,") and "top of your inbox" in text(msg)
    # new times, all after the follow-up goes out, and they are what a reply's "option 2" now means
    slots = lead.memory["offered_slots"]
    assert len(slots) == 3 and all(s["label"] in text(msg) for s in slots)
    assert all(datetime.fromisoformat(s["start"]) > datetime.fromisoformat(WED) for s in slots)
    chaser = [c for c in claims if c.agent == "chaser"]
    assert {c.kind for c in chaser} == {"email_sent", "crm_updated"} and all(c.verified for c in chaser)
    assert crm.stage == "follow_up_1"


def test_two_follow_ups_then_closed_as_no_response(mailbox, monkeypatch):
    lid = offered()
    for when in (WED, MON2):  # follow-up 1 on Wed 13; follow-up 2 three working days later, Mon 18
        monkeypatch.setenv("CLOCK_NOW", when)
        assert orchestrator.run_due_follow_ups() == [lid]
    assert "last note" in text(mailbox.messages[-1]) and state(lid)[0].memory["follow_ups"] == 2
    monkeypatch.setenv("CLOCK_NOW", "2027-01-20T09:00:00+00:00")  # Wed 20: only 2 working days, not due
    assert orchestrator.run_due_follow_ups() == []
    monkeypatch.setenv("CLOCK_NOW", "2027-01-21T09:00:00+00:00")  # Thu 21: closed, nothing more sent
    assert orchestrator.run_due_follow_ups() == [lid]
    lead, claims, crm = state(lid)
    assert lead.status == "no_response" and crm.stage == "no_response"
    assert len(mailbox.messages) == 3 and all(c.verified for c in claims)
    monkeypatch.setenv("CLOCK_NOW", "2027-02-01T09:00:00+00:00")
    assert orchestrator.run_due_follow_ups() == []  # a closed lead is never chased again


def test_a_reply_stops_the_follow_up_and_goes_to_booking(mailbox, monkeypatch):
    llm = FakeLLM(scripted())
    lid = offered(llm)
    monkeypatch.setenv("CLOCK_NOW", TUE)
    orchestrator.simulate_reply(lid, "Option 2 works.")  # they answer; nobody has run the booking agent yet
    monkeypatch.setenv("CLOCK_NOW", WED)
    assert orchestrator.run_due_follow_ups(llm) == [lid]
    lead, claims, _ = state(lid)
    assert lead.status == "booked" and not lead.memory.get("follow_ups")
    assert not any(c.agent == "chaser" for c in claims)
    assert "top of your inbox" not in "".join(text(m) for m in mailbox.messages)


def test_a_reply_to_the_follow_up_books_from_the_new_times(mailbox, monkeypatch):
    llm = FakeLLM(scripted())  # the reply picks option 2
    lid = offered(llm)
    monkeypatch.setenv("CLOCK_NOW", WED)
    orchestrator.run_due_follow_ups(llm)
    new_second = state(lid)[0].memory["offered_slots"][1]["start"]
    monkeypatch.setenv("CLOCK_NOW", THU)
    orchestrator.simulate_reply(lid, "Option 2 works.")
    orchestrator.process_reply(lid, llm)
    lead, _, _ = state(lid)
    assert lead.status == "booked" and lead.memory["booking"]["event"]["start"][:16] == new_second[:16]


def test_a_follow_up_that_never_sent_is_caught(mailbox, monkeypatch):
    lid = offered()
    monkeypatch.setenv("CLOCK_NOW", WED)
    orchestrator.process_follow_up(lid, faults={"email_drop"})
    lead, claims, _ = state(lid)
    assert len(mailbox.messages) == 1  # only the first email
    assert lead.status == "needs_human" and lead.status_reason.startswith("Caught: the chaser agent")
    assert [c.kind for c in claims if c.verified is False] == ["email_sent"]


def test_nurture_and_booked_leads_are_never_chased(mailbox, monkeypatch):
    llm = FakeLLM(scripted())
    booked = offered(llm)
    orchestrator.simulate_reply(booked, "Option 2 works.")
    orchestrator.process_reply(booked, llm)
    monkeypatch.setenv("CLOCK_NOW", "2027-02-01T09:00:00+00:00")
    assert orchestrator.run_due_follow_ups() == []


def test_speed_to_lead_comes_from_the_leads_own_timestamps(mailbox, monkeypatch):
    from app.main import speed_to_lead
    lid = offered()
    monkeypatch.setenv("CLOCK_NOW", WED)
    orchestrator.run_due_follow_ups()
    with SessionLocal() as s:
        out = speed_to_lead(s.scalars(select(Lead)).all())
    assert out["median_first_reply_s"] == 0.0  # the clock is pinned, so intake and reply share a timestamp
    assert out["replied_to"] == 1 and out["followed_up"] == 1 and out["follow_ups_sent"] == 1
    assert out["awaiting_reply"] == 1 and out["booked_after_follow_up"] == 0
    assert lid


def test_follow_up_now_skips_the_wait_but_still_checks_the_inbox(mailbox, monkeypatch):
    llm = FakeLLM(scripted())
    lid = offered(llm)
    orchestrator.process_follow_up(lid, now_anyway=True)  # Monday, same day: sent anyway
    assert state(lid)[0].memory["follow_ups"] == 1 and len(mailbox.messages) == 2
    orchestrator.simulate_reply(lid, "Option 2 works.")
    orchestrator.process_follow_up(lid, llm, now_anyway=True)  # they've replied: book, don't chase
    lead, _, _ = state(lid)
    assert lead.status == "booked" and lead.memory["follow_ups"] == 1


def test_next_follow_up_date_is_shown_for_waiting_leads(mailbox):
    from app.agents.chaser import next_due_on
    lid = offered()
    assert next_due_on(state(lid)[0].memory).isoformat() == "2027-01-13"  # Monday + 2 working days
