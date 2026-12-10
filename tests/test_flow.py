"""The whole flow with a scripted model: decisions, human stops, and claims checked against the systems."""
from sqlalchemy import select

from app import orchestrator
from app.db import CalendarEvent, Claim, Lead, SessionLocal
from app.llm import FakeLLM

from .conftest import scripted

PRIYA = dict(name="Priya Raman", email="priya@harbourline.example", company="Harbourline Freight",
             title="Head of Operations", message="We re-key 400 customs documents a week. Want to automate intake.")


def make_lead(**kw):
    with SessionLocal() as s:
        lead = Lead(**{**PRIYA, **kw})
        s.add(lead)
        s.commit()
        return lead.id


def get(lead_id):
    with SessionLocal() as s:
        lead = s.get(Lead, lead_id)
        claims = s.scalars(select(Claim).where(Claim.lead_id == lead_id)).all()
        events = s.scalars(select(CalendarEvent).where(CalendarEvent.attendee_email == lead.email)).all()
        return lead, claims, events


def test_hot_lead_gets_times_then_books_with_every_claim_verified(mailbox):
    llm = FakeLLM(scripted())
    lid = make_lead()
    orchestrator.process_lead(lid, llm)
    lead, claims, _ = get(lid)
    assert lead.status == "awaiting_reply" and lead.fit_band == "hot"
    assert len(lead.memory["offered_slots"]) == 3
    body = mailbox.messages[-1].get_body(("plain",)).get_content()
    assert body.startswith("Hi Priya,") and lead.memory["offered_slots"][0]["label"] in body

    orchestrator.simulate_reply(lid, "Option 2 works.")
    orchestrator.process_reply(lid, llm)
    lead, claims, events = get(lid)
    assert lead.status == "booked"
    assert len(events) == 1 and events[0].start.isoformat()[:16] == lead.memory["offered_slots"][1]["start"][:16]
    assert claims and all(c.verified for c in claims)
    assert {c.kind for c in claims} == {"crm_updated", "email_sent", "meeting_booked"}
    assert mailbox.messages[-1].get_content_type() == "multipart/mixed"  # invite attached


def test_option_number_and_words_disagree_trusts_the_words(mailbox):
    # 'option 1' is Tuesday 10:00 but they wrote Friday afternoon: book Friday afternoon, not Tuesday.
    llm = FakeLLM(scripted(reply={"intent": "accept", "option": 1, "weekday": "friday", "part_of_day": "afternoon",
                                  "time": None}))
    lid = make_lead()
    orchestrator.process_lead(lid, llm)
    orchestrator.simulate_reply(lid, "Option 1, Friday afternoon")
    orchestrator.process_reply(lid, llm)
    _, _, events = get(lid)
    assert len(events) == 1 and events[0].start.weekday() == 4 and events[0].start.hour >= 12


def test_busy_time_is_not_double_booked_and_new_times_offered(mailbox):
    llm = FakeLLM(scripted(reply={"intent": "propose", "option": None, "weekday": "thursday", "part_of_day": None,
                                  "time": "14:00"}))
    lid = make_lead()
    orchestrator.process_lead(lid, llm)
    orchestrator.simulate_reply(lid, "Thursday at 2pm?")
    orchestrator.process_reply(lid, llm)
    lead, claims, events = get(lid)
    assert lead.status == "awaiting_reply" and not events
    assert "nearest times" in mailbox.messages[-1].get_body(("plain",)).get_content()


def test_auto_reply_goes_to_a_human(mailbox):
    llm = FakeLLM(scripted(reply={"intent": "unclear", "option": None, "weekday": None, "part_of_day": None,
                                  "time": None}))
    lid = make_lead()
    orchestrator.process_lead(lid, llm)
    orchestrator.simulate_reply(lid, "I am out of the office until 25 January.")
    orchestrator.process_reply(lid, llm)
    lead, _, events = get(lid)
    assert lead.status == "needs_human" and not events


def test_unknown_company_stops_before_anything_is_sent(mailbox):
    lid = make_lead(email="olivia@zephyr.example", company="Zephyr Analytics")
    orchestrator.process_lead(lid, FakeLLM(scripted()))
    lead, _, _ = get(lid)
    assert lead.status == "needs_human" and "not found" in lead.status_reason
    assert mailbox.messages == []


def test_free_email_claiming_a_known_company_stops(mailbox):
    lid = make_lead(email="daniel@mailbox.example")
    orchestrator.process_lead(lid, FakeLLM(scripted()))
    lead, _, _ = get(lid)
    assert lead.status == "needs_human" and "free email" in lead.status_reason


