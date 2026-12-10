"""Research agent: look the lead up, score fit against the ideal customer profile.

Split of work, same rule as everywhere in this project: the model *reads* (what does this person
want, how soon, are they even a buyer?), code *decides* (points, band, when to stop). Company facts
come from a lookup tool, never from the model's memory. Which customer profile applies (and so which
lookup and which points) comes from app/profiles.
"""
from .. import profiles
from ..llm import LLM, LLMError
from ..tools import Tools
from ..trace import Tracer

AGENT = "research"


def read_message(llm: LLM, tracer: Tracer, lead: dict, company: dict | None, profile=None) -> dict:
    """Ask the model to classify the enquiry; one retry with the validation error, then give up."""
    profile = profile or profiles.current()
    user = f"{profile.context(lead, company)}\n\nMessage:\n{lead['message']}"
    problem = None
    for attempt in (1, 2):
        prompt = user if not problem else f"{user}\n\nYour previous answer was invalid: {problem}. Try again."
        try:
            read = tracer.llm(AGENT, llm, f"classify_enquiry#{attempt}", profile.CLASSIFY_SYSTEM, prompt).data
        except LLMError as e:
            problem = str(e)
            continue
        problem = profile.validate(read)
        if not problem:
            return read
    raise LLMError(f"model output still invalid after retry: {problem}")


def run(lead: dict, llm: LLM, tools: Tools, profile=None) -> dict:
    """Returns {outcome, company, read, score, band, breakdown, reason}.
    outcome: 'scored' | 'disqualified' | 'needs_human'."""
    profile = profile or profiles.current()
    tracer = tools.tracer
    company, stop = profile.lookup(tools, lead)  # code-visible reasons to ask a person

    try:
        read = read_message(llm, tracer, lead, company if not stop else None, profile)
    except LLMError as e:
        tracer.record(AGENT, "decision", "needs_human", output={"reason": str(e)})
        return {"outcome": "needs_human", "company": company, "reason": f"Couldn't classify the message: {e}"}

    why = profile.not_a_buyer(read)
    if why:
        # A job seeker at an unknown company is still a job seeker: no human needed to say no.
        tracer.record(AGENT, "decision", "disqualified", output={"reason": why, "evidence": read.get("evidence")})
        return {"outcome": "disqualified", "company": company, "read": read, "reason": why}

    if stop:
        tracer.record(AGENT, "decision", "needs_human", output={"reason": stop})
        return {"outcome": "needs_human", "company": company, "read": read, "reason": stop}

    points, breakdown = profile.score(company, lead, read)
    b = profile.band(points)
    if profile.out_of_scope(read) and b != "cold":
        # They asked for something we don't do; a great company doesn't make it a sales call.
        b = "cold"
        breakdown.append({"criterion": "need", "points": 0,
                          "reason": "asks for something we don't do: band capped at cold"})
    tracer.record(AGENT, "decision", f"scored_{b}", output={"score": points, "band": b, "breakdown": breakdown})
    return {"outcome": "scored", "company": company, "read": read, "score": points, "band": b,
            "breakdown": breakdown, "reason": f"Fit {points}/100 ({b})."}
