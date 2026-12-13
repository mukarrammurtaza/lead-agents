"""Chaser: polite follow-ups to leads who were offered a call and went quiet.

No model here. A follow-up is short and fixed, so there is nothing for a model to add and nothing it could
invent. Code decides when one is due, picks fresh free times, and writes the email.

    our email ─(2 working days, no reply)─► follow-up 1 ─(3 days)─► follow-up 2 ─(3 days)─► closed: no response

The inbox is checked before every follow-up: if the lead has replied, no follow-up goes out and the booking
agent takes the reply instead. Each follow-up is a claim like any other (email in the mailbox, CRM stage),
so a follow-up that "went out" but never did is caught.
"""
from datetime import datetime, timedelta

from .. import config
from ..tools import Tools
from .followup import signature, subject_line, times_block

AGENT = "chaser"
MAX_FOLLOW_UPS = 2
# Working days to wait after our last email before: follow-up 1, follow-up 2, closing as no response.
WAIT_DAYS = [2, 3, 3]


def working_days_between(start: datetime, end: datetime) -> int:
    """Weekdays after `start`'s date up to and including `end`'s date (UK calendar)."""
    a = start.astimezone(config.CALENDAR_TZ).date()
    b = end.astimezone(config.CALENDAR_TZ).date()
    n, d = 0, a
    while d < b:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def next_step(memory: dict, now: datetime) -> str | None:
    """'follow_up', 'close' or None (nothing due yet). Pure: decides from memory and the clock only."""
    last = memory.get("last_contact_at")
    if not last:
        return None
    sent = memory.get("follow_ups", 0)
    if working_days_between(datetime.fromisoformat(last), now) < WAIT_DAYS[min(sent, MAX_FOLLOW_UPS)]:
        return None
    return "close" if sent >= MAX_FOLLOW_UPS else "follow_up"


def next_due_on(memory: dict):
    """The date the next follow-up (or closing) is due, for the dashboard. None if there's no clock running."""
    last = memory.get("last_contact_at")
    if not last:
        return None
    d = datetime.fromisoformat(last).astimezone(config.CALENDAR_TZ).date()
    left = WAIT_DAYS[min(memory.get("follow_ups", 0), MAX_FOLLOW_UPS)]
    while left:
        d += timedelta(days=1)
        if d.weekday() < 5:
            left -= 1
    return d


FOLLOW_UP_1 = ("Just bringing this back to the top of your inbox in case it got buried. If a short call still makes "
               "sense, these times are free:\n\n{times}\n\nReply with the one that suits you, or suggest another time.")
FOLLOW_UP_2 = ("I don't want to crowd your inbox, so this is my last note for now. If you'd still like to talk, "
               "these times are free:\n\n{times}\n\nAnd if the timing isn't right, no problem: just reply whenever "
               "it is.")


def body_for(lead: dict, n: int, slots: list[dict]) -> str:
    text = (FOLLOW_UP_1 if n == 1 else FOLLOW_UP_2).format(times=times_block(slots))
    return f"Hi {lead['name'].split()[0]},\n\n{text}{signature()}"


def run(lead: dict, memory: dict, tools: Tools, now_anyway: bool = False) -> dict:
    """Returns {outcome: 'replied'|'not_due'|'followed_up'|'closed'|'needs_human', ...} and the claims to verify."""
    reply = tools.email_latest_from(lead["email"])
    if reply and reply["message_id"] not in memory.get("handled_replies", []):
        return {"outcome": "replied", "reply_id": reply["message_id"], "claims": []}

    step = next_step(memory, config.now())
    if now_anyway and step is None:  # a person pressed "follow up now"
        step = "close" if memory.get("follow_ups", 0) >= MAX_FOLLOW_UPS else "follow_up"
    tools.tracer.record(AGENT, "decision", "is_follow_up_due",
                        {"last_contact_at": memory.get("last_contact_at"), "follow_ups": memory.get("follow_ups", 0)},
                        {"next": step or "not due"})
    if step is None:
        return {"outcome": "not_due", "claims": []}

    if step == "close":
        tools.crm_update(lead["email"], "no_response", note=f"No reply after {MAX_FOLLOW_UPS} follow-ups; closed for now.")
        return {"outcome": "closed", "claims": [
            {"agent": AGENT, "kind": "crm_updated", "detail": {"email": lead["email"], "stage": "no_response"}}]}

    n = memory.get("follow_ups", 0) + 1
    slots = tools.calendar_free_slots(3)
    if not slots:
        return {"outcome": "needs_human", "reason": "Follow-up due, but no free calendar slots in the next two weeks.",
                "claims": []}
    body = body_for(lead, n, slots)
    sent = tools.email_send(lead["email"], subject_line(), body,
                            in_reply_to=(memory.get("followup") or {}).get("message_id"))
    stage = f"follow_up_{n}"
    tools.crm_update(lead["email"], stage, note=f"Follow-up {n} of {MAX_FOLLOW_UPS} sent (no reply yet).")
    return {"outcome": "followed_up", "n": n, "slots": slots, "message_id": sent["message_id"], "body": body,
            "claims": [{"agent": AGENT, "kind": "email_sent",
                        "detail": {"message_id": sent["message_id"], "to": lead["email"], "subject": f"follow-up {n}"}},
                       {"agent": AGENT, "kind": "crm_updated", "detail": {"email": lead["email"], "stage": stage}}]}
