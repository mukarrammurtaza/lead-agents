"""Research agent: look the lead up, score fit against the ideal customer profile (data/icp.md).

Split of work, same rule as everywhere in this project: the model *reads* (what does this person
want, how soon, are they even a buyer?), code *decides* (points, band, when to stop). Company facts
come from the lookup tool, never from the model's memory.
"""
import re

from ..llm import LLM, LLMError
from ..tools import FREE_MAIL, Tools, _norm_company
from ..trace import Tracer

AGENT = "research"

TARGET = {"logistics", "ecommerce", "professional_services", "healthcare"}
ADJACENT = {"manufacturing", "real_estate", "education"}
GOOD_REGIONS = {"UK", "EU", "North America"}
DECISION = ("founder", "owner", "chief", "ceo", "coo", "cfo", "cto", "cio", "vp", "vice president", "director",
            "head of", "partner", "managing")
MANAGER = ("manager", "lead", "supervisor", "coordinator")

CATEGORIES = {"buyer", "job_seeker", "vendor_pitch", "student", "spam"}
NEEDS = {"strong", "some", "none"}
TIMELINES = {"now", "this_quarter", "later", "unknown"}

SYSTEM = """You read inbound sales enquiries for Tidewell Automation, which builds workflow automation and AI agents
for operations teams (order processing, invoice and document handling, scheduling, customer email triage,
CRM data entry, reporting).

Classify the enquiry. Return ONLY a JSON object:
{
 "category": "buyer" | "job_seeker" | "vendor_pitch" | "student" | "spam",
 "need": "strong" | "some" | "none",
 "need_summary": "<one sentence, in your words, of what they want; empty if nothing>",
 "timeline": "now" | "this_quarter" | "later" | "unknown",
 "evidence": "<the exact words from the message that support your answer>"
}
category: buyer = could buy from us (even if a poor fit). job_seeker = wants a job or internship.
vendor_pitch = selling something to us (SEO, leads, outsourcing). student = school/university project or homework.
spam = gibberish, scams, unrelated promotion.
need: strong = asks for automation of an operations workflow like the ones above. some = vague interest in
automation/AI, or exploring. none = wants something else (website, logo, app, hardware) or states no need.
timeline: now = within about a month ("asap", "this month", "next few weeks"). this_quarter = within ~3 months.
later = later than that, or "next year". unknown = not stated.
Use only what the message says. Do not guess facts that are not there."""


def _same_company(claimed: str, real: str) -> bool:
    a, b = _norm_company(claimed), _norm_company(real)
    return bool(a) and (a in b or b in a)


def seniority(title: str) -> tuple[int, str]:
    t = title.lower()

    def has(words):  # whole words: 'coo' must not match 'coordinator'
        return any(re.search(rf"\b{re.escape(w)}\b", t) for w in words)

    if has(DECISION):
        return 15, "decision maker"
    if has(MANAGER):
        return 8, "manager"
    return 0, "not a decision maker"


def score(company: dict, title: str, read: dict) -> tuple[int, list[dict]]:
    """Points per ICP criterion. Returns (score 0-100, breakdown)."""
    parts = []

    def add(criterion, points, reason):
        parts.append({"criterion": criterion, "points": points, "reason": reason})

    ind = company["industry"]
    add("industry", 30 if ind in TARGET else 10 if ind in ADJACENT else 0, ind.replace("_", " "))
    n = company["employees"]
    add("size", 25 if 50 <= n <= 1000 else 10 if (20 <= n < 50 or 1000 < n <= 5000) else 0, f"{n} employees")
    add("region", 10 if company["region"] in GOOD_REGIONS else 0, company["region"])
    pts, why = seniority(title)
    add("role", pts, f"{title or 'no title'}: {why}")
    add("need", {"strong": 20, "some": 10}.get(read["need"], 0), read.get("need_summary") or read["need"])
    add("timeline", {"now": 10, "this_quarter": 5}.get(read["timeline"], 0), read["timeline"].replace("_", " "))
    return min(100, sum(p["points"] for p in parts)), parts


