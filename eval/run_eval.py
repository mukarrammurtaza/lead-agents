"""Measure the system on the fictional eval set (eval/leads.json) and print the README numbers.

Needs the real services: Postgres, Mailpit and the model. Uses its own database (`<db>_eval`), reset
each run, and a fixed clock (Monday 11 January 2027, 09:00 UK) so the calendar is the same every time.

    python -m eval.run_eval                 # all 41 leads + the injected-fault checks
    python -m eval.run_eval --only H01,W03  # a few leads
    python -m eval.run_eval --no-faults

Writes eval/results/latest.json (every lead, every check) and prints a markdown summary.
"""
import argparse
import json
import os
import re
import statistics
import time
import uuid
from datetime import datetime
from pathlib import Path

if not os.environ.get("CLOCK_NOW"):  # docker compose passes an empty one
    os.environ["CLOCK_NOW"] = "2027-01-11T09:00:00+00:00"

from sqlalchemy import select  # noqa: E402

from app import config, db, orchestrator  # noqa: E402
from app.agents.followup import unsupported  # noqa: E402
from app.db import CalendarEvent, Claim, Lead, Run, SessionLocal  # noqa: E402
from app.seed import seed  # noqa: E402

HERE = Path(__file__).resolve().parent
STATUS_TO_OUTCOME = {"awaiting_reply": "offer", "nurture": "nurture", "disqualified": "disqualified",
                     "needs_human": "needs_human"}


def use_eval_database():
    url = config.DATABASE_URL
    if url.startswith("postgresql"):
        base, name = url.rsplit("/", 1)
        import psycopg
        admin = base.replace("postgresql+psycopg", "postgresql") + "/postgres"
        with psycopg.connect(admin, autocommit=True) as conn:
            if not conn.execute("select 1 from pg_database where datname = %s", (f"{name}_eval",)).fetchone():
                conn.execute(f'create database "{name}_eval"')
        url = f"{base}/{name}_eval"
    db.configure(url)
    seed(reset=True)


def tagged(email: str, tag: str) -> str:
    """Unique address per eval run (same domain, so company lookup is unaffected): Mailpit keeps old runs."""
    local, domain = email.split("@")
    return f"{local}+{tag}@{domain}"


def fill_reply(template: str, slots: list[dict]) -> str:
    vals = {}
    for i, s in enumerate(slots, 1):
        loc = datetime.fromisoformat(s["start"]).astimezone(config.CALENDAR_TZ)
        vals[f"opt{i}"] = f"{loc.strftime('%A')} {loc.day} {loc.strftime('%B')} at {loc.strftime('%H:%M')}"
        vals[f"opt{i}_day"] = loc.strftime("%A")
        vals[f"opt{i}_time"] = loc.strftime("%H:%M")
    return template.format(**vals)


def lead_state(lead_id: int) -> dict:
    with SessionLocal() as s:
        lead = s.get(Lead, lead_id)
        claims = s.scalars(select(Claim).where(Claim.lead_id == lead_id)).all()
        runs = s.scalars(select(Run).where(Run.lead_id == lead_id)).all()
        events = s.scalars(select(CalendarEvent).where(CalendarEvent.attendee_email == lead.email)).all()
        return {"status": lead.status, "reason": lead.status_reason, "band": lead.fit_band, "score": lead.fit_score,
                "memory": dict(lead.memory or {}),
                "claims": [{"agent": c.agent, "kind": c.kind, "verified": c.verified, "evidence": c.evidence}
                           for c in claims],
                "tokens": sum(r.tokens_in + r.tokens_out for r in runs),
                "events": [config.as_utc(e.start).isoformat() for e in events]}


def booking_ok(expect: dict, state: dict, offered: list[dict]) -> tuple[bool, str]:
    if expect["type"] == "none":
        ok = not state["events"] and state["status"] == expect["status"]
        return ok, f"status {state['status']}, events {state['events']}"
    if state["status"] != "booked" or len(state["events"]) != 1:
        return False, f"status {state['status']}, events {state['events']}"
    start = datetime.fromisoformat(state["events"][0])
    if expect["type"] == "option":
        want = datetime.fromisoformat(offered[expect["n"] - 1]["start"])
        return start == want, f"booked {start.isoformat()}, wanted option {expect['n']} {want.isoformat()}"
    loc = start.astimezone(config.CALENDAR_TZ)
    part = "morning" if loc.hour < 12 else "afternoon"
    ok = loc.strftime("%A").lower() == expect["weekday"] and part == expect["part"]
    return ok, f"booked {loc.strftime('%A %H:%M')}, wanted {expect['weekday']} {expect['part']}"


