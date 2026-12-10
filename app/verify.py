"""Checked results: every claim an agent makes is checked against the real system.

- email_sent     -> the message is in Mailpit, addressed to the right person
- meeting_booked -> the event is in the calendar at the claimed time, with the lead as attendee,
                    and it overlaps nothing else
- crm_updated    -> the CRM contact really has the claimed stage (and fit score)

A claim the system does not confirm is stored as unverified and the lead goes to a human.
"""
import time

from sqlalchemy import select

from .config import as_utc
from .db import CalendarEvent, Claim, Contact, SessionLocal
from .tools import Tools, overlaps
from datetime import datetime


def check(kind: str, detail: dict, tools: Tools) -> tuple[bool, str]:
    if kind == "email_sent":
        found = tools.email_find(detail["message_id"])
        if not found:
            return False, f"No message with Message-ID {detail['message_id']} in Mailpit."
        if detail["to"].lower() not in [t.lower() for t in found["to"]]:
            return False, f"Message found but addressed to {found['to']}, not {detail['to']}."
        if detail.get("expects_invite") and not found.get("attachments"):
            return False, "Message found but the calendar invite is missing."
        return True, f"Found in Mailpit (id {found['id']}), to {', '.join(found['to'])}."

    if kind == "meeting_booked":
        with SessionLocal() as s:
            ev = s.get(CalendarEvent, detail["event_id"])
            if not ev:
                return False, f"No calendar event {detail['event_id']}."
            want = as_utc(datetime.fromisoformat(detail["start"]))
            if as_utc(ev.start) != want:
                return False, f"Event exists but starts {as_utc(ev.start).isoformat()}, not {want.isoformat()}."
            if (ev.attendee_email or "").lower() != detail["attendee"].lower():
                return False, f"Event exists but the attendee is {ev.attendee_email}."
            others = [e for e in s.scalars(select(CalendarEvent).where(CalendarEvent.id != ev.id)).all()
                      if overlaps(e.start, e.end, ev.start, ev.end)]
            if others:
                return False, f"Event overlaps event {others[0].id} ({others[0].title})."
            return True, f"Event {ev.id} in calendar at {as_utc(ev.start).isoformat()}, attendee {ev.attendee_email}."

    if kind == "crm_updated":
        with SessionLocal() as s:
            c = s.scalar(select(Contact).where(Contact.email == detail["email"].lower()))
            if not c:
                return False, f"No CRM contact {detail['email']}."
            if c.stage != detail["stage"]:
                return False, f"CRM stage is '{c.stage}', not '{detail['stage']}'."
            if detail.get("fit_score") is not None and c.fit_score != detail["fit_score"]:
                return False, f"CRM fit score is {c.fit_score}, not {detail['fit_score']}."
            return True, f"CRM contact {c.id} is at stage '{c.stage}'."

    return False, f"Unknown claim kind {kind!r}; nothing to check it against."


def verify_claims(run_id: int, lead_id: int, claims: list[dict], tools: Tools) -> list[dict]:
    """Check each claim, store the result, and trace it. Returns the stored results."""
    out = []
    for c in claims:
        t = time.perf_counter()
        with tools.tracer.step("verifier", "check", c["kind"], {"agent": c["agent"], **c["detail"]}) as h:
            try:
                ok, evidence = check(c["kind"], c["detail"], tools)
            except Exception as e:  # the checker itself failing is not a pass
                ok, evidence = False, f"Could not check: {type(e).__name__}: {e}"
            h.output = {"verified": ok, "evidence": evidence}
            h.ok = ok
        ms = (time.perf_counter() - t) * 1000
        with SessionLocal() as s:
            s.add(Claim(run_id=run_id, lead_id=lead_id, agent=c["agent"], kind=c["kind"], detail=c["detail"],
                        verified=ok, evidence=evidence, check_ms=ms))
            s.commit()
        out.append({**c, "verified": ok, "evidence": evidence})
    return out
