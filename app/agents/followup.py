"""Follow-up agent: write and send the first reply to a lead.

The model writes one paragraph. Code writes everything a lead could act on: the greeting, the meeting
times, the signature, the subject. Before sending, a fact check rejects any number, price, name or claim that
isn't in the facts the model was given. One redraft with the problems listed; if it still fails,
nothing is sent and a human gets the draft.
"""
import json
import re

from .. import config, profiles
from ..llm import LLM, LLMError
from ..tools import Tools

AGENT = "followup"

SYSTEM = """You write the main paragraph of a reply to a sales enquiry, as {seller} from {company}.
{company} offers {services}.

Return ONLY a JSON object: {{"paragraph": "<one paragraph, 40 to 90 words>"}}

The greeting, the meeting times and the signature are added for you: write none of them.
Rules:
- Respond specifically to what they asked. Plain and warm, no marketing fluff.
- Use ONLY the facts you are given. Do not mention prices, discounts, other clients, case studies,
  results, statistics, guarantees, team size, or any number, name or date that is not in the facts."""

MODE_OFFER = "Goal: show you understood their need and that an intro call is the next step. Do not suggest times."
MODE_NURTURE = ("Goal: a polite, helpful reply. We are probably not the right fit right now (see the reasons). "
                "Do not offer a call. Say briefly what we do and invite them to get back in touch if their needs change.")
CALL_TO_ACTION = ("I have these times free for a 30-minute intro call:\n\n{times}\n\n"
                  "Just reply with the one that suits you, or suggest another time.")

ALWAYS_OK = {"i", "hi", "hello", "dear", "thanks", "thank", "best", "ai", "crm", "erp", "uk", "eu", "us",
             "monday", "tuesday", "wednesday", "thursday", "friday", "ok", "faq", "api", "pdf", "email",
             "automation"}
RISKY_PHRASES = ("case stud", "clients like", "our clients", "helped companies", "we have helped", "we've helped",
                 "guarantee", "discount", "free trial", "%", "$", "£", "€", "years of experience")


