"""Check real-mode setup before anything real happens: settings, Gmail login and folders, calendar access.

    docker compose run --rm api python -m tools.check_real              # read-only checks
    docker compose run --rm api python -m tools.check_real --send-test  # also email yourself once

It never emails anyone but GMAIL_USER. The calendar write check creates one event a year from now with no
attendees and deletes it straight away, because only a write proves the "Make changes to events" permission.
"""
import os
import sys
from datetime import timedelta
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path

from app import config, profiles

results: list[tuple[bool, str, str]] = []  # (ok, what, how to fix)


def check(what: str, fix: str = ""):
    """Run a check; any exception (or a False result) is a failure with its fix printed."""
    def wrap(fn):
        try:
            got = fn()
            ok = got is not False
            results.append((ok, what + (f": {got}" if isinstance(got, str) else ""), "" if ok else fix))
        except Exception as e:  # noqa: BLE001 - every failure is reported, not raised
            results.append((False, f"{what}: {type(e).__name__}: {e}", fix))
        return fn
    return wrap


def env(name: str) -> str:
    return os.getenv(name, "").strip()


def run(send_test: bool):
    prof = profiles.current()

    @check("Profile", "Set PROFILE=consulting in .env (tidewell is the fictional demo).")
    def _():
        return f"{env('PROFILE') or 'tidewell'}, signing as {prof.SELLER_NAME} ({prof.SELLER_COMPANY})" \
            if env("PROFILE") == "consulting" and env("SELLER_NAME") else False

    gmail = config.EMAIL_BACKEND == "gmail"
    cal = config.CALENDAR_BACKEND == "google"
    if not gmail:
        results.append((False, "EMAIL_BACKEND is mailpit (demo inbox)", "Set EMAIL_BACKEND=gmail in .env."))
    if not cal:
        results.append((False, "CALENDAR_BACKEND is local (demo calendar)", "Set CALENDAR_BACKEND=google in .env."))

    if gmail:
        from app import real_backends as rb

        @check("Allowlist", "Set REAL_ALLOWED_RECIPIENTS to addresses you own, including GMAIL_USER.")
        def _():
            return ", ".join(sorted(rb.ALLOWED)) if rb.GMAIL_USER.lower() in rb.ALLOWED else False

        @check("Gmail IMAP login", "Use a 16-character app password (Google Account > Security > App passwords; "
                                   "needs 2-Step Verification), and enable IMAP in Gmail settings.")
        def _():
            m = rb._imap()
            try:
                return f"Sent = {rb.special_folder(m, chr(92) + 'Sent')}, All = {rb.special_folder(m, chr(92) + 'All')}"
            finally:
                m.logout()

        @check("Gmail SMTP login", "Same app password as IMAP.")
        def _():
            import smtplib
            with smtplib.SMTP("smtp.gmail.com", 587, timeout=20) as s:
                s.starttls()
                s.login(rb.GMAIL_USER, rb.GMAIL_APP_PASSWORD)
            return "ok"

        if send_test:
            @check("Test email to yourself, then found in Sent Mail by Message-ID")
            def _():
                msg = EmailMessage()
                msg["From"], msg["To"] = rb.GMAIL_USER, rb.GMAIL_USER
                msg["Subject"] = "lead-agents setup check"
                msg["Message-ID"] = mid = make_msgid(domain=rb.GMAIL_USER.split("@")[-1])
                msg.set_content("Sent by tools/check_real.py. Safe to delete.")
                rb.gmail_send(msg)
                import time
                for _ in range(6):  # Sent Mail can take a few seconds to show it
                    if rb.gmail_find(mid):
                        return "sent and verified"
                    time.sleep(3)
                return False

    if cal:
        from app import real_backends as rb

        @check("Service-account key file", "Save the JSON key as secrets/google-service-account.json.")
        def _():
            path = Path(env("GOOGLE_SERVICE_ACCOUNT_FILE"))
            return f"{path.name} found" if path.is_file() else False

    if cal and Path(env("GOOGLE_SERVICE_ACCOUNT_FILE")).is_file():  # no key: the checks below can only fail
        @check("Calendar read (free/busy)", "Share the calendar with the service account's email "
                                            "(client_email in the key) and set GOOGLE_CALENDAR_ID.")
        def _():
            start = config.now()
            out = rb._cal("POST", "/freeBusy", json={"timeMin": start.isoformat(),
                                                     "timeMax": (start + timedelta(days=7)).isoformat(),
                                                     "items": [{"id": rb._cal_id()}]})
            errors = out.get("calendars", {}).get(rb._cal_id(), {}).get("errors")
            if errors:
                raise RuntimeError(errors[0].get("reason", errors))
            return f"{len(rb.gcal_busy(start, start + timedelta(days=7)))} busy blocks in the next 7 days"

        @check("Calendar write (insert, then delete)", "Give the service account 'Make changes to events' "
                                                       "on the calendar's sharing settings.")
        def _():
            ev = rb.gcal_insert(config.now() + timedelta(days=365), 15, "lead-agents setup check", rb.GMAIL_USER
                                or "setup-check@invalid")
            ok = rb.gcal_get(ev["id"]) is not None
            rb._cal("DELETE", f"/calendars/{rb._cal_id()}/events/{ev['id']}")
            return "ok" if ok else False

    @check("Model reachable", "Start Ollama (ollama serve) and pull the model, or fix LLM_* in .env.")
    def _():
        from app.llm import get_llm
        got = get_llm().json("Reply with JSON only.", 'Return {"ok": true}.')
        return f"{got.model or config.LLM_MODEL} answered in {got.ms} ms" if got.data else False

    print()
    for ok, what, fix in results:
        print(f"  {'OK  ' if ok else 'FAIL'}  {what}")
        if fix:
            print(f"        fix: {fix}")
    bad = sum(not ok for ok, *_ in results)
    print(f"\n{'Ready for real mode.' if not bad else f'{bad} to fix (see docs/REAL_MODE.md).'}\n")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(run("--send-test" in sys.argv))
