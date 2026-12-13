"""Tables. Two kinds live here:

- The *systems the agents act on*: company directory, CRM (contacts + notes), calendar events.
  Email lives in Mailpit, not here.
- The *orchestrator's own records*: leads, runs, trace steps and claims.

Claims are checked against the first kind, never against what the agent said about itself.
"""
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from . import config


class Base(DeclarativeBase):
    pass


def _now():
    return config.now()


# ---- systems the agents act on -------------------------------------------------------------

class Company(Base):
    """Cached company lookup (fictional). Stands in for Clearbit/Apollo-style enrichment."""
    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), index=True)
    domain: Mapped[str] = mapped_column(String(200), unique=True)
    industry: Mapped[str] = mapped_column(String(60))
    employees: Mapped[int] = mapped_column(Integer)
    country: Mapped[str] = mapped_column(String(60))
    region: Mapped[str] = mapped_column(String(30))
    description: Mapped[str] = mapped_column(Text)


class Contact(Base):
    """CRM contact. The research and follow-up agents write here; verification reads it back."""
    __tablename__ = "crm_contacts"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(200), default="")
    company: Mapped[str] = mapped_column(String(200), default="")
    stage: Mapped[str] = mapped_column(String(30), default="new")
    fit_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fit_band: Mapped[str | None] = mapped_column(String(20), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class CrmNote(Base):
    __tablename__ = "crm_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("crm_contacts.id"))
    author: Mapped[str] = mapped_column(String(60))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class CalendarEvent(Base):
    """The sales rep's calendar. Busy blocks are seeded; meetings are booked by the booking agent."""
    __tablename__ = "calendar_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    start: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attendee_email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# ---- orchestrator records --------------------------------------------------------------------

class Lead(Base):
    __tablename__ = "leads"
    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(20), default="form")
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(200), index=True)
    company: Mapped[str] = mapped_column(String(200), default="")
    title: Mapped[str] = mapped_column(String(200), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    # new | running | awaiting_reply | needs_human | booked | nurture | disqualified | closed | no_response | failed
    status: Mapped[str] = mapped_column(String(30), default="new")
    status_reason: Mapped[str] = mapped_column(Text, default="")
    fit_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fit_band: Mapped[str | None] = mapped_column(String(20), nullable=True)
    memory: Mapped[dict] = mapped_column(JSON, default=dict)  # shared memory between agents
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"), index=True)
    trigger: Mapped[str] = mapped_column(String(20))  # intake | reply | human | follow_up
    status: Mapped[str] = mapped_column(String(20), default="running")  # running | ok | stopped | failed
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")


class Step(Base):
    """One line of the run trace: an LLM call, a tool call, a check or a decision."""
    __tablename__ = "steps"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    agent: Mapped[str] = mapped_column(String(30))
    kind: Mapped[str] = mapped_column(String(20))  # llm | tool | check | decision
    name: Mapped[str] = mapped_column(String(80))
    input: Mapped[dict] = mapped_column(JSON, default=dict)
    output: Mapped[dict] = mapped_column(JSON, default=dict)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)


class Claim(Base):
    """Something an agent says it did, and whether the real system agrees."""
    __tablename__ = "claims"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"), index=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"), index=True)
    agent: Mapped[str] = mapped_column(String(30))
    kind: Mapped[str] = mapped_column(String(30))  # email_sent | meeting_booked | crm_updated
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    verified: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    evidence: Mapped[str] = mapped_column(Text, default="")
    check_ms: Mapped[float] = mapped_column(Float, default=0)


# ---- outbound: businesses we might contact -----------------------------------------------------

class Prospect(Base):
    """A real business found on the map or in a list. Nothing is sent until a person approves the draft."""
    __tablename__ = "prospects"
    id: Mapped[int] = mapped_column(primary_key=True)
    offer: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(200))
    website: Mapped[str] = mapped_column(String(300))
    domain: Mapped[str] = mapped_column(String(200), index=True)
    category: Mapped[str] = mapped_column(String(120), default="")
    city: Mapped[str] = mapped_column(String(120), default="")
    country: Mapped[str] = mapped_column(String(80), default="")
    source: Mapped[str] = mapped_column(String(30))          # openstreetmap | list
    source_url: Mapped[str] = mapped_column(String(300))
    email: Mapped[str] = mapped_column(String(200), default="")
    email_url: Mapped[str] = mapped_column(String(300), default="")  # the page that publishes it
    # found | researching | draft_ready | no_contact | not_a_fit | unreadable | sent | skipped | suppressed
    status: Mapped[str] = mapped_column(String(30), default="found")
    status_reason: Mapped[str] = mapped_column(Text, default="")
    facts: Mapped[list] = mapped_column(JSON, default=list)          # [{fact, quote, url}] all checked
    dropped: Mapped[list] = mapped_column(JSON, default=list)        # facts whose quote wasn't on the page
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    band: Mapped[str | None] = mapped_column(String(20), nullable=True)
    breakdown: Mapped[list] = mapped_column(JSON, default=list)
    draft: Mapped[dict] = mapped_column(JSON, default=dict)          # {subject, body, problems}
    lead_id: Mapped[int | None] = mapped_column(ForeignKey("leads.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Suppression(Base):
    """Never email these again: asked to stop, declined, or blocked by hand. A domain blocks the whole business."""
    __tablename__ = "suppressions"
    id: Mapped[int] = mapped_column(primary_key=True)
    value: Mapped[str] = mapped_column(String(200), unique=True)  # an email or a domain
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


engine = create_engine(config.DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def configure(url: str):
    """Point the app at another database (tests use SQLite)."""
    global engine
    engine = create_engine(url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
    SessionLocal.configure(bind=engine)
    return engine


def init_db():
    Base.metadata.create_all(engine)
