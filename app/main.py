"""HTTP API + the built dashboard. Interactive docs at /docs."""
import logging
import os
import statistics
import threading
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from . import config, orchestrator
from .config import as_utc
from .agents.chaser import next_due_on
from .db import Claim, Lead, Run, SessionLocal, Step
from .seed import seed
from .tools import Tools

app = FastAPI(title="Lead agents", description="Lead intake → research → reply → booking, with checked results.")
FAULTS = {"email_drop", "calendar_drop", "crm_drop"}


# Every few minutes, follow up quiet leads that are due (app/agents/chaser.py). 0 turns it off.
FOLLOW_UP_EVERY_MIN = float(os.getenv("FOLLOW_UP_EVERY_MIN", "15"))


def _follow_up_loop(stop: threading.Event):
    while not stop.wait(FOLLOW_UP_EVERY_MIN * 60):
        try:
            orchestrator.run_due_follow_ups()
        except Exception:  # a bad tick is logged; the next one tries again
            logging.exception("follow-up tick failed")


@app.on_event("startup")
def _startup():
    seed()
    if FOLLOW_UP_EVERY_MIN > 0:
        threading.Thread(target=_follow_up_loop, args=(threading.Event(),), daemon=True).start()


class LeadIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)
    company: str = Field("", max_length=200)
    title: str = Field("", max_length=200)
    message: str = Field("", max_length=5000)
    faults: list[Literal["email_drop", "calendar_drop", "crm_drop"]] = []  # demo: simulate a lying integration


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    faults: list[Literal["email_drop", "calendar_drop", "crm_drop"]] = []


class DecisionIn(BaseModel):
    outcome: Literal["scored", "disqualified"]
    band: Literal["hot", "warm", "cold"] | None = None


def _iso(dt):
    return as_utc(dt).isoformat() if dt else None


def _lead_summary(lead: Lead, claims: list[Claim]) -> dict:
    return {"id": lead.id, "name": lead.name, "email": lead.email, "company": lead.company, "title": lead.title,
            "status": lead.status, "status_reason": lead.status_reason, "fit_score": lead.fit_score,
            "fit_band": lead.fit_band, "created_at": _iso(lead.created_at),
            "claims_total": len(claims), "claims_verified": sum(1 for c in claims if c.verified),
            "claims_failed": sum(1 for c in claims if c.verified is False),
            "follow_ups": (lead.memory or {}).get("follow_ups", 0),
            "next_follow_up": (d.isoformat() if lead.status == "awaiting_reply" and (d := next_due_on(lead.memory or {}))
                               else None)}


@app.get("/api/health")
def health():
    return {"ok": True, "provider": config.LLM_PROVIDER, "model": config.LLM_MODEL}


@app.post("/api/leads", status_code=201)
def create_lead(body: LeadIn, bg: BackgroundTasks):
    with SessionLocal() as s:
        lead = Lead(source="form", name=body.name.strip(), email=str(body.email).lower(), company=body.company.strip(),
                    title=body.title.strip(), message=body.message.strip(), status="new")
        s.add(lead)
        s.commit()
        out = _lead_summary(lead, [])
    bg.add_task(orchestrator.process_lead, out["id"], None, set(body.faults))
    return out


@app.get("/api/leads")
def list_leads():
    with SessionLocal() as s:
        leads = s.scalars(select(Lead).order_by(Lead.id.desc())).all()
        claims = s.scalars(select(Claim)).all()
        by_lead = {}
        for c in claims:
            by_lead.setdefault(c.lead_id, []).append(c)
        return [_lead_summary(l, by_lead.get(l.id, [])) for l in leads]


