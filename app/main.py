"""HTTP API + the built dashboard. Interactive docs at /docs."""
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from . import config, orchestrator
from .config import as_utc
from .db import Claim, Lead, Run, SessionLocal, Step
from .seed import seed
from .tools import Tools

app = FastAPI(title="Lead agents", description="Lead intake → research → reply → booking, with checked results.")
FAULTS = {"email_drop", "calendar_drop", "crm_drop"}


@app.on_event("startup")
def _startup():
    seed()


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
            "claims_failed": sum(1 for c in claims if c.verified is False)}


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
    c = {bool(k): v for k, v in claims}
    return {"leads_by_status": by_status, "claims_verified": c.get(True, 0), "claims_failed": c.get(False, 0),
            "runs": runs[0], "avg_run_ms": int(runs[1] or 0), "tokens_in": runs[2] or 0, "tokens_out": runs[3] or 0,
            "model": config.LLM_MODEL, "provider": config.LLM_PROVIDER}


DIST = Path(__file__).resolve().parent.parent / "web" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        return FileResponse(DIST / "index.html")
