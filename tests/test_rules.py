"""Rules that code owns: scoring, the fact check, the calendar, parsing model output."""
import pytest

from app.agents import booking, research
from app.agents.followup import unsupported
from app.llm import LLMError, _parse_json
from app.tools import Tools

COMPANY = {"name": "Harbourline Freight", "industry": "logistics", "employees": 320, "region": "UK"}
STRONG = {"category": "buyer", "need": "strong", "need_summary": "x", "timeline": "unknown"}


def test_score_ideal_customer_is_hot():
    pts, parts = research.score(COMPANY, "Head of Operations", STRONG)
    assert pts == 100 and research.band(pts) == "hot"
    assert {p["criterion"] for p in parts} == {"industry", "size", "region", "role", "need", "timeline"}


@pytest.mark.parametrize("company,title,need,band", [
    ({"industry": "real_estate", "employees": 95, "region": "North America"}, "Office Manager", "some", "warm"),
    ({"industry": "hospitality", "employees": 400, "region": "EU"}, "Guest Relations Assistant", "some", "cold"),
    ({"industry": "ecommerce", "employees": 150, "region": "APAC"}, "Operations Executive", "some", "warm"),
    ({"industry": "manufacturing", "employees": 35, "region": "UK"}, "Owner", "strong", "warm"),
])
def test_bands(company, title, need, band):
    pts, _ = research.score(company, title, {**STRONG, "need": need})
    assert research.band(pts) == band


def test_seniority_matches_whole_words():
    assert research.seniority("Logistics Coordinator")[0] == 8  # not 'coo'
    assert research.seniority("COO")[0] == 15
    assert research.seniority("Partnerships Executive")[0] == 0  # not 'partner'
    assert research.seniority("Managing Director")[0] == 15


def test_fact_check_flags_invented_facts():
    facts = '{"lead_first_name": "Priya", "their_message": "400 documents a week into our TMS"}'
    assert unsupported("We can automate the 400 documents going into your TMS.", facts) == []
    probs = unsupported("We helped Acme cut costs by 40% for $2,000.", facts)
    assert any("40" in p for p in probs)
    assert any("Acme" in p for p in probs)
    assert any("$" in p or "%" in p for p in probs)


def test_fact_check_ignores_sentence_starts():
    assert unsupported("Thanks for reaching out. Happy to help. Looking forward to it!", "{}") == []


def test_parse_json_tolerates_fences_but_not_garbage():
    assert _parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    with pytest.raises(LLMError):
        _parse_json("no json here")
    with pytest.raises(LLMError):
        _parse_json("[1, 2]")


def test_strip_quoted_reply():
    text = "Option 2 please.\n\nOn Mon 11 Jan, Sam wrote:\n> Option 1 ..."
    assert booking._strip_quoted(text) == "Option 2 please."


def test_reply_validation_rejects_out_of_range_option():
    assert booking._validate({"intent": "accept", "option": 4}, 3)
    assert booking._validate({"intent": "maybe"}, 3)
    assert booking._validate({"intent": "accept", "option": 2}, 3) is None


def test_free_slots_skip_busy_blocks(mailbox):
    slots = Tools().calendar_free_slots(3)
    assert len(slots) == 3
    # Seeded: Tuesday 14:00-15:30 busy, Wednesday 10:00-11:00 busy. Preferred order is 10:00, 14:00, 11:00...
    assert slots[0]["label"].startswith("Tuesday 12 January, 10:00")
    assert slots[1]["label"].startswith("Wednesday 13 January, 14:00")


def test_find_slot_respects_busy_and_named_day(mailbox):
    t = Tools()
    assert t.calendar_find_slot("thursday", None, "14:00") is None  # Thursday workshop 13:00-17:00
    fri = t.calendar_find_slot("friday", "afternoon", None)
    assert fri["label"].startswith("Friday 15 January")


def test_booking_refuses_double_booking(mailbox):
    t = Tools()
    slot = t.calendar_free_slots(1)[0]
    t.calendar_book(slot["start"], "a@x.example", "first")
    with pytest.raises(ValueError):
        t.calendar_book(slot["start"], "b@x.example", "second")


R = {"intent": "accept", "option": 2, "weekday": "wednesday", "part_of_day": "afternoon", "time": "13:30"}


def test_ground_drops_details_the_reply_never_said():
    g = booking.ground(R, "2 please")
    assert (g["option"], g["weekday"], g["part_of_day"], g["time"]) == (2, None, None, None)


def test_ground_keeps_and_fills_details_the_reply_did_say():
    g = booking.ground({**R, "intent": "propose", "option": None, "weekday": None, "time": None},
                       "Could we move it to Wednesday afternoon?")
    assert (g["weekday"], g["part_of_day"]) == ("wednesday", "afternoon")
    assert booking.ground({**R, "time": "14:00"}, "Thursday at 2pm?")["time"] == "14:00"


def test_ground_treats_auto_replies_as_unclear():
    g = booking.ground({**R, "intent": "decline"}, "I am out of the office until 25 January.")
    assert g["intent"] == "unclear" and g["option"] is None


def test_tidy_removes_model_greeting_and_sign_off():
    from app.agents.followup import tidy
    assert tidy("Hi Fiona, thank you for reaching out. Talk soon. Best regards.") == "Thank you for reaching out. Talk soon."
