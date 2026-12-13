"""The tools agents use: company lookup, CRM, calendar, email.

The same functions back the MCP server (app/mcp_server.py), so what Claude Desktop sees is exactly
what the agents use. Every call is traced when a tracer is attached.

`faults` simulates a flaky integration that *reports success without doing the work*, the failure the
verification layer exists to catch: "email_drop", "calendar_drop", "crm_drop".
"""
import smtplib
import uuid
from datetime import date, datetime, time, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid

import httpx
from sqlalchemy import select

from . import config, real_backends
from .config import as_utc
from .db import CalendarEvent, Company, Contact, CrmNote, SessionLocal
from .trace import NullTracer, Tracer

FREE_MAIL = {"mailbox.example", "freemail.example", "inboxly.example"}
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
PREFERRED_TIMES = ["10:00", "14:00", "11:00", "15:00", "09:30", "16:00", "13:30", "09:00", "11:30", "14:30",
                   "15:30", "10:30", "13:00", "16:30"]  # 12:00-13:00 is lunch; last start 16:30
MORNING = {"09:00", "09:30", "10:00", "10:30", "11:00", "11:30"}
HORIZON_BUSINESS_DAYS = 10


def company_dict(c: Company) -> dict:
    return {"name": c.name, "domain": c.domain, "industry": c.industry, "employees": c.employees,
            "country": c.country, "region": c.region, "description": c.description}


def contact_dict(c: Contact) -> dict:
    return {"id": c.id, "email": c.email, "name": c.name, "title": c.title, "company": c.company,
            "stage": c.stage, "fit_score": c.fit_score, "fit_band": c.fit_band}


def event_dict(e: CalendarEvent) -> dict:
    return {"id": e.id, "title": e.title, "start": as_utc(e.start).isoformat(), "end": as_utc(e.end).isoformat(),
            "attendee_email": e.attendee_email}


# ---- calendar helpers (pure) -------------------------------------------------------------------

def business_days(start_after: datetime, n: int = HORIZON_BUSINESS_DAYS) -> list[date]:
    """The next n working days after `start_after` (never the same day: give people notice)."""
    d = start_after.astimezone(config.CALENDAR_TZ).date()
    out = []
    while len(out) < n:
        d += timedelta(days=1)
        if d.weekday() < 5:
            out.append(d)
    return out


