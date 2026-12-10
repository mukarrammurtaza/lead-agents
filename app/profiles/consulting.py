"""AI automation consulting: the real offers (AI Opportunity Map, Agent & Automation Reliability Audit,
ongoing advisor), with building sold after the advice.

Leads come from two channels:
- marketplace posts (e.g. Upwork), which carry the client's record: country, spend, payment verified, budget
- direct email, looked up on the web (company website, Wikidata)
"""
import os
import re

from ..web_lookup import REAL_FREE_MAIL

SELLER_NAME = os.getenv("SELLER_NAME", "Your Name")
SELLER_COMPANY = os.getenv("SELLER_COMPANY", "AI Automation Consulting")
SERVICES = ("AI automation consulting: an AI Opportunity Map (what to automate first, hours saved, cost, build plan), "
            "a Reliability Audit of existing AI agents and n8n/Make/Zapier automations (where they fail or claim "
            "results they didn't deliver, what to fix first), ongoing advice, and building the automations after")

CATEGORIES = {"buyer", "not_a_buyer", "spam"}
NEEDS = {"advice", "build", "other_ai", "none"}
ROLES = {"owner", "manager", "intermediary", "unknown"}
TIMELINES = {"now", "this_quarter", "later", "unknown"}
GOOD_COUNTRIES = {"united states", "usa", "united kingdom", "gbr", "uk", "canada", "australia", "new zealand", "ireland",
                  "germany", "netherlands", "switzerland", "che", "france", "belgium", "denmark", "sweden", "norway",
                  "finland", "austria", "spain", "italy", "portugal", "poland", "luxembourg", "singapore", "uae",
                  "united arab emirates", "israel"}

CLASSIFY_SYSTEM = """You read requests from businesses, for an independent AI automation consultant who sells:
1) an AI Opportunity Map: assess a business, decide what to automate first, estimate hours saved and cost, plan the build;
2) a Reliability Audit: review an existing AI agent or n8n/Make/Zapier automation, find where it fails or claims
   results it didn't deliver, and fix it; 3) ongoing advice; and building AI agents and automations after that.

Return ONLY a JSON object:
{
 "category": "buyer" | "not_a_buyer" | "spam",
 "need": "advice" | "build" | "other_ai" | "none",
 "need_summary": "<one sentence, in your words, of what they want>",
 "author_role": "owner" | "manager" | "intermediary" | "unknown",
 "timeline": "now" | "this_quarter" | "later" | "unknown",
 "evidence": "<the exact words from the request that support your answer>"
}
category: buyer = a business paying for a project or service, of ANY kind: a website, SEO, design or marketing
project is still a buyer (with need "none"). not_a_buyer = hiring a staff member for a non-automation job
(customer service, social media), crowd or gig work (record videos, share links, simple tasks), commission-only
sales partners, or a vague "earn money together". spam = scams or link sharing.
need: advice = wants someone to assess, audit, review, advise or plan their AI/automation, or to diagnose and fix an
existing AI agent or automation. build = wants a new AI agent or automation built for running their own business.
other_ai = AI work that is not about running their business (lead magnets, content generators, an AI product to resell).
none = not AI or automation (websites, SEO, design, marketing, customer-service staff).
author_role: owner = founder, owner or executive writing about their own business. manager = an employee.
intermediary = an agency or reseller hiring for its own client. unknown = can't tell.
Use only what the request says."""


def validate(read: dict) -> str | None:
    for key, allowed in (("category", CATEGORIES), ("need", NEEDS), ("author_role", ROLES), ("timeline", TIMELINES)):
        if read.get(key) not in allowed:
            return f"{key} must be one of {sorted(allowed)}"
    return None


def context(lead: dict, company: dict | None) -> str:
    return f"Company: {lead['company'] or '(not given)'}\nContact: {lead['name']}, {lead['title'] or 'no title'}"


