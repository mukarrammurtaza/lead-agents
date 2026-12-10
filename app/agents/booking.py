"""Booking agent: read the lead's reply, book the meeting, send the invite.

The model only interprets the reply ("the second one", "Friday afternoon is better", "we've gone another
way"). Code picks the concrete slot, checks it is free, books it and writes the confirmation, so a
misread can't produce a double booking or a time nobody offered.
"""
import re
from datetime import datetime

from .. import config
from ..llm import LLM, LLMError
from ..tools import WEEKDAYS, Tools, make_ics, slot_label
from .followup import signature, times_block

AGENT = "booking"
INTENTS = {"accept", "propose", "decline", "unclear"}

SYSTEM = """You read a reply to an email that offered meeting times. Return ONLY a JSON object:
{
 "intent": "accept" | "propose" | "decline" | "unclear",
 "option": <number of the offered option they accepted, or null>,
 "weekday": "<monday..friday if they name or imply a day, else null>",
 "part_of_day": "morning" | "afternoon" | null,
 "time": "<HH:MM in 24-hour time if they name a time, else null>"
}
accept = they pick one of the offered options. propose = they suggest a different day or time.
decline = the person says they are not interested or no longer need a call.
unclear = anything else: questions, and automatic replies (out of office, on leave, away until a date) are
always unclear, never decline. Use only what the reply says."""


def interpret(llm: LLM, tools: Tools, reply_text: str, offered: list[dict]) -> dict:
    options = "\n".join(f"{i}. {s['label']}" for i, s in enumerate(offered, 1))
    user = f"Offered options:\n{options}\n\nTheir reply:\n{_strip_quoted(reply_text)}"
    problem = None
    for attempt in (1, 2):
        prompt = user if not problem else f"{user}\n\nYour previous answer was invalid: {problem}."
        try:
            out = tools.tracer.llm(AGENT, llm, f"interpret_reply#{attempt}", SYSTEM, prompt).data
        except LLMError as e:
            problem = str(e)
            continue
        problem = _validate(out, len(offered))
        if not problem:
            reading = ground(_normalise(out), _strip_quoted(reply_text))
            tools.tracer.record(AGENT, "check", "ground_reading", {"model": _normalise(out)}, reading)
            return reading
    raise LLMError(f"could not interpret the reply: {problem}")


AUTO_REPLY = re.compile(r"out of (the )?office|on (annual )?leave|automatic reply|auto-?reply|away until|"
                        r"limited access to (my )?email", re.I)
DAY_WORDS = {d: re.compile(rf"\b{d[:3]}(?:{d[3:]})?\b", re.I) for d in WEEKDAYS[:5]}


def ground(reading: dict, text: str) -> dict:
    """Keep only what the reply actually says. The model fills in days and times nobody wrote
    ('2 please' -> 'wednesday 13:30'), so each detail must be backed by the words of the reply."""
    out = dict(reading)
    if AUTO_REPLY.search(text):
        return {**out, "intent": "unclear", "option": None, "grounding": "auto-reply"}
    days = [d for d, rx in DAY_WORDS.items() if rx.search(text)]
    out["weekday"] = days[0] if len(days) == 1 else None
    low = text.lower()
    parts = [p for p in ("morning", "afternoon") if p in low]
    out["part_of_day"] = parts[0] if len(parts) == 1 else None
    if out["time"]:
        h = int(out["time"][:2])
        h12 = h - 12 if h > 12 else h
        said = re.search(rf"\b({h}|{h:02d}|{h12})(?::\d\d|\s?[ap]\.?m\b|\s?o'?clock\b|\.\d\d)", low)
        if not said:
            out["time"] = None
    return out


def _strip_quoted(text: str) -> str:
    """Drop the quoted original ('> ...' lines and 'On ... wrote:') so the model reads only the new words."""
    lines = []
    for line in text.splitlines():
        if line.startswith(">") or re.match(r"^On .+wrote:$", line.strip()):
            break
        lines.append(line)
    return "\n".join(lines).strip()


def _validate(out: dict, n_offered: int) -> str | None:
    if out.get("intent") not in INTENTS:
        return f"intent must be one of {sorted(INTENTS)}"
    opt = out.get("option")
    if opt is not None and (not isinstance(opt, int) or isinstance(opt, bool) or not 1 <= opt <= n_offered):
        return f"option must be null or a number from 1 to {n_offered}"
    return None


def _normalise(out: dict) -> dict:
    wd = (out.get("weekday") or "").strip().lower() or None
    part = out.get("part_of_day") if out.get("part_of_day") in ("morning", "afternoon") else None
    t = (out.get("time") or "").strip() or None
    if t and re.fullmatch(r"\d{1,2}:\d{2}", t):
        h, m = t.split(":")
        t = f"{int(h):02d}:{m}"
    else:
        t = None
    return {"intent": out["intent"], "option": out.get("option"), "weekday": wd if wd in WEEKDAYS else None,
            "part_of_day": part, "time": t}