def local_slot(day: date, hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime.combine(day, time(h, m), tzinfo=config.CALENDAR_TZ).astimezone(timezone.utc)


def slot_label(start: datetime) -> str:
    """'Tuesday 12 January, 10:00 (UK time)'. Code writes every time a lead sees, never the model."""
    loc = start.astimezone(config.CALENDAR_TZ)
    return f"{loc.strftime('%A')} {loc.day} {loc.strftime('%B')}, {loc.strftime('%H:%M')} (UK time)"


def overlaps(a_start, a_end, b_start, b_end) -> bool:
    return as_utc(a_start) < as_utc(b_end) and as_utc(a_end) > as_utc(b_start)


class Tools:
    def __init__(self, tracer: Tracer | None = None, faults: set[str] | None = None, agent: str = "tool"):
        self.tracer = tracer or NullTracer()
        self.faults = set(faults or ())
        self.agent = agent

    def _step(self, name, input):
        return self.tracer.step(self.agent, "tool", name, input)

    # ---- company lookup ------------------------------------------------------------------------

    def company_lookup(self, email: str = "", company: str = "") -> dict | None:
        """Find a company by the email's domain, else by name. Says which matched."""
        with self._step("company_lookup", {"email": email, "company": company}) as h:
            domain = email.split("@")[-1].lower() if "@" in email else ""
            with SessionLocal() as s:
                c = s.scalar(select(Company).where(Company.domain == domain)) if domain else None
                matched_by = "email_domain" if c else None
                if not c and company.strip():
                    rows = s.scalars(select(Company)).all()
                    want = _norm_company(company)
                    c = next((r for r in rows if _norm_company(r.name) == want), None)
                    matched_by = "company_name" if c else None
                out = {**company_dict(c), "matched_by": matched_by} if c else None
            h.output = {"result": out}
            return out

    def web_company_lookup(self, email: str = "", company: str = "") -> dict | None:
        """Real lookup: the email domain's own website, then Wikidata by exact name (app/web_lookup.py)."""
        from . import web_lookup
        with self._step("web_company_lookup", {"email": email, "company": company}) as h:
            out = web_lookup.lookup(email=email, company=company)
            h.output = {"result": out}
            return out

    # ---- CRM -----------------------------------------------------------------------------------

    def crm_get_contact(self, email: str) -> dict | None:
        with self._step("crm_get_contact", {"email": email}) as h:
            with SessionLocal() as s:
                c = s.scalar(select(Contact).where(Contact.email == email.lower()))
                h.output = {"result": contact_dict(c) if c else None}
                return h.output["result"]

    def crm_upsert_contact(self, email: str, name: str, title: str = "", company: str = "") -> dict:
        with self._step("crm_upsert_contact", {"email": email, "name": name, "title": title,
                                               "company": company}) as h:
            with SessionLocal() as s:
                c = s.scalar(select(Contact).where(Contact.email == email.lower()))
                if not c:
                    c = Contact(email=email.lower(), name=name, stage="new")
                    s.add(c)
                c.name, c.title, c.company = name, title, company
                s.commit()
                h.output = {"result": contact_dict(c)}
                return h.output["result"]

    def crm_update(self, email: str, stage: str, fit_score: int | None = None, fit_band: str | None = None,
                   note: str = "") -> dict:
        """Set a contact's pipeline stage (and fit), optionally with a note."""
        with self._step("crm_update", {"email": email, "stage": stage, "fit_score": fit_score,
                                       "fit_band": fit_band, "note": note}) as h:
            with SessionLocal() as s:
                c = s.scalar(select(Contact).where(Contact.email == email.lower()))
                if not c:
                    raise ValueError(f"no CRM contact {email}")
                if "crm_drop" in self.faults:  # report success, change nothing
                    h.output = {"result": {**contact_dict(c), "stage": stage}, "fault": "crm_drop"}
                    return h.output["result"]
                c.stage = stage
                if fit_score is not None:
                    c.fit_score, c.fit_band = fit_score, fit_band
                if note:
                    s.add(CrmNote(contact_id=c.id, author=self.agent, text=note))
                s.commit()
                h.output = {"result": contact_dict(c)}
                return h.output["result"]

    def crm_notes(self, email: str) -> list[dict]:
        with SessionLocal() as s:
            c = s.scalar(select(Contact).where(Contact.email == email.lower()))
            if not c:
                return []
            notes = s.scalars(select(CrmNote).where(CrmNote.contact_id == c.id).order_by(CrmNote.id)).all()
            return [{"author": n.author, "text": n.text, "created_at": as_utc(n.created_at).isoformat()}
                    for n in notes]

    # ---- calendar ------------------------------------------------------------------------------

    def _events_between(self, s, start: datetime, end: datetime) -> list[CalendarEvent]:
        rows = s.scalars(select(CalendarEvent)).all()
        return [e for e in rows if overlaps(e.start, e.end, start, end)]

    def _google_busy(self):
        if not hasattr(self, "_busy"):  # one free/busy call per run, for the whole booking window
            start = config.now()
            self._busy = real_backends.gcal_busy(start, start + timedelta(days=31))
        return self._busy

    def calendar_is_free(self, start: datetime) -> bool:
        end = start + timedelta(minutes=config.MEETING_MINUTES)
        if config.CALENDAR_BACKEND == "google":  # your real calendar is the only truth
            return not any(overlaps(b0, b1, start, end) for b0, b1 in self._google_busy())
        with SessionLocal() as s:
            return not self._events_between(s, start, end)

    def calendar_free_slots(self, count: int = 3, exclude: list[str] | None = None) -> list[dict]:
        """Up to `count` free 30-minute slots, one per working day, earliest days first."""
        with self._step("calendar_free_slots", {"count": count, "exclude": exclude or []}) as h:
            excluded = {as_utc(datetime.fromisoformat(x)) for x in (exclude or [])}
            out = []
            for day in business_days(config.now()):
                for hhmm in PREFERRED_TIMES:
                    st = local_slot(day, hhmm)
                    if st not in excluded and self.calendar_is_free(st):
                        out.append({"start": st.isoformat(), "label": slot_label(st)})
                        break
                if len(out) >= count:
                    break
            h.output = {"result": out}
            return out

    def calendar_find_slot(self, weekday: str | None = None, part_of_day: str | None = None,
                           at: str | None = None, exclude: list[str] | None = None) -> dict | None:
        """First free slot matching what a person asked for ('Friday afternoon', 'Thursday 15:00'),
        skipping `exclude` (times they already turned down)."""
        with self._step("calendar_find_slot", {"weekday": weekday, "part_of_day": part_of_day, "at": at,
                                               "exclude": exclude or []}) as h:
            excluded = {as_utc(datetime.fromisoformat(x)) for x in (exclude or [])}
            wd = (weekday or "").strip().lower()
            if wd and wd not in WEEKDAYS:
                wd = ""
            times = PREFERRED_TIMES
            if at:
                times = [at] if at in PREFERRED_TIMES else []
            elif part_of_day == "morning":
                times = [t for t in PREFERRED_TIMES if t in MORNING]
            elif part_of_day == "afternoon":
                times = [t for t in PREFERRED_TIMES if t not in MORNING]
            found = None
            for day in business_days(config.now()):
                if wd and WEEKDAYS[day.weekday()] != wd:
                    continue
                for hhmm in times:
                    st = local_slot(day, hhmm)
                    if st not in excluded and self.calendar_is_free(st):
                        found = {"start": st.isoformat(), "label": slot_label(st)}
                        break
                if found or wd:  # a named weekday means the *next* one, not any later one
                    break
            h.output = {"result": found}
            return found

    def calendar_book(self, start: str, attendee_email: str, title: str) -> dict:
        """Book a 30-minute meeting. Refuses a slot that is taken or outside the booking window."""
        with self._step("calendar_book", {"start": start, "attendee_email": attendee_email, "title": title}) as h:
            st = as_utc(datetime.fromisoformat(start))
            en = st + timedelta(minutes=config.MEETING_MINUTES)
            if config.CALENDAR_BACKEND == "google":
                self.__dict__.pop("_busy", None)  # re-read: someone may have booked it since we offered it
                if not self.calendar_is_free(st):
                    raise ValueError("slot taken on the Google calendar")
                if "calendar_drop" in self.faults:
                    out = {"id": "dropped", "title": title, "start": st.isoformat(), "end": en.isoformat(),
                           "attendee_email": attendee_email.lower()}
                    h.output = {"result": out, "fault": "calendar_drop"}
                    return out
                h.output = {"result": real_backends.gcal_insert(st, config.MEETING_MINUTES, title, attendee_email)}
                return h.output["result"]
            with SessionLocal() as s:
                clash = self._events_between(s, st, en)
                if clash:
                    raise ValueError(f"slot taken by event {clash[0].id}")
                ev = CalendarEvent(title=title, start=st, end=en, attendee_email=attendee_email.lower())
                s.add(ev)
                if "calendar_drop" in self.faults:  # report a booking that never reaches the calendar
                    s.flush()
                    out = event_dict(ev)
                    s.rollback()
                    h.output = {"result": out, "fault": "calendar_drop"}
                    return out
                s.commit()
                h.output = {"result": event_dict(ev)}
                return h.output["result"]

    def calendar_get_event(self, event_id) -> dict | None:
        if config.CALENDAR_BACKEND == "google":
            return real_backends.gcal_get(str(event_id))
        with SessionLocal() as s:
            e = s.get(CalendarEvent, event_id)
            return event_dict(e) if e else None

    def calendar_list(self, days: int = 14) -> list[dict]:
        start = config.now()
        if config.CALENDAR_BACKEND == "google":  # the dashboard shows the real calendar, your own events included
            return sorted(real_backends.gcal_list(start, start + timedelta(days=days)), key=lambda e: e["start"])
        with SessionLocal() as s:
            rows = self._events_between(s, start, start + timedelta(days=days))
            return [event_dict(e) for e in sorted(rows, key=lambda e: as_utc(e.start))]

    # ---- email (Mailpit) -----------------------------------------------------------------------

    def email_send(self, to: str, subject: str, body: str, in_reply_to: str | None = None,
                   ics: str | None = None, sender: str | None = None) -> dict:
        with self._step("email_send", {"to": to, "subject": subject, "body": body, "in_reply_to": in_reply_to,
                                       "has_invite": bool(ics)}) as h:
            msg = EmailMessage()
            from . import profiles  # here, not at the top: the profiles import this module
            msg["From"] = sender or f"{profiles.current().SELLER_NAME} <{config.SALES_EMAIL}>"
            msg["To"] = to
            msg["Subject"] = subject
            msg["Message-ID"] = make_msgid(domain=config.SALES_EMAIL.split("@")[-1])
            msg["Date"] = format_datetime(config.now())
            if in_reply_to:
                msg["In-Reply-To"] = in_reply_to
                msg["References"] = in_reply_to
            msg.set_content(body)
            if ics:
                msg.add_attachment(ics.encode(), maintype="text", subtype="calendar", filename="invite.ics")
            out = {"message_id": msg["Message-ID"], "to": to, "subject": subject}
            if "email_drop" in self.faults:  # say "sent", send nothing
                h.output = {"result": out, "fault": "email_drop"}
                return out
            if config.EMAIL_BACKEND == "gmail":
                real_backends.gmail_send(msg)  # refuses anyone not in REAL_ALLOWED_RECIPIENTS
            else:
                with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=15) as smtp:
                    smtp.send_message(msg)
            h.output = {"result": out}
            return out

    def email_find(self, message_id: str) -> dict | None:
        """Look a message up in Mailpit by its Message-ID. This is the ground truth for 'email sent'."""
        if config.EMAIL_BACKEND == "gmail":
            return real_backends.gmail_find(message_id)
        mid = message_id.strip("<>")
        r = httpx.get(f"{config.MAILPIT_API}/api/v1/search", params={"query": f'message-id:"{mid}"'}, timeout=10)
        r.raise_for_status()
        hits = [m for m in r.json().get("messages", []) if m.get("MessageID", "").strip("<>") == mid]
        if not hits:
            return None
        m = hits[0]
        return {"id": m["ID"], "message_id": m["MessageID"], "subject": m["Subject"],
                "to": [t["Address"] for t in m.get("To", [])], "from": m["From"]["Address"],
                "attachments": m.get("Attachments", 0)}

    def email_read(self, mailpit_id: str) -> dict:
        r = httpx.get(f"{config.MAILPIT_API}/api/v1/message/{mailpit_id}", timeout=10)
        r.raise_for_status()
        m = r.json()
        return {"id": m["ID"], "message_id": m["MessageID"], "subject": m["Subject"], "text": m.get("Text", ""),
                "from": m["From"]["Address"], "date": m.get("Date")}

    def email_latest_from(self, sender: str) -> dict | None:
        """Newest message from `sender` to the sales inbox (a lead's reply)."""
        with self._step("email_latest_from", {"from": sender}) as h:
            if config.EMAIL_BACKEND == "gmail":
                h.output = {"result": real_backends.gmail_latest_from(sender)}
                return h.output["result"]
            r = httpx.get(f"{config.MAILPIT_API}/api/v1/search",
                          params={"query": f"from:{sender} to:{config.SALES_EMAIL}", "limit": 1}, timeout=10)
            r.raise_for_status()
            msgs = r.json().get("messages", [])
            out = self.email_read(msgs[0]["ID"]) if msgs else None
            h.output = {"result": out}
            return out

    def email_thread(self, address: str) -> list[dict]:
        """Every message to or from an address, oldest first (for the dashboard)."""
        if config.EMAIL_BACKEND == "gmail":
            return real_backends.gmail_thread(address)
        r = httpx.get(f"{config.MAILPIT_API}/api/v1/search", params={"query": address, "limit": 50}, timeout=10)
        r.raise_for_status()
        msgs = list(reversed(r.json().get("messages", [])))
        return [self.email_read(m["ID"]) for m in msgs]


def _norm_company(name: str) -> str:
    n = name.lower().replace("&", "and")
    for suffix in (" ltd", " limited", " inc", " llc", " gmbh", " plc", " co", " bv", " sas", "."):
        n = n.replace(suffix, "")
    return " ".join(n.replace(",", " ").split())


def make_ics(event: dict, attendee: str) -> str:
    fmt = "%Y%m%dT%H%M%SZ"
    st = datetime.fromisoformat(event["start"]).astimezone(timezone.utc)
    en = datetime.fromisoformat(event["end"]).astimezone(timezone.utc)
    return "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//lead-agents//EN", "METHOD:REQUEST", "BEGIN:VEVENT",
        f"UID:{uuid.uuid5(uuid.NAMESPACE_URL, 'event-' + str(event['id']))}@lead-agents",
        f"DTSTAMP:{config.now().strftime(fmt)}", f"DTSTART:{st.strftime(fmt)}", f"DTEND:{en.strftime(fmt)}",
        f"SUMMARY:{event['title']}", f"ORGANIZER:mailto:{config.SALES_EMAIL}", f"ATTENDEE:mailto:{attendee}",
        "END:VEVENT", "END:VCALENDAR", ""])
