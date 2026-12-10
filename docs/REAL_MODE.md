# Real mode: your own Gmail and Google Calendar

The demo runs on fictional leads, a local mailbox (Mailpit) and a local calendar. Real mode swaps in your own
Gmail and Google Calendar. Everything else (agents, checks, dashboard) stays the same. Setup is credentials
only, about 15 minutes, all free.

**Safety first.** In real mode nobody is emailed unless their address is in `REAL_ALLOWED_RECIPIENTS`, whatever
a form or a model says. Start with only your own addresses. Credentials live in `.env` and `secrets/`, which
are both git-ignored.

## 1. Gmail app password

Google Account → Security → 2-Step Verification (must be on) → App passwords → create one named
`lead-agents`. You get 16 characters; that is `GMAIL_APP_PASSWORD`. Gmail settings → Forwarding and
POP/IMAP → enable IMAP.

## 2. Google Calendar access (service account)

1. [console.cloud.google.com](https://console.cloud.google.com) → create a project → APIs & Services →
   enable **Google Calendar API**.
2. IAM & Admin → Service accounts → create one → Keys → Add key → JSON. Save the file as
   `secrets/google-service-account.json` in this repo.
3. Google Calendar → the calendar to use → Settings and sharing → Share with specific people → add the
   service account's email (`client_email` in the JSON) with **Make changes to events**. A separate
   "Sales calls" calendar is a good idea; its ID is under "Integrate calendar".

The agents read free/busy from this calendar, so your own meetings are never offered as slots.

## 3. Settings

```bash
cp .env.example .env
```

Uncomment the real-mode block in `.env` and fill it in:

| Setting | Value |
|---|---|
| `PROFILE` | `consulting` (or add your own in `app/profiles/`) |
| `SELLER_NAME`, `SELLER_COMPANY` | used in the signature and the From name |
| `EMAIL_BACKEND` | `gmail` |
| `GMAIL_USER`, `GMAIL_APP_PASSWORD` | from step 1 |
| `REAL_ALLOWED_RECIPIENTS` | comma-separated; include `GMAIL_USER` |
| `CALENDAR_BACKEND` | `google` |
| `GOOGLE_CALENDAR_ID` | from step 2 (your Gmail address for the main calendar) |
| `CALENDAR_TZ` | e.g. `Europe/London`, `Asia/Karachi` |

## 4. Check, then start

```bash
docker compose up -d --build
docker compose run --rm api python -m tools.check_real
```

It logs in to Gmail (IMAP and SMTP) and reads your calendar's free/busy. It also creates one test event a year
from now and deletes it, because that is the only way to prove write access. Each failure prints its fix.
Add `--send-test` to also email yourself once and find that email in Sent Mail.

## 5. First real round trip

1. Dashboard (`http://localhost:8010`) → New lead, using a second address of yours (in the allowlist) as the
   lead's email.
2. A free-mail address can't be matched to a company, so the lead stops at "Needs a person". Choose a band to
   continue.
3. The first reply lands in your second inbox. Answer it like a lead would ("Tuesday works").
4. On the lead page, press **Check for reply**. The meeting appears in your Google Calendar and the
   confirmation, with an invite, arrives in the second inbox.
5. Every claim on the lead page now says where it was checked: Gmail Sent Mail, or the Google calendar.

## What is and isn't tested

- Covered by tests: the whole flow in real mode with Google's servers faked at the network edge
  (`tests/test_real_mode.py`). That covers booking into the Google calendar with every claim verified, a
  dropped booking caught, your real meetings never offered, and the allowlist stopping a valid lead.
- Checked against real Google: a wrong app password is reported by `check_real` with its fix.
- Needs your credentials: a full round trip on real accounts (step 5).
