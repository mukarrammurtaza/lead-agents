"""Tidewell Automation (fictional): workflow automation for operations teams. See data/icp.md."""
import re

from .. import config
from ..tools import FREE_MAIL, _norm_company

SELLER_NAME = config.SALES_NAME
SELLER_COMPANY = config.COMPANY_NAME
SERVICES = ("workflow automation and AI agents for operations teams: order processing, invoice and document "
            "handling, scheduling, customer email triage, CRM data entry, reporting")

TARGET = {"logistics", "ecommerce", "professional_services", "healthcare"}
ADJACENT = {"manufacturing", "real_estate", "education"}
GOOD_REGIONS = {"UK", "EU", "North America"}
DECISION = ("founder", "owner", "chief", "ceo", "coo", "cfo", "cto", "cio", "vp", "vice president", "director",
            "head of", "partner", "managing")
MANAGER = ("manager", "lead", "supervisor", "coordinator")

CATEGORIES = {"buyer", "job_seeker", "vendor_pitch", "student", "spam"}
NEEDS = {"strong", "some", "none"}
TIMELINES = {"now", "this_quarter", "later", "unknown"}

CLASSIFY_SYSTEM = """You read inbound sales enquiries for Tidewell Automation, which builds workflow automation and AI agents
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


def validate(read: dict) -> str | None:
    for key, allowed in (("category", CATEGORIES), ("need", NEEDS), ("timeline", TIMELINES)):
        if read.get(key) not in allowed:
            return f"{key} must be one of {sorted(allowed)}"
    return None


def context(lead: dict, company: dict | None) -> str:
    return (f"Name: {lead['name']}\nJob title: {lead['title'] or '(not given)'}\n"
            f"Company: {lead['company'] or '(not given)'}"
            + (f" ({company['industry'].replace('_', ' ')}, {company['employees']} employees)" if company else ""))


def _same_company(claimed: str, real: str) -> bool:
    a, b = _norm_company(claimed), _norm_company(real)
    return bool(a) and (a in b or b in a)


def lookup(tools, lead: dict) -> tuple[dict | None, str | None]:
    company = tools.company_lookup(email=lead["email"], company=lead["company"])
    domain = lead["email"].split("@")[-1].lower()
    if not company:
        return None, f"Company '{lead['company'] or domain}' not found in the company lookup."
    if company["matched_by"] == "company_name" and domain in FREE_MAIL:
        return company, f"Writes from a free email address ({domain}); can't confirm they work at {company['name']}."
    if company["matched_by"] == "company_name":
        return company, f"Email domain {domain} doesn't belong to {company['name']} ({company['domain']})."
    if lead["company"].strip() and not _same_company(lead["company"], company["name"]):
        return company, f"Says they're from '{lead['company']}' but the email domain belongs to {company['name']}."
    return company, None


def seniority(title: str) -> tuple[int, str]:
    t = title.lower()

    def has(words):  # whole words: 'coo' must not match 'coordinator'
        return any(re.search(rf"\b{re.escape(w)}\b", t) for w in words)

    if has(DECISION):
        return 15, "decision maker"
    if has(MANAGER):
        return 8, "manager"
    return 0, "not a decision maker"


MAX_POINTS = {'industry': 30, 'size': 25, 'region': 10, 'role': 15, 'need': 20, 'timeline': 10}


def score(company: dict, lead: dict, read: dict) -> tuple[int, list[dict]]:
    parts = []

    def add(criterion, points, reason):  # max lets the dashboard draw each bar to scale
        parts.append({"criterion": criterion, "points": points, "max": MAX_POINTS[criterion], "reason": reason})

    ind = company["industry"]
    add("industry", 30 if ind in TARGET else 10 if ind in ADJACENT else 0, ind.replace("_", " "))
    n = company["employees"]
    add("size", 25 if 50 <= n <= 1000 else 10 if (20 <= n < 50 or 1000 < n <= 5000) else 0, f"{n} employees")
    add("region", 10 if company["region"] in GOOD_REGIONS else 0, company["region"])
    pts, why = seniority(lead["title"])
    add("role", pts, f"{lead['title'] or 'no title'}: {why}")
    add("need", {"strong": 20, "some": 10}.get(read["need"], 0), read.get("need_summary") or read["need"])
    add("timeline", {"now": 10, "this_quarter": 5}.get(read["timeline"], 0), read["timeline"].replace("_", " "))
    return min(100, sum(p["points"] for p in parts)), parts


def band(points: int) -> str:
    return "hot" if points >= 75 else "warm" if points >= 50 else "cold"


def not_a_buyer(read: dict) -> str | None:
    return None if read["category"] == "buyer" else f"Not a buyer: {read['category'].replace('_', ' ')}."


def out_of_scope(read: dict) -> bool:
    return read["need"] == "none"
