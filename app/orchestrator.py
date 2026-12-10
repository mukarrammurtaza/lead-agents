"""Orchestrator: decides which agent runs next, keeps the shared memory, stops and asks a human.

    intake ─► research ─┬─ needs a human ───────────────► needs_human (nothing sent)
                        ├─ not a buyer ─────────────────► disqualified (CRM only, no email)
                        ├─ cold ─► follow-up (no times) ► nurture
                        └─ warm/hot ─► follow-up (3 times) ► awaiting_reply
    reply ──► booking ─┬─ booked ► booked │ declined ► closed │ re-offered ► awaiting_reply │ unclear ► needs_human

After every agent, its claims are checked against the real systems (app/verify.py). Any claim
that doesn't check out stops the lead and puts it in front of a human.
"""
import time
import traceback

from . import config
from .agents import booking, followup, research
from .db import Lead, Run, SessionLocal
from .llm import LLM, get_llm
from .tools import Tools
from .trace import Tracer
from .verify import verify_claims


def lead_dict(lead: Lead) -> dict:
    return {"id": lead.id, "name": lead.name, "email": lead.email.lower(), "company": lead.company,
            "title": lead.title, "message": lead.message, "source": (lead.memory or {}).get("source")}


def _update_lead(lead_id: int, **fields):
    with SessionLocal() as s:
        lead = s.get(Lead, lead_id)
        for k, v in fields.items():
            if k == "memory":
                v = {**(lead.memory or {}), **v}
            setattr(lead, k, v)
        s.commit()


def _start_run(lead_id: int, trigger: str) -> int:
    with SessionLocal() as s:
        run = Run(lead_id=lead_id, trigger=trigger)
        s.add(run)
        s.commit()
        return run.id


def _finish_run(run_id: int, tracer: Tracer, t0: float, status: str, error: str = ""):
    with SessionLocal() as s:
        run = s.get(Run, run_id)
        run.status, run.error = status, error
        run.duration_ms = int((time.perf_counter() - t0) * 1000)
        run.tokens_in, run.tokens_out = tracer.tokens_in, tracer.tokens_out
        s.commit()


def _checked(run_id: int, lead_id: int, claims: list[dict], tools: Tools) -> list[dict]:
    """Verify claims; returns the ones that failed."""
    results = verify_claims(run_id, lead_id, claims, tools)
    return [r for r in results if not r["verified"]]


def _stop_for_human(lead_id: int, tracer: Tracer, reason: str):
    tracer.record("orchestrator", "decision", "ask_human", output={"reason": reason})
    _update_lead(lead_id, status="needs_human", status_reason=reason)


def _execute(lead_id: int, trigger: str, body, faults=None) -> int:
    run_id = _start_run(lead_id, trigger)
    tracer = Tracer(run_id)
    t0 = time.perf_counter()
    _update_lead(lead_id, status="running", status_reason="")
    try:
        status = body(run_id, tracer, faults or set())
        _finish_run(run_id, tracer, t0, status)
    except Exception as e:  # a crash is traced and shown, never swallowed
        tracer.record("orchestrator", "decision", "crashed", output={"error": traceback.format_exc(limit=3)}, ok=False)
        _update_lead(lead_id, status="failed", status_reason=f"{type(e).__name__}: {e}")
        _finish_run(run_id, tracer, t0, "failed", f"{type(e).__name__}: {e}")
    return run_id


# ---- intake: research -> follow-up --------------------------------------------------------------