@app.get("/api/leads/{lead_id}")
def get_lead(lead_id: int):
    with SessionLocal() as s:
        lead = s.get(Lead, lead_id)
        if not lead:
            raise HTTPException(404, "No such lead")
        claims = s.scalars(select(Claim).where(Claim.lead_id == lead_id).order_by(Claim.id)).all()
        runs = s.scalars(select(Run).where(Run.lead_id == lead_id).order_by(Run.id)).all()
        steps = s.scalars(select(Step).where(Step.run_id.in_([r.id for r in runs])).order_by(Step.run_id, Step.seq)).all()
        out = _lead_summary(lead, claims)
        out["message"] = lead.message
        out["memory"] = lead.memory or {}
        out["claims"] = [{"id": c.id, "run_id": c.run_id, "agent": c.agent, "kind": c.kind, "detail": c.detail,
                          "verified": c.verified, "evidence": c.evidence, "check_ms": round(c.check_ms, 1)}
                         for c in claims]
        out["runs"] = [{"id": r.id, "trigger": r.trigger, "status": r.status, "started_at": _iso(r.started_at),
                        "duration_ms": r.duration_ms, "tokens_in": r.tokens_in, "tokens_out": r.tokens_out,
                        "error": r.error,
                        "steps": [{"seq": st.seq, "agent": st.agent, "kind": st.kind, "name": st.name,
                                   "input": st.input, "output": st.output, "ok": st.ok, "duration_ms": st.duration_ms,
                                   "tokens_in": st.tokens_in, "tokens_out": st.tokens_out}
                                  for st in steps if st.run_id == r.id]} for r in runs]
    tools = Tools()
    out["crm"] = tools.crm_get_contact(out["email"])
    out["crm_notes"] = tools.crm_notes(out["email"])
    try:
        out["emails"] = tools.email_thread(out["email"])
    except Exception as e:  # Mailpit down shouldn't hide the rest of the page
        out["emails"], out["emails_error"] = [], str(e)
    out["meetings"] = [e for e in tools.calendar_list(60) if e["attendee_email"] == out["email"]]
    return out


@app.post("/api/leads/{lead_id}/reply")
def lead_reply(lead_id: int, body: ReplyIn, bg: BackgroundTasks):
    """Demo: the lead replies to our email. The reply goes through Mailpit; the booking agent reads it there."""
    with SessionLocal() as s:
        if not s.get(Lead, lead_id):
            raise HTTPException(404, "No such lead")
    orchestrator.simulate_reply(lead_id, body.text)
    bg.add_task(orchestrator.process_reply, lead_id, None, set(body.faults))
    return {"ok": True}


@app.post("/api/leads/{lead_id}/check-reply")
def check_reply(lead_id: int, bg: BackgroundTasks):
    """Look for a new reply in the inbox and run the booking agent on it."""
    bg.add_task(orchestrator.process_reply, lead_id)
    return {"ok": True}


@app.post("/api/leads/{lead_id}/decision")
def human_decision(lead_id: int, body: DecisionIn, bg: BackgroundTasks):
    """A human answers the question the orchestrator stopped on, and the lead continues."""
    with SessionLocal() as s:
        lead = s.get(Lead, lead_id)
        if not lead:
            raise HTTPException(404, "No such lead")
        if lead.status != "needs_human":
            raise HTTPException(409, f"Lead is '{lead.status}', not waiting for a human")
    if body.outcome == "scored" and not body.band:
        raise HTTPException(422, "band is required when outcome is 'scored'")
    bg.add_task(orchestrator.process_lead, lead_id, None, None, body.model_dump())
    return {"ok": True}


@app.post("/api/leads/{lead_id}/follow-up")
def follow_up_now(lead_id: int, bg: BackgroundTasks):
    """Send this lead's next follow-up now instead of waiting for it to fall due (the inbox is still checked first)."""
    with SessionLocal() as s:
        lead = s.get(Lead, lead_id)
        if not lead:
            raise HTTPException(404, "No such lead")
        if lead.status != "awaiting_reply":
            raise HTTPException(409, f"Lead is '{lead.status}', not waiting for a reply")
    bg.add_task(orchestrator.process_follow_up, lead_id, None, None, True)
    return {"ok": True}


@app.post("/api/follow-ups/run")
def follow_ups_run(bg: BackgroundTasks):
    """Follow up every quiet lead that is due now (the scheduler does this every FOLLOW_UP_EVERY_MIN minutes)."""
    with SessionLocal() as s:
        due = [l.id for l in s.scalars(select(Lead).where(Lead.status == "awaiting_reply")).all()
               if orchestrator.follow_up_due(l)]
    for lead_id in due:
        bg.add_task(orchestrator.process_follow_up, lead_id)
    return {"due": due}