def run_lead(case: dict, tag: str) -> dict:
    t0 = time.perf_counter()
    with SessionLocal() as s:
        lead = Lead(name=case["name"], email=tagged(case["email"], tag).lower(), company=case["company"],
                    title=case["title"], message=case["message"])
        s.add(lead)
        s.commit()
        lead_id = lead.id
    orchestrator.process_lead(lead_id)
    st = lead_state(lead_id)
    exp = case["expect"]
    got_outcome = STATUS_TO_OUTCOME.get(st["status"], st["status"])
    r = {"id": case["id"], "expected_outcome": exp["outcome"], "outcome": got_outcome,
         "outcome_ok": got_outcome == exp["outcome"], "expected_band": exp["band"], "band": st["band"],
         "score": st["score"], "band_ok": None, "reason": st["reason"]}
    if exp["band"]:
        r["band_ok"] = st["band"] == exp["band"]
    fu = st["memory"].get("followup") or {}
    r["email_body"] = fu.get("body")
    r["followup_outcome"] = fu.get("outcome")
    r["first_draft_problems"] = fu.get("first_draft_problems")
    research = st["memory"].get("research") or {}
    r["read"] = research.get("read")

    if case["reply"] and exp["booking"]:
        offered = st["memory"].get("offered_slots") or []
        if st["status"] == "awaiting_reply" and offered:
            text = fill_reply(case["reply"], offered)
            orchestrator.simulate_reply(lead_id, text)
            orchestrator.process_reply(lead_id)
            st = lead_state(lead_id)
            r["reply"] = text
            r["reading"] = (st["memory"].get("booking") or {}).get("reading")
            r["booking_ok"], r["booking_detail"] = booking_ok(exp["booking"], st, offered)
        else:
            r["booking_ok"], r["booking_detail"] = False, f"never offered times (status {st['status']})"
        r["status_after_reply"] = st["status"]
    r["claims"] = st["claims"]
    r["tokens"] = st["tokens"]
    r["seconds"] = round(time.perf_counter() - t0, 1)
    return r


FAULT_CASES = [  # (base lead, fault, injected on)
    ("H01", "email_drop", "intake"), ("H03", "crm_drop", "intake"),
    ("H06", "calendar_drop", "reply"), ("H10", "email_drop", "reply")]


def run_fault(case: dict, fault: str, when: str, tag: str) -> dict:
    with SessionLocal() as s:
        lead = Lead(name=case["name"], email=tagged(case["email"], f"{tag}-{fault}").lower(), company=case["company"],
                    title=case["title"], message=case["message"])
        s.add(lead)
        s.commit()
        lead_id = lead.id
    orchestrator.process_lead(lead_id, faults={fault} if when == "intake" else None)
    if when == "reply":
        st = lead_state(lead_id)
        if st["status"] != "awaiting_reply":
            return {"id": case["id"], "fault": fault, "when": when, "caught": False,
                    "detail": f"setup failed: status {st['status']}"}
        orchestrator.simulate_reply(lead_id, "Option 1 works for me.")
        orchestrator.process_reply(lead_id, faults={fault})
    st = lead_state(lead_id)
    unverified = [c for c in st["claims"] if c["verified"] is False]
    caught = bool(unverified) and st["status"] == "needs_human"
    return {"id": case["id"], "fault": fault, "when": when, "caught": caught, "status": st["status"],
            "detail": unverified[0]["evidence"] if unverified else st["reason"]}


def pct(a, b):
    return f"{a} / {b} ({100 * a / b:.0f}%)" if b else "n/a"