def band(points: int) -> str:
    return "hot" if points >= 75 else "warm" if points >= 50 else "cold"


def _valid(read: dict) -> str | None:
    if read.get("category") not in CATEGORIES:
        return f"category must be one of {sorted(CATEGORIES)}"
    if read.get("need") not in NEEDS:
        return f"need must be one of {sorted(NEEDS)}"
    if read.get("timeline") not in TIMELINES:
        return f"timeline must be one of {sorted(TIMELINES)}"
    return None


def read_message(llm: LLM, tracer: Tracer, lead: dict, company: dict | None) -> dict:
    """Ask the model to classify the enquiry; one retry with the validation error, then give up."""
    user = (f"Name: {lead['name']}\nJob title: {lead['title'] or '(not given)'}\n"
            f"Company: {lead['company'] or '(not given)'}"
            + (f" ({company['industry'].replace('_', ' ')}, {company['employees']} employees)" if company else "")
            + f"\n\nMessage:\n{lead['message']}")
    problem = None
    for attempt in (1, 2):
        prompt = user if not problem else f"{user}\n\nYour previous answer was invalid: {problem}. Try again."
        try:
            read = tracer.llm(AGENT, llm, f"classify_enquiry#{attempt}", SYSTEM, prompt).data
        except LLMError as e:
            problem = str(e)
            continue
        problem = _valid(read)
        if not problem:
            return read
    raise LLMError(f"model output still invalid after retry: {problem}")


def run(lead: dict, llm: LLM, tools: Tools) -> dict:
    """Returns {outcome, company, read, score, band, breakdown, reason}.
    outcome: 'scored' | 'disqualified' | 'needs_human'."""
    tracer = tools.tracer
    company = tools.company_lookup(email=lead["email"], company=lead["company"])
    domain = lead["email"].split("@")[-1].lower()

    # Stop early on what code can already see: the profile says these go to a human.
    reason = None
    if not company:
        reason = f"Company '{lead['company'] or domain}' not found in the company lookup."
    elif company["matched_by"] == "company_name" and domain in FREE_MAIL:
        reason = f"Writes from a free email address ({domain}); can't confirm they work at {company['name']}."
    elif company["matched_by"] == "company_name":
        reason = f"Email domain {domain} doesn't belong to {company['name']} ({company['domain']})."
    elif lead["company"].strip() and not _same_company(lead["company"], company["name"]):
        reason = f"Says they're from '{lead['company']}' but the email domain belongs to {company['name']}."

    try:
        read = read_message(llm, tracer, lead, company if not reason else None)
    except LLMError as e:
        tracer.record(AGENT, "decision", "needs_human", output={"reason": str(e)})
        return {"outcome": "needs_human", "company": company, "reason": f"Couldn't classify the message: {e}"}

    if read["category"] != "buyer":
        # A job seeker at an unknown company is still a job seeker: no human needed to say no.
        why = f"Not a buyer: {read['category'].replace('_', ' ')}."
        tracer.record(AGENT, "decision", "disqualified", output={"reason": why, "evidence": read.get("evidence")})
        return {"outcome": "disqualified", "company": company, "read": read, "reason": why}

    if reason:
        tracer.record(AGENT, "decision", "needs_human", output={"reason": reason})
        return {"outcome": "needs_human", "company": company, "read": read, "reason": reason}

    points, breakdown = score(company, lead["title"], read)
    b = band(points)
    if read["need"] == "none" and b != "cold":
        # They asked for something we don't do; a great company doesn't make it a sales call.
        b = "cold"
        breakdown.append({"criterion": "need", "points": 0, "reason": "asks for something we don't do: band capped at cold"})
    tracer.record(AGENT, "decision", f"scored_{b}", output={"score": points, "band": b, "breakdown": breakdown})
    return {"outcome": "scored", "company": company, "read": read, "score": points, "band": b,
            "breakdown": breakdown, "reason": f"Fit {points}/100 ({b})."}