def test_job_seeker_gets_no_email(mailbox):
    llm = FakeLLM(scripted(classify={"category": "job_seeker", "need": "none", "need_summary": "",
                                     "timeline": "unknown", "evidence": "internship"}))
    lid = make_lead(email="alex@mailbox.example", company="", title="Graduate")
    orchestrator.process_lead(lid, llm)
    lead, _, _ = get(lid)
    assert lead.status == "disqualified" and mailbox.messages == []


def test_need_we_dont_serve_is_capped_cold_and_gets_no_times(mailbox):
    llm = FakeLLM(scripted(classify={"category": "buyer", "need": "none", "need_summary": "wants a website",
                                     "timeline": "now", "evidence": "website"},
                           paragraph="Thanks for asking. We focus on workflow automation, so we're not the right "
                                     "people for a website, but do get back in touch if that changes."))
    lid = make_lead()
    orchestrator.process_lead(lid, llm)
    lead, _, _ = get(lid)
    assert lead.status == "nurture" and lead.fit_band == "cold"
    assert "intro call" not in mailbox.messages[-1].get_body(("plain",)).get_content()


def test_invented_facts_are_redrafted_then_held_for_a_human(mailbox):
    llm = FakeLLM(scripted(paragraph="We helped Acme Corp save 40% last year."))
    lid = make_lead()
    orchestrator.process_lead(lid, llm)
    lead, _, _ = get(lid)
    assert lead.status == "needs_human" and "fact check" in lead.status_reason
    assert mailbox.messages == []  # nothing sent
    assert sum(1 for s, _ in llm.calls if "main paragraph" in s) == 2  # one redraft attempt


def test_email_that_never_sent_is_caught(mailbox):
    lid = make_lead()
    orchestrator.process_lead(lid, FakeLLM(scripted()), faults={"email_drop"})
    lead, claims, _ = get(lid)
    assert mailbox.messages == []
    assert lead.status == "needs_human" and lead.status_reason.startswith("Unverified")
    bad = [c for c in claims if c.verified is False]
    assert len(bad) == 1 and bad[0].kind == "email_sent"


def test_crm_write_that_never_happened_is_caught(mailbox):
    lid = make_lead()
    orchestrator.process_lead(lid, FakeLLM(scripted()), faults={"crm_drop"})
    lead, claims, _ = get(lid)
    assert lead.status == "needs_human"
    assert [c.kind for c in claims if c.verified is False] == ["crm_updated"]


def test_booking_that_never_reached_the_calendar_is_caught(mailbox):
    llm = FakeLLM(scripted())
    lid = make_lead()
    orchestrator.process_lead(lid, llm)
    orchestrator.simulate_reply(lid, "Option 2 works.")
    orchestrator.process_reply(lid, llm, faults={"calendar_drop"})
    lead, claims, events = get(lid)
    assert not events and lead.status == "needs_human"
    assert [c.kind for c in claims if c.verified is False] == ["meeting_booked"]


def test_human_decision_resumes_the_lead(mailbox):
    lid = make_lead(email="olivia@zephyr.example", company="Zephyr Analytics")
    llm = FakeLLM(scripted())
    orchestrator.process_lead(lid, llm)
    orchestrator.process_lead(lid, llm, override={"outcome": "scored", "band": "warm"})
    lead, claims, _ = get(lid)
    assert lead.status == "awaiting_reply" and lead.fit_band == "warm"
    assert all(c.verified for c in claims)


def test_trace_records_every_step(mailbox):
    from app.db import Step
    lid = make_lead()
    run_id = orchestrator.process_lead(lid, FakeLLM(scripted()))
    with SessionLocal() as s:
        steps = s.scalars(select(Step).where(Step.run_id == run_id).order_by(Step.seq)).all()
    kinds = {st.kind for st in steps}
    assert kinds == {"llm", "tool", "check", "decision"}
    assert [st.seq for st in steps] == list(range(1, len(steps) + 1))
    assert any(st.name == "classify_enquiry#1" and st.tokens_in for st in steps)


def test_proposing_another_time_skips_the_times_already_turned_down(mailbox):
    # Offered: Tue 10:00, Wed 14:00, Thu 10:00. 'None of those, Wednesday afternoon?' must not book Wed 14:00.
    llm = FakeLLM(scripted(reply={"intent": "propose", "option": None, "weekday": "wednesday",
                                  "part_of_day": "afternoon", "time": None}))
    lid = make_lead()
    orchestrator.process_lead(lid, llm)
    orchestrator.simulate_reply(lid, "None of those work. Could we do Wednesday afternoon?")
    orchestrator.process_reply(lid, llm)
    lead, _, events = get(lid)
    offered = {s["start"][:16] for s in lead.memory["offered_slots"]}
    assert len(events) == 1 and events[0].start.isoformat()[:16] not in offered
    assert events[0].start.weekday() == 2 and events[0].start.hour >= 12