def speed_to_lead(leads: list[Lead]) -> dict:
    """How fast leads hear back, and what following up does. From the leads' own timestamps, not estimates."""
    waits = []
    for l in leads:
        first = (l.memory or {}).get("first_reply_at")
        if first:
            waits.append((as_utc(datetime.fromisoformat(first)) - as_utc(l.created_at)).total_seconds())
    followed = [l for l in leads if (l.memory or {}).get("follow_ups")]
    return {"median_first_reply_s": round(statistics.median(waits), 1) if waits else None,
            "replied_to": len(waits),
            "awaiting_reply": sum(1 for l in leads if l.status == "awaiting_reply"),
            "followed_up": len(followed),
            "follow_ups_sent": sum((l.memory or {}).get("follow_ups", 0) for l in leads),
            "booked_after_follow_up": sum(1 for l in followed if l.status == "booked"),
            "no_response": sum(1 for l in leads if l.status == "no_response")}


# ---- outbound: real businesses, researched from their own sites; nothing sent without approval -------

class DiscoverIn(BaseModel):
    offer: Literal["consulting", "flowsense"]
    category: str = Field("", description="An OpenStreetMap preset label from GET /api/outbound/offers")
    area: str = Field("", max_length=120, description="City or region name as on OpenStreetMap, e.g. Leeds, Doha")
    websites: list[str] = Field(default_factory=list, max_length=200, description="Or: one website per line")
    country: str = Field("", max_length=80)
    limit: int = Field(10, ge=1, le=50)
    source: Literal["map", "overture", "list"] = Field("map", description="OpenStreetMap, Overture Maps, or websites")


class ApproveIn(BaseModel):
    subject: str = Field("", max_length=200)
    body: str = Field("", max_length=5000)


def _research_all(ids: list[int]):
    from .outbound import agent as outbound
    for pid in ids:  # one at a time: a local model is busy enough with one
        try:
            outbound.research(pid)
        except Exception as e:
            logging.exception("research failed")
            outbound._update(pid, status="unreadable", status_reason=f"{type(e).__name__}: {e}")


def _prospect_dict(p, full=False) -> dict:
    d = {"id": p.id, "offer": p.offer, "name": p.name, "website": p.website, "domain": p.domain,
         "category": p.category, "city": p.city, "country": p.country, "source": p.source,
         "source_url": p.source_url, "email": p.email, "status": p.status, "status_reason": p.status_reason,
         "score": p.score, "band": p.band, "facts_count": len(p.facts or []), "dropped_count": len(p.dropped or []),
         "lead_id": p.lead_id}
    if full:
        d |= {"email_url": p.email_url, "facts": p.facts, "dropped": p.dropped, "breakdown": p.breakdown,
              "draft": p.draft}
    return d


@app.get("/api/outbound/offers")
def outbound_offers():
    from .outbound import offers
    return [{"key": o.key, "label": o.label, "about_us": o.about_us, "categories": list(o.categories)}
            for o in offers.OFFERS.values()]


_overture_jobs: dict[str, str] = {}  # country code -> "downloading" / "failed: ..."


@app.get("/api/outbound/overture")
def overture_status():
    """Which countries' Overture Maps data is downloaded (searches run on the local copy)."""
    from .outbound import overture
    out = overture.status()
    for code, job in _overture_jobs.items():
        out[code]["job"] = job
    return out


def _overture_download(code: str):
    from .outbound import overture
    try:
        overture.download(code)
        _overture_jobs.pop(code, None)
    except Exception as e:
        _overture_jobs[code] = f"failed: {type(e).__name__}: {e}"[:300]


@app.post("/api/outbound/overture/{country}/download", status_code=202)
def overture_download(country: str, bg: BackgroundTasks):
    """Download (or refresh) one country's places from Overture Maps; about 2 minutes, in the background."""
    from .outbound import overture
    try:
        code = overture.country_code(country)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if _overture_jobs.get(code) == "downloading":
        return {"country": code, "job": "downloading"}
    _overture_jobs[code] = "downloading"
    bg.add_task(_overture_download, code)
    return {"country": code, "job": "downloading"}