def choose_slot(reading: dict, offered: list[dict], tools: Tools) -> tuple[dict | None, str]:
    """Turn a reading into a concrete slot, or None. Returns (slot, how it was chosen)."""
    opt = reading["option"]
    if reading["intent"] == "accept" and opt:
        slot = offered[opt - 1]
        loc = datetime.fromisoformat(slot["start"]).astimezone(config.CALENDAR_TZ)
        day_ok = not reading["weekday"] or reading["weekday"] == WEEKDAYS[loc.weekday()]
        time_ok = not reading["time"] or reading["time"] == loc.strftime("%H:%M")
        if day_ok and time_ok:
            return slot, f"accepted option {opt}"
        # The option number and the words disagree; trust the words, and only book if they name a free slot.
    if reading["weekday"] or reading["time"] or reading["part_of_day"]:
        # Proposing another time means the offered ones don't suit, unless they name one exactly.
        skip = [] if reading["time"] or reading["intent"] != "propose" else [s["start"] for s in offered]
        found = tools.calendar_find_slot(reading["weekday"], reading["part_of_day"], reading["time"], skip)
        return found, "matched their suggestion" if found else "their suggestion is not free"
    return None, "no time named"


def run(lead: dict, memory: dict, llm: LLM, tools: Tools) -> dict:
    offered = memory.get("offered_slots", [])
    if not offered:
        return {"outcome": "needs_human", "reason": "Got a reply, but no meeting times were offered to this lead.",
                "claims": []}
    reply = tools.email_latest_from(lead["email"])
    if not reply:
        return {"outcome": "no_reply", "claims": []}
    if reply["message_id"] in memory.get("handled_replies", []):
        return {"outcome": "no_reply", "reason": "latest reply already handled", "claims": []}
    try:
        reading = interpret(llm, tools, reply["text"], offered)
    except LLMError as e:
        return {"outcome": "needs_human", "reason": str(e), "reply_id": reply["message_id"], "claims": []}

    base = {"reply_id": reply["message_id"], "reading": reading}
    if reading["intent"] == "unclear":
        return {**base, "outcome": "needs_human", "reason": "Reply doesn't accept, propose or decline.", "claims": []}

    if reading["intent"] == "decline":
        body = (f"Hi {lead['name'].split()[0]},\n\nThanks for letting me know. If anything changes, just reply to "
                f"this email." + signature())
        sent = tools.email_send(lead["email"], f"Re: your enquiry to {config.COMPANY_NAME}", body,
                                in_reply_to=reply["message_id"])
        tools.crm_update(lead["email"], "closed_lost", note="Lead declined a call.")
        return {**base, "outcome": "declined", "claims": [
            {"agent": AGENT, "kind": "email_sent", "detail": {"message_id": sent["message_id"], "to": lead["email"],
                                                              "subject": "decline acknowledged"}},
            {"agent": AGENT, "kind": "crm_updated", "detail": {"email": lead["email"], "stage": "closed_lost"}}]}

    slot, how = choose_slot(reading, offered, tools)
    tools.tracer.record(AGENT, "decision", "choose_slot", {"reading": reading}, {"slot": slot, "how": how})
    event = None
    if slot:
        try:
            event = tools.calendar_book(slot["start"], lead["email"], f"Intro call: {lead['name']} ({lead['company']})")
        except ValueError:
            event = None  # taken since we offered it; offer new times instead

    if not event:
        new = tools.calendar_free_slots(3)
        asked = slot_label(datetime.fromisoformat(slot["start"])) if slot else "that time"
        body = (f"Hi {lead['name'].split()[0]},\n\nSorry, I can't do {asked if slot else 'that time'}. "
                f"These are the nearest times I have free:\n\n{times_block(new)}\n\n"
                f"Just reply with the one that suits you." + signature())
        sent = tools.email_send(lead["email"], f"Re: your enquiry to {config.COMPANY_NAME}", body,
                                in_reply_to=reply["message_id"])
        return {**base, "outcome": "reoffered", "slots": new, "claims": [
            {"agent": AGENT, "kind": "email_sent", "detail": {"message_id": sent["message_id"], "to": lead["email"],
                                                              "subject": "new times offered"}}]}

    when = slot_label(datetime.fromisoformat(event["start"]))
    body = (f"Hi {lead['name'].split()[0]},\n\nYou're booked in for {when}, 30 minutes. "
            f"The calendar invite is attached.\n\nTalk then." + signature())
    sent = tools.email_send(lead["email"], f"Booked: intro call, {when}", body, in_reply_to=reply["message_id"],
                            ics=make_ics(event, lead["email"]))
    tools.crm_update(lead["email"], "meeting_booked", note=f"Intro call booked for {when}.")
    return {**base, "outcome": "booked", "event": event, "how": how, "claims": [
        {"agent": AGENT, "kind": "meeting_booked",
         "detail": {"event_id": event["id"], "start": event["start"], "attendee": lead["email"]}},
        {"agent": AGENT, "kind": "email_sent", "detail": {"message_id": sent["message_id"], "to": lead["email"],
                                                          "subject": "booking confirmation", "expects_invite": True}},
        {"agent": AGENT, "kind": "crm_updated", "detail": {"email": lead["email"], "stage": "meeting_booked"}}]}