def _words(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z'\-]*", text)}


def unsupported(body: str, facts_text: str) -> list[str]:
    """Things in the draft that the facts don't support. Empty list = passes."""
    problems = []
    p = profiles.current()
    allowed_words = _words(facts_text) | ALWAYS_OK | _words(f"{p.SELLER_NAME} {p.SELLER_COMPANY}")
    allowed_numbers = set(re.findall(r"\d+", facts_text))
    for num in re.findall(r"\d+", body):
        if num not in allowed_numbers:
            problems.append(f"number '{num}' is not in the facts")
    low = body.lower()
    for p in RISKY_PHRASES:
        if p in low:
            problems.append(f"unsupported claim or price ('{p.strip()}')")
    # Capitalised words that don't start a sentence are names; they must come from the facts.
    for m in re.finditer(r"\b[A-Z][a-zA-Z'\-]*", body):
        before = body[:m.start()].rstrip(" \t\"'(*")
        if not before or before[-1] in ".!?:\n":
            continue  # sentence start
        word = m.group(0).lower()
        if word not in allowed_words and word.removesuffix("'s") not in allowed_words:
            problems.append(f"name '{m.group(0)}' is not in the facts")
    return sorted(set(problems))


def tidy(paragraph: str) -> str:
    """Code writes the greeting and sign-off, so remove any the model added anyway."""
    p = re.sub(r"^(hi|hello|dear)\b[^,\n]{0,40},\s*", "", paragraph.strip(), flags=re.I)
    p = re.sub(r"\s*(best( regards)?|kind regards|regards|thanks|cheers)[,.!]?\s*$", "", p, flags=re.I)
    return p[:1].upper() + p[1:]


def facts_for(lead: dict, research: dict) -> dict:
    read = research.get("read") or {}
    c = research.get("company") or {}
    facts = {"lead_first_name": lead["name"].split()[0], "lead_name": lead["name"], "lead_title": lead["title"],
             "lead_company": c.get("name") or lead["company"], "their_message": lead["message"],
             "what_they_want": read.get("need_summary", ""),
             "our_company": profiles.current().SELLER_COMPANY, "our_services": profiles.current().SERVICES}
    if research.get("outcome") == "scored" and research["band"] == "cold":
        facts["why_not_a_fit_now"] = [p["reason"] for p in research["breakdown"] if p["points"] == 0]
    return facts


def draft(llm: LLM, tools: Tools, facts: dict, offering: bool) -> tuple[str, list[str], list[str]]:
    """Returns (paragraph, first_draft_problems, final_problems)."""
    facts_text = json.dumps(facts, ensure_ascii=False)
    user = f"Facts:\n{facts_text}\n\n{MODE_OFFER if offering else MODE_NURTURE}"
    first_problems = None
    body = ""
    for attempt in (1, 2):
        try:
            p = profiles.current()
            system = SYSTEM.format(seller=p.SELLER_NAME, company=p.SELLER_COMPANY, services=p.SERVICES)
            res = tools.tracer.llm(AGENT, llm, f"write_reply#{attempt}", system, user)
            body = str(res.data.get("paragraph", "")).strip()
            body = tidy(body)
        except LLMError as e:
            body, problems = "", [str(e)]
        else:
            problems = unsupported(body, facts_text) if body else ["empty body"]
        tools.tracer.record(AGENT, "check", f"fact_check#{attempt}", {"body": body},
                            {"problems": problems}, ok=not problems)
        if first_problems is None:
            first_problems = problems
        if not problems:
            return body, first_problems, []
        user = (f"Facts:\n{facts_text}\n\n{MODE_OFFER if offering else MODE_NURTURE}\n\n"
                f"Your previous draft was rejected:\n- " + "\n- ".join(problems) +
                f"\n\nPrevious draft:\n{body}\n\nRewrite it without those problems.")
    return body, first_problems, problems


def signature() -> str:
    p = profiles.current()
    return f"\n\nBest,\n{p.SELLER_NAME}\n{p.SELLER_COMPANY}"


def subject_line() -> str:
    return f"Re: your enquiry to {profiles.current().SELLER_COMPANY}"


def times_block(slots: list[dict]) -> str:
    return "\n".join(f"  - {s['label']}" for s in slots)


def run(lead: dict, research: dict, llm: LLM, tools: Tools) -> dict:
    """Returns {outcome: 'sent'|'needs_human', ...} and the claims to verify."""
    offering = research["band"] in ("hot", "warm")
    slots = tools.calendar_free_slots(3) if offering else []
    if offering and not slots:
        return {"outcome": "needs_human", "reason": "No free calendar slots in the next two weeks.", "claims": []}
    facts = facts_for(lead, research)
    body, first_problems, problems = draft(llm, tools, facts, offering)
    if problems:
        return {"outcome": "needs_human", "reason": "Reply failed the fact check twice: " + "; ".join(problems),
                "draft": body, "first_draft_problems": first_problems, "claims": []}
    body = f"Hi {facts['lead_first_name']},\n\n{body}"
    if offering:
        body += "\n\n" + CALL_TO_ACTION.format(times=times_block(slots))
    body += signature()
    subject = subject_line()
    sent = tools.email_send(lead["email"], subject, body)
    stage = "contacted" if offering else "nurture"
    tools.crm_update(lead["email"], stage, note=f"Reply sent ({'offered 3 times' if offering else 'nurture'}).")
    return {"outcome": "sent", "offering": offering, "slots": slots, "message_id": sent["message_id"],
            "subject": subject, "body": body, "first_draft_problems": first_problems,
            "claims": [{"agent": AGENT, "kind": "email_sent",
                        "detail": {"message_id": sent["message_id"], "to": lead["email"], "subject": subject}},
                       {"agent": AGENT, "kind": "crm_updated", "detail": {"email": lead["email"], "stage": stage}}]}