@app.post("/api/outbound/discover", status_code=201)
def outbound_discover(body: DiscoverIn, bg: BackgroundTasks):
    """Find businesses (OpenStreetMap or a website list), store them, and research each in the background."""
    from .outbound import agent as outbound, discover, offers
    offer = offers.get(body.offer)
    if body.websites or body.source == "list":
        found = discover.from_websites(body.websites, body.country)
    elif body.source == "overture":
        from .outbound import overture
        if body.category not in offer.overture:
            raise HTTPException(422, f"Pick a category ({', '.join(offer.overture)})")
        try:
            found = overture.search(offer.overture[body.category], body.area, body.country, body.limit)
        except (ValueError, FileNotFoundError) as e:
            raise HTTPException(409 if isinstance(e, FileNotFoundError) else 422, str(e))
    else:
        if body.category not in offer.categories or not body.area.strip():
            raise HTTPException(422, f"Pick a category ({', '.join(offer.categories)}) and an area, or paste websites")
        try:
            found = discover.from_openstreetmap(offer.categories[body.category], body.area.strip(), body.limit,
                                                country=body.country.strip())
        except Exception as e:
            raise HTTPException(502, f"OpenStreetMap search failed: {type(e).__name__}: {e}")
    ids = outbound.add_prospects(body.offer, found[:body.limit])
    bg.add_task(_research_all, ids)
    return {"found": len(found), "new": len(ids), "ids": ids}


@app.get("/api/outbound/prospects")
def outbound_prospects():
    from .db import Prospect
    with SessionLocal() as s:
        return [_prospect_dict(p) for p in s.scalars(select(Prospect).order_by(Prospect.id.desc())).all()]


@app.get("/api/outbound/prospects/{pid}")
def outbound_prospect(pid: int):
    from .db import Prospect
    with SessionLocal() as s:
        p = s.get(Prospect, pid)
        if not p:
            raise HTTPException(404, "No such prospect")
        return _prospect_dict(p, full=True)


@app.post("/api/outbound/prospects/{pid}/research")
def outbound_research(pid: int, bg: BackgroundTasks):
    bg.add_task(_research_all, [pid])
    return {"ok": True}


@app.post("/api/outbound/prospects/{pid}/approve")
def outbound_approve(pid: int, body: ApproveIn):
    """A person read the draft and approves it (edits allowed). Only now is anything sent."""
    from .outbound import agent as outbound
    try:
        lead_id = outbound.approve_and_send(pid, body.subject or None, body.body or None)
    except outbound.NotAllowed as e:
        raise HTTPException(409, str(e))
    return {"lead_id": lead_id}


@app.post("/api/outbound/prospects/{pid}/skip")
def outbound_skip(pid: int, block: bool = False):
    from .db import Prospect
    from .outbound import agent as outbound
    with SessionLocal() as s:
        p = s.get(Prospect, pid)
        if not p:
            raise HTTPException(404, "No such prospect")
        domain = p.domain
    if block:
        outbound.suppress(domain, "Blocked by hand.")
    outbound._update(pid, status="suppressed" if block else "skipped",
                     status_reason="Blocked by hand: never contact." if block else "Skipped by hand.")
    return {"ok": True}


@app.get("/api/calendar")
def calendar(days: int = 21):
    return Tools().calendar_list(days)


@app.get("/api/eval")
def eval_results():
    """Latest eval run (eval/run_eval.py), for the dashboard's results page."""
    import json
    from eval.measures import measures
    path = config.ROOT / "eval" / "results" / "latest.json"
    if not path.exists():
        raise HTTPException(404, "No eval run yet: python -m eval.run_eval")
    d = json.loads(path.read_text())
    return {"model": d["model"], "minutes": d["minutes"], "leads": len(d["leads"]),
            "measures": measures(d["leads"], d["faults"])}


@app.get("/api/stats")
def stats():
    with SessionLocal() as s:
        by_status = dict(s.execute(select(Lead.status, func.count()).group_by(Lead.status)).all())
        claims = s.execute(select(Claim.verified, func.count()).group_by(Claim.verified)).all()
        runs = s.execute(select(func.count(), func.avg(Run.duration_ms), func.sum(Run.tokens_in),
                                func.sum(Run.tokens_out))).one()
        speed = speed_to_lead(s.scalars(select(Lead)).all())
    c = {bool(k): v for k, v in claims}
    return {"leads_by_status": by_status, "claims_verified": c.get(True, 0), "claims_failed": c.get(False, 0),
            "runs": runs[0], "avg_run_ms": int(runs[1] or 0), "tokens_in": runs[2] or 0, "tokens_out": runs[3] or 0,
            "model": config.LLM_MODEL, "provider": config.LLM_PROVIDER, **speed}


DIST = Path(__file__).resolve().parent.parent / "web" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        return FileResponse(DIST / "index.html")
