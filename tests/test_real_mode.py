"""Real mode (Gmail + Google Calendar) end to end, with fakes only at the network edge.

What's real here: the orchestrator, agents, verifier, the recipient allowlist, and the Gmail SMTP code path
(starttls, login, send). Faked: Google's servers (SMTP socket, IMAP search, Calendar REST).
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import config, orchestrator, real_backends
from app.db import CalendarEvent, Claim, Lead, SessionLocal
from app import db
from app.llm import FakeLLM
from app.seed import seed

from .conftest import scripted

ME = "me@gmail.example"
LEAD = dict(name="Test Lead", email="my-other-address@harbourline.example", company="Harbourline Freight",
            title="Head of Operations", message="We re-key 400 customs documents a week. Want to automate intake.")


class FakeGoogle:
    """Gmail Sent Mail + Inbox and one Google calendar, in memory."""

    def __init__(self):
        self.sent, self.inbox, self.events = [], [], {}
        self.logins = 0
        # A real meeting of yours on Wednesday 13:00-14:00 UK: the agents must never offer it.
        wed = datetime(2027, 1, 13, 13, 0, tzinfo=timezone.utc)
        self.busy = [(wed, wed + timedelta(hours=1))]

    def smtp(self, host, port, timeout=None):
        g = self

        class _SMTP:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def starttls(self):
                pass

            def login(self, user, password):
                g.logins += 1

            def send_message(self, msg):
                g.sent.append(msg)
        assert host == "smtp.gmail.com"
        return _SMTP()

    def find(self, mid):
        for m in self.sent:
            if m["Message-ID"].strip() == mid.strip():
                return {"id": "1", "message_id": m["Message-ID"], "subject": m["Subject"], "to": [m["To"].lower()],
                        "from": ME, "attachments": sum(1 for _ in m.iter_attachments()), "text": "", "date": None}
        return None

    def insert(self, start, minutes, title, attendee):
        eid = f"ev{len(self.events) + 1}"
        self.events[eid] = {"id": eid, "title": title, "start": start.astimezone(timezone.utc).isoformat(),
                            "end": (start + timedelta(minutes=minutes)).astimezone(timezone.utc).isoformat(),
                            "attendee_email": attendee.lower(), "link": None}
        return self.events[eid]

    def listed(self, start, end):
        return [e for e in self.events.values()
                if datetime.fromisoformat(e["start"]) < end and datetime.fromisoformat(e["end"]) > start]

    def all_busy(self, start, end):
        return self.busy + [(datetime.fromisoformat(e["start"]), datetime.fromisoformat(e["end"]))
                            for e in self.events.values()]


@pytest.fixture()
def google(monkeypatch, tmp_path):
    db.configure(f"sqlite:///{tmp_path}/test.db")
    seed(reset=True)
    g = FakeGoogle()
    monkeypatch.setattr(config, "EMAIL_BACKEND", "gmail")
    monkeypatch.setattr(config, "CALENDAR_BACKEND", "google")
    monkeypatch.setattr(config, "SALES_EMAIL", ME)
    monkeypatch.setattr(real_backends, "GMAIL_USER", ME)
    monkeypatch.setattr(real_backends, "ALLOWED", {ME, LEAD["email"]})
    monkeypatch.setattr(real_backends.smtplib, "SMTP", g.smtp)
    monkeypatch.setattr(real_backends, "gmail_find", g.find)
    monkeypatch.setattr(real_backends, "gmail_latest_from",
                        lambda sender: next((m for m in reversed(g.inbox) if m["from"] == sender), None))
    monkeypatch.setattr(real_backends, "gmail_thread", lambda a: [])
    monkeypatch.setattr(real_backends, "gcal_busy", g.all_busy)
    monkeypatch.setattr(real_backends, "gcal_insert", g.insert)
    monkeypatch.setattr(real_backends, "gcal_get", lambda eid: g.events.get(eid))
    monkeypatch.setattr(real_backends, "gcal_list", g.listed)
    return g


def new_lead(**kw):
    with SessionLocal() as s:
        lead = Lead(**{**LEAD, **kw})
        s.add(lead)
        s.commit()
        return lead.id


def reply(g, lead_id, text):
    """The lead answers from their own mailbox: it lands in your Gmail inbox."""
    with SessionLocal() as s:
        mem = s.get(Lead, lead_id).memory
    g.inbox.append({"id": "INBOX:9", "message_id": "<r@example.com>", "subject": "Re", "text": text,
                    "from": LEAD["email"], "date": None, "in_reply_to": mem["followup"]["message_id"]})


def test_real_mode_books_into_google_calendar_with_every_claim_verified(google):
    llm = FakeLLM(scripted())
    lid = new_lead()
    orchestrator.process_lead(lid, llm)
    with SessionLocal() as s:
        lead = s.get(Lead, lid)
        offered = lead.memory["offered_slots"]
    assert lead.status == "awaiting_reply" and len(google.sent) == 1 and google.logins == 1
    wed_busy = google.busy[0]
    assert not any(wed_busy[0] <= datetime.fromisoformat(o["start"]) < wed_busy[1] for o in offered)

    reply(google, lid, "Option 2 works.")
    orchestrator.process_reply(lid, llm)
    with SessionLocal() as s:
        lead = s.get(Lead, lid)
        claims = s.scalars(select(Claim).where(Claim.lead_id == lid)).all()
        local_events = s.scalars(select(CalendarEvent).where(CalendarEvent.attendee_email == LEAD["email"])).all()
    assert lead.status == "booked"
    assert list(google.events.values())[0]["start"][:16] == offered[1]["start"][:16]
    assert not local_events  # the meeting went to Google, not the demo calendar table
    assert claims and all(c.verified for c in claims)
    assert any("Gmail Sent Mail" in (c.evidence or "") for c in claims if c.kind == "email_sent")


def test_real_mode_catches_a_booking_google_never_saved(google):
    llm = FakeLLM(scripted())
    lid = new_lead()
    orchestrator.process_lead(lid, llm)
    reply(google, lid, "Option 2 works.")
    orchestrator.process_reply(lid, llm, faults={"calendar_drop"})
    with SessionLocal() as s:
        lead = s.get(Lead, lid)
    assert lead.status == "needs_human" and lead.status_reason.startswith("Caught")
    assert not google.events


def test_real_mode_never_emails_a_lead_outside_the_allowlist(google):
    lid = new_lead(email="stranger@harbourline.example")
    orchestrator.process_lead(lid, FakeLLM(scripted()))
    with SessionLocal() as s:
        lead = s.get(Lead, lid)
    assert lead.fit_band == "hot"  # research passed: only the allowlist stood between this lead and an email
    assert not google.sent and lead.status != "awaiting_reply"
    assert "REAL_ALLOWED_RECIPIENTS" in (lead.status_reason or "")
