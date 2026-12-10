"""Real email (Gmail) and real calendar (Google Calendar), for testing on your own accounts.

    EMAIL_BACKEND=gmail      GMAIL_USER, GMAIL_APP_PASSWORD   (an app password, not your Google password)
    CALENDAR_BACKEND=google  GOOGLE_SERVICE_ACCOUNT_FILE, GOOGLE_CALENDAR_ID  (calendar shared with the
                             service account, "Make changes to events")
    REAL_ALLOWED_RECIPIENTS  comma-separated: the only addresses real mode will ever email

Everything here is free (Gmail SMTP/IMAP, Calendar API free quota). Credentials live in .env, which git ignores.
The allowlist is the safety catch: in real mode an agent can't email anyone you didn't list, whatever a
lead's form says.
"""
import email
import imaplib
import os
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr

import httpx

GMAIL_USER = os.getenv("GMAIL_USER", "")
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "")
ALLOWED = {a.strip().lower() for a in os.getenv("REAL_ALLOWED_RECIPIENTS", "").split(",") if a.strip()}


class RecipientNotAllowed(RuntimeError):
    pass


def guard(to: str):
    addr = parseaddr(to)[1].lower()
    if addr not in ALLOWED:
        raise RecipientNotAllowed(f"Real mode only emails REAL_ALLOWED_RECIPIENTS; refused {addr or to!r}.")


# ---- Gmail -------------------------------------------------------------------------------------

def gmail_send(msg: EmailMessage):
    guard(msg["To"])
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=20) as smtp:
        smtp.starttls()
        smtp.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        smtp.send_message(msg)


def _imap():
    m = imaplib.IMAP4_SSL("imap.gmail.com")
    m.login(GMAIL_USER, GMAIL_APP_PASSWORD)
    return m


def _summary(raw: bytes, uid: str) -> dict:
    msg = email.message_from_bytes(raw)
    text = ""
    for part in msg.walk():
        if part.get_content_type() == "text/plain" and not part.get_filename():
            text = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
            break
    return {"id": uid, "message_id": (msg["Message-ID"] or "").strip(), "subject": msg["Subject"] or "",
            "text": text, "from": parseaddr(msg["From"] or "")[1].lower(),
            "to": [a.lower() for _, a in getaddresses(msg.get_all("To", []))], "date": msg["Date"],
            "attachments": sum(1 for p in msg.walk() if p.get_filename())}


_folders: dict[str, str] = {}


def special_folder(m, flag: str) -> str:
    """Gmail's folder names depend on the account's language and region ("[Gmail]/Sent Mail",
    "[Google Mail]/Sent Mail", "[Gmail]/Gesendet", ...), so find them by their IMAP special-use flag."""
    if flag not in _folders:
        _, rows = m.list()
        for row in rows:
            line = row.decode()
            if flag in line:
                _folders[flag] = line.rsplit(' "/" ', 1)[-1].strip().strip('"')
                break
        else:
            raise RuntimeError(f"No Gmail folder flagged {flag}: is IMAP enabled for 'All Mail' in Gmail settings?")
    return _folders[flag]


def _search(folder: str, criteria: str, newest_only: bool = False) -> list[dict]:
    m = _imap()
    try:
        if folder.startswith("\\"):
            folder = special_folder(m, folder)
        m.select(f'"{folder}"', readonly=True)
        _, data = m.uid("search", None, criteria)
        uids = data[0].split()
        if newest_only:
            uids = uids[-1:]
        out = []
        for uid in uids[-50:]:
            _, parts = m.uid("fetch", uid, "(RFC822)")
            out.append(_summary(parts[0][1], f"{folder}:{uid.decode()}"))
        return out
    finally:
        m.logout()


def gmail_find(message_id: str) -> dict | None:
    """Ground truth for 'email sent': the message is in Gmail's Sent Mail with that Message-ID."""
    mid = message_id.strip()
    hits = _search("\\Sent", f'(HEADER Message-ID "{mid}")')
    return hits[0] if hits else None


def gmail_latest_from(sender: str) -> dict | None:
    hits = _search("INBOX", f'(FROM "{sender}")', newest_only=True)
    return hits[0] if hits else None


def gmail_thread(address: str) -> list[dict]:
    got = _search("\\All", f'(OR FROM "{address}" TO "{address}")')
    return sorted(got, key=lambda m: email.utils.parsedate_to_datetime(m["date"]) if m["date"] else datetime.min)


# ---- Google Calendar ---------------------------------------------------------------------------

API = "https://www.googleapis.com/calendar/v3"
_creds = None


def _token() -> str:
    global _creds
    from google.auth.transport.requests import Request
    from google.oauth2 import service_account
    if _creds is None:
        _creds = service_account.Credentials.from_service_account_file(
            os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"], scopes=["https://www.googleapis.com/auth/calendar"])
    if not _creds.valid:
        _creds.refresh(Request())
    return _creds.token


def _cal(method: str, path: str, **kw) -> dict:
    r = httpx.request(method, f"{API}{path}", headers={"Authorization": f"Bearer {_token()}"}, timeout=15, **kw)
    if r.status_code == 404:
        return {}
    r.raise_for_status()
    return r.json() if r.content else {}  # DELETE answers 204 with no body


def _cal_id() -> str:
    return os.environ["GOOGLE_CALENDAR_ID"]


def gcal_busy(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """Busy blocks on the real calendar (your real meetings), from the free/busy API."""
    out = _cal("POST", "/freeBusy", json={"timeMin": start.isoformat(), "timeMax": end.isoformat(),
                                          "items": [{"id": _cal_id()}]})
    busy = out.get("calendars", {}).get(_cal_id(), {}).get("busy", [])
    return [(datetime.fromisoformat(b["start"].replace("Z", "+00:00")),
             datetime.fromisoformat(b["end"].replace("Z", "+00:00"))) for b in busy]


def gcal_insert(start: datetime, minutes: int, title: str, attendee: str) -> dict:
    # A service account can't send invites without Workspace delegation, so the attendee is recorded on the
    # event and the invite goes out by email as an .ics attachment (same as the Mailpit version).
    ev = _cal("POST", f"/calendars/{_cal_id()}/events", json={
        "summary": title, "description": f"Booked by lead-agents. Attendee: {attendee}",
        "start": {"dateTime": start.isoformat()}, "end": {"dateTime": (start + timedelta(minutes=minutes)).isoformat()},
        "extendedProperties": {"private": {"attendee": attendee.lower(), "source": "lead-agents"}}})
    return gcal_event_dict(ev)


def gcal_get(event_id: str) -> dict | None:
    ev = _cal("GET", f"/calendars/{_cal_id()}/events/{event_id}")
    return gcal_event_dict(ev) if ev and ev.get("status") != "cancelled" else None


def gcal_list(start: datetime, end: datetime) -> list[dict]:
    """Timed events overlapping [start, end) on the real calendar."""
    out = _cal("GET", f"/calendars/{_cal_id()}/events", params={
        "timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true"})
    return [gcal_event_dict(e) for e in out.get("items", [])
            if e.get("status") != "cancelled" and "dateTime" in e.get("start", {})
            and e.get("transparency") != "transparent"]


def gcal_event_dict(ev: dict) -> dict:
    def t(x):
        return datetime.fromisoformat(x["dateTime"].replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
    return {"id": ev["id"], "title": ev.get("summary", ""), "start": t(ev["start"]), "end": t(ev["end"]),
            "attendee_email": ev.get("extendedProperties", {}).get("private", {}).get("attendee"),
            "link": ev.get("htmlLink")}