def process_lead(lead_id: int, llm: LLM | None = None, faults: set[str] | None = None,
                 override: dict | None = None) -> int:
    """Run a new lead (or one a human has just decided on) from research to the first reply."""
    llm = llm or get_llm()

    def body(run_id, tracer, faults):
        with SessionLocal() as s:
            lead = lead_dict(s.get(Lead, lead_id))
        rtools = Tools(tracer, faults, agent="research")
        rtools.crm_upsert_contact(lead["email"], lead["name"], lead["title"], lead["company"])

        if override:  # a human made the call the research agent couldn't
            res = {"outcome": override["outcome"], "band": override.get("band"), "score": None,
                   "company": rtools.company_lookup(lead["email"], lead["company"]),
                   "read": {"need_summary": ""}, "breakdown": [],
                   "reason": f"Decided by a human: {override['outcome']} {override.get('band') or ''}".strip()}
            tracer.record("orchestrator", "decision", "human_decision", output=override)
        else:
            res = research.run(lead, llm, rtools)
        _update_lead(lead_id, fit_score=res.get("score"), fit_band=res.get("band"),
                     memory={"research": {k: res.get(k) for k in ("outcome", "company", "read", "score", "band",
                                                                  "breakdown", "reason")}})

        if res["outcome"] == "needs_human":
            rtools.crm_update(lead["email"], "needs_human", note=res["reason"])
            _stop_for_human(lead_id, tracer, res["reason"])
            return "stopped"

        stage = "disqualified" if res["outcome"] == "disqualified" else "researched"
        rtools.crm_update(lead["email"], stage, fit_score=res.get("score"), fit_band=res.get("band"),
                          note=res["reason"])
        failed = _checked(run_id, lead_id, [{"agent": "research", "kind": "crm_updated", "detail": {
            "email": lead["email"], "stage": stage, "fit_score": res.get("score")}}], rtools)
        if failed:
            _stop_for_human(lead_id, tracer, _caught(failed[0]))
            return "stopped"
        if res["outcome"] == "disqualified":
            tracer.record("orchestrator", "decision", "no_reply", output={"reason": res["reason"]})
            _update_lead(lead_id, status="disqualified", status_reason=res["reason"])
            return "ok"

        tracer.record("orchestrator", "decision", "next: followup", output={"band": res["band"]})
        ftools = Tools(tracer, faults, agent="followup")
        out = followup.run(lead, res, llm, ftools)
        _update_lead(lead_id, memory={"followup": {k: out.get(k) for k in (
            "outcome", "offering", "message_id", "body", "first_draft_problems", "draft", "reason")},
            "offered_slots": out.get("slots", [])})
        if out["outcome"] == "needs_human":
            _stop_for_human(lead_id, tracer, out["reason"])
            return "stopped"
        failed = _checked(run_id, lead_id, out["claims"], ftools)
        if failed:
            _stop_for_human(lead_id, tracer, _caught(failed[0]))
            return "stopped"
        if out["offering"]:
            _update_lead(lead_id, status="awaiting_reply", status_reason="Offered 3 times; waiting for a reply.")
        else:
            _update_lead(lead_id, status="nurture", status_reason="Not a fit right now; polite reply sent.")
        return "ok"

    return _execute(lead_id, "human" if override else "intake", body, faults)


# ---- reply: booking -----------------------------------------------------------------------------

def process_reply(lead_id: int, llm: LLM | None = None, faults: set[str] | None = None) -> int:
    llm = llm or get_llm()

    def body(run_id, tracer, faults):
        with SessionLocal() as s:
            row = s.get(Lead, lead_id)
            lead, memory = lead_dict(row), dict(row.memory or {})
        btools = Tools(tracer, faults, agent="booking")
        out = booking.run(lead, memory, llm, btools)
        handled = memory.get("handled_replies", []) + ([out["reply_id"]] if out.get("reply_id") else [])
        _update_lead(lead_id, memory={"booking": {k: out.get(k) for k in ("outcome", "reading", "event", "how",
                                                                           "reason")},
                                      "handled_replies": handled,
                                      **({"offered_slots": out["slots"]} if out.get("slots") else {})})
        if out["outcome"] == "no_reply":
            _update_lead(lead_id, status="awaiting_reply", status_reason=out.get("reason", "No reply yet."))
            return "ok"
        if out["outcome"] == "needs_human":
            _stop_for_human(lead_id, tracer, out["reason"])
            return "stopped"
        failed = _checked(run_id, lead_id, out["claims"], btools)
        if failed:
            _stop_for_human(lead_id, tracer, _caught(failed[0]))
            return "stopped"
        status = {"booked": "booked", "declined": "closed", "reoffered": "awaiting_reply"}[out["outcome"]]
        reason = {"booked": f"Meeting booked ({out.get('how')}).", "declined": "Lead declined.",
                  "reoffered": "Asked-for time not free; offered new times."}[out["outcome"]]
        _update_lead(lead_id, status=status, status_reason=reason)
        return "ok"

    return _execute(lead_id, "reply", body, faults)


AGENT_TEXT = {"followup": "follow-up", "booking": "booking", "research": "research"}
CLAIM_TEXT = {"email_sent": "the email was sent", "meeting_booked": "the meeting was booked",
              "crm_updated": "the CRM was updated"}


def _caught(claim: dict) -> str:
    return f"Caught: the {AGENT_TEXT.get(claim['agent'], claim['agent'])} agent said {CLAIM_TEXT.get(claim['kind'], claim['kind'])}, but the check failed."


def simulate_reply(lead_id: int, text: str):
    """Demo/eval helper: the lead answers our email (sent through Mailpit like a real reply)."""
    if config.EMAIL_BACKEND == "gmail":
        raise RuntimeError("Real mode: reply from the lead's own mailbox instead, then use 'check for reply'.")
    with SessionLocal() as s:
        lead = s.get(Lead, lead_id)
        mem = lead.memory or {}
        email, name = lead.email, lead.name
    Tools().email_send(config.SALES_EMAIL, followup.subject_line(), text,
                       in_reply_to=(mem.get("followup") or {}).get("message_id"), sender=f"{name} <{email}>")