def summarise(results: list[dict], faults: list[dict]) -> str:
    n = len(results)
    outcome_ok = sum(r["outcome_ok"] for r in results)
    banded = [r for r in results if r["expected_band"]]
    band_ok = sum(bool(r["band_ok"]) for r in banded)
    drafted = [r for r in results if r["followup_outcome"]]
    sent = [r for r in drafted if r["followup_outcome"] == "sent"]
    held = [r for r in drafted if r["followup_outcome"] == "needs_human"]
    first_clean = sum(1 for r in drafted if not r["first_draft_problems"])
    bookings = [r for r in results if "booking_ok" in r]
    claims = [c for r in results for c in r["claims"]]
    verified = sum(1 for c in claims if c["verified"])
    secs = [r["seconds"] for r in results]
    toks = [r["tokens"] for r in results]
    nonbuyers = [r for r in results if r["expected_outcome"] == "disqualified"]
    lines = [
        "| Measure | Result |", "|---|---|",
        f"| Right next step (offer a call / nurture / no reply / ask a human) | **{pct(outcome_ok, n)}** |",
        f"| Fit band correct (hot / warm / cold) | **{pct(band_ok, len(banded))}** |",
        f"| Non-buyers (job seekers, vendors, students, spam) sent nothing | **{pct(sum(r['outcome_ok'] for r in nonbuyers), len(nonbuyers))}** |",
        f"| Leads a human must check that were stopped before anything was sent | **{pct(sum(r['outcome_ok'] for r in results if r['expected_outcome'] == 'needs_human'), sum(1 for r in results if r['expected_outcome'] == 'needs_human'))}** |",
        f"| First drafts that passed the fact check | {pct(first_clean, len(drafted))} |",
        f"| Replies sent / held for a human after failing the fact check twice | {len(sent)} / {len(held)} |",
        f"| Bookings correct (right slot, no double booking, declines and auto-replies not booked) | **{pct(sum(r['booking_ok'] for r in bookings), len(bookings))}** |",
        f"| Agent claims verified against the real system | **{pct(verified, len(claims))}** |",
    ]
    if faults:
        lines.append(f"| Injected false \"done\" claims caught | **{pct(sum(f['caught'] for f in faults), len(faults))}** |")
    lines += [f"| Time per lead (median / max) | {statistics.median(secs):.1f} s / {max(secs):.1f} s |",
              f"| Tokens per lead (median) | {int(statistics.median(toks))} |"]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--no-faults", action="store_true")
    args = ap.parse_args()
    cases = json.loads((HERE / "leads.json").read_text())
    if args.only:
        keep = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in keep]
    use_eval_database()
    tag = uuid.uuid4().hex[:6]
    print(f"model {config.LLM_PROVIDER}:{config.LLM_MODEL}  clock {config.now().isoformat()}  run {tag}\n")
    t0 = time.perf_counter()
    results = []
    for c in cases:
        r = run_lead(c, tag)
        results.append(r)
        flag = "ok " if r["outcome_ok"] and r["band_ok"] is not False and r.get("booking_ok", True) else "XX "
        print(f"{flag}{c['id']}: expected {r['expected_outcome']}/{r['expected_band']}, got {r['outcome']}/{r['band']}"
              f" ({r['score']})" + (f"; booking {'ok' if r['booking_ok'] else 'WRONG'}: {r['booking_detail']}"
                                    if "booking_ok" in r else "") + f"  [{r['seconds']}s]", flush=True)
    faults = []
    if not args.no_faults:
        by_id = {c["id"]: c for c in json.loads((HERE / "leads.json").read_text())}
        for base, fault, when in FAULT_CASES:
            f = run_fault(by_id[base], fault, when, tag)
            faults.append(f)
            print(f"{'ok ' if f['caught'] else 'XX '}fault {fault} on {when}: {f['detail']}", flush=True)
    summary = summarise(results, faults)
    total = time.perf_counter() - t0
    print(f"\n{len(results)} leads in {total / 60:.1f} min, model {config.LLM_MODEL}\n\n{summary}")
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    (out / "latest.json").write_text(json.dumps({"model": config.LLM_MODEL, "run": tag, "minutes": round(total / 60, 1),
                                                 "leads": results, "faults": faults, "summary": summary}, indent=1))


if __name__ == "__main__":
    main()