def lookup(tools, lead: dict) -> tuple[dict | None, str | None]:
    src = lead.get("source") or {}
    if src.get("client"):  # marketplace post: the client record came with it
        c = src["client"]
        return {"name": lead["company"] or "Marketplace client", "country": c.get("country", ""),
                "total_spent": c.get("total_spent", 0), "payment_verified": bool(c.get("payment_verified")),
                "budget": src.get("budget", ""), "matched_by": "marketplace_client_record"}, None
    try:
        found = tools.web_company_lookup(email=lead["email"], company=lead["company"])
    except LookupError as e:  # source down or rate-limited: unknown, not "doesn't exist"
        return None, f"Company lookup unavailable right now ({e}); check by hand."
    domain = lead["email"].split("@")[-1].lower()
    if not found:
        return None, f"Couldn't find '{lead['company'] or domain}' on the web (website or Wikidata)."
    if found["matched_by"] == "company_name" and domain in REAL_FREE_MAIL:
        return found, f"Writes from a free email address ({domain}); can't confirm they work at {found['name']}."
    if found["matched_by"] == "company_name":
        return found, f"Email domain {domain} isn't {found['name']}'s website."
    return found, None


def parse_budget(text: str) -> tuple[str, float | None]:
    """'$1,500 fixed' -> ('fixed', 1500); '22-29/hr' -> ('hourly', 29); 'not stated' -> ('unknown', None)."""
    t = (text or "").lower().replace(",", "")
    nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", t)]
    if "commission" in t:
        return "commission", 0.0
    if not nums:
        return "unknown", None
    if "/hr" in t or "hour" in t:
        return "hourly", max(nums)
    return "fixed", max(nums)


MAX_POINTS = {'need': 35, 'budget': 20, 'client record': 20, 'company': 20, 'region': 10, 'role': 15}


def score(company: dict, lead: dict, read: dict) -> tuple[int, list[dict]]:
    parts = []

    def add(criterion, points, reason):  # max lets the dashboard draw each bar to scale
        parts.append({"criterion": criterion, "points": points, "max": MAX_POINTS[criterion], "reason": reason})

    add("need", {"advice": 35, "build": 20, "other_ai": 8}.get(read["need"], 0),
        f"{read['need'].replace('_', ' ')}: {read.get('need_summary', '')}")
    kind, amount = parse_budget(company.get("budget", ""))
    if kind == "unknown":
        add("budget", 8, "not stated")
    elif (kind == "fixed" and amount >= 1000) or (kind == "hourly" and amount >= 40):
        add("budget", 20, company["budget"])
    elif (kind == "fixed" and amount >= 300) or (kind == "hourly" and amount >= 25):
        add("budget", 12, company["budget"])
    else:
        add("budget", 0, company.get("budget") or kind)
    if company["matched_by"] == "marketplace_client_record":
        spent, ok = company.get("total_spent") or 0, company.get("payment_verified")
        pts = 20 if ok and spent >= 5000 else 12 if ok and spent >= 500 else 6 if ok else 0
        add("client record", pts, f"${spent:,.0f} spent, payment {'verified' if ok else 'not verified'}")
    else:
        emp = company.get("employees")
        add("company", 20 if emp and emp >= 10 else 12, f"found via {company.get('source')}"
            + (f", {emp} employees" if emp else ""))
    country = (company.get("country") or "").lower()
    add("region", 10 if country in GOOD_COUNTRIES else 0, company.get("country") or "unknown")
    add("role", {"owner": 15, "manager": 8}.get(read["author_role"], 4), read["author_role"])
    return min(100, sum(p["points"] for p in parts)), parts


def band(points: int) -> str:
    return "hot" if points >= 70 else "warm" if points >= 45 else "cold"


def not_a_buyer(read: dict) -> str | None:
    return None if read["category"] == "buyer" else f"Not a buyer: {read['category'].replace('_', ' ')}."


def out_of_scope(read: dict) -> bool:
    return read["need"] == "none"
