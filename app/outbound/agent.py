"""Outbound agent: research a real business from its own website, score it, draft a first email, and send it only
after a person approves.

No faked data, by construction:
- Every fact about a prospect is a quote. The model must copy the exact words from a page it was given; code
  checks each quote is really on that page and drops the ones that aren't (they're kept, marked, for review).
- The contact email must appear on their own website. No address is ever guessed (no first.last@ patterns).
- The draft may only use the checked facts and what's written in the offer. A fact check rejects any number,
  name or claim that isn't in either; one redraft, then it stops for a person.
- Nothing is sent without a person pressing Approve. Suppressed addresses and domains are never emailed.
"""
import json
import os
import re
import threading

from sqlalchemy import select

from .. import config
from ..agents.followup import ALWAYS_OK, _words, tidy
from ..db import Lead, Prospect, SessionLocal, Suppression
from ..llm import LLM, LLMError, get_llm
from ..tools import Tools
from ..trace import NullTracer
from . import offers, site

AGENT = "outbound"
DAILY_CAP = int(os.getenv("OUTBOUND_DAILY_CAP", "20"))

FACTS_SYSTEM = """You read pages from a business's own website, for a seller who offers: {offer}

List what the pages say about: {looking_for}.

Return ONLY a JSON object:
{{"business_type": "<a few words, e.g. 'family dental practice'>",
  "contact_name": "<the owner's or manager's name if a page names them as such, else empty>",
  "facts": [{{"fact": "<one short sentence in your words>", "quote": "<the exact words copied from the page>",
             "url": "<the page the quote is on>"}}]}}

Rules:
- Every fact needs a quote copied character for character from the page text you were given, 3 to 25 words.
  Facts without an exact quote will be thrown away, so never paraphrase inside "quote".
- Only what the pages say. No guesses about size, revenue, software they use or problems they have.
- 2 to 6 facts. Fewer is fine if the pages say little."""

DRAFT_SYSTEM = """You write the main paragraph of a short first email from {seller} to a business that has never
heard of them. What {seller} offers (you may use any of this, word for word or shorter):
{about_us}

Return ONLY a JSON object: {{"paragraph": "<40 to 90 words>"}}

The greeting, the sign-off and an opt-out line are added for you: write none of them.
Rules:
- Start with "I saw on your website that..." and one specific thing from their website text, so it's clear this
  isn't a mass email. Say only what that text says; don't add reasons or problems they didn't mention.
- Then one or two sentences, in the first person ("I build..."), on what could help them, from the offer above.
  If you mention a result from the offer, keep its context, e.g. "In testing, one of them answered website
  enquiries in about 6 seconds." or "It cut reporting effort by 90% for a 3,000-employee company in Qatar."
  Never present a result as something it will do for them. End with a low-pressure question
  (e.g. whether a short call would be useful). No hype, no flattery, no exclamation marks.
- Use ONLY the facts about them and the offer text. No other numbers, names, clients, prices or promises."""

OPENER_SYSTEM = """You write the first lines of a short email to a business that has never heard of the sender.

Return ONLY a JSON object: {{"opening": "<one sentence, 12 to 35 words>"}}

Rules:
- Exactly one sentence. Start with "Your site says" and then one or two specific things from their website text
  below, staying close to their own words but written as a normal English sentence about them
  (e.g. "Your site says Acme has over 900 staff and runs its own accommodation camps.").
  Write about them as "you" or by name, never "we" or "our".
- Prefer how many staff they have, staff housing or camps, vehicles, and sites. Copy any number exactly as written.
- Nothing else: no second sentence, no comment on how hard or challenging anything is, nothing about the sender.
- No other numbers, names, problems, guesses or praise. No hype, no exclamation marks."""

RISKY = ("guarantee", "discount", "free trial", "case stud", "our clients", "we've helped", "we have helped", "$",
         "£", "€", "!")


# ---- checks -----------------------------------------------------------------------------------

NUMBER_WORDS = ("one two three four five six seven eight nine ten eleven twelve fifteen twenty thirty forty fifty "
                "hundred hundreds thousand thousands dozen dozens several multiple").split()


def _numbers(text: str) -> list[str]:
    """Digits and number words ('three', 'several'): a summary may not count more than its quote does."""
    low = text.lower()
    return re.findall(r"\d+", low) + [w for w in re.findall(r"[a-z]+", low) if w in NUMBER_WORDS]


def _tok(w: str) -> str:
    return site.norm(w).strip(".,:;!?()[]\"'|")


def _same_words_nearby(quote: str, pages: list[dict]) -> tuple[str, str] | None:
    """A short quote whose words are all on the page side by side, only in another order: websites often lay
    out "9,500" above "AVERAGE MANPOWER" and the model writes "AVERAGE MANPOWER: 9,500". Returns the page's own
    text for that spot (url, text), which is what gets stored; the model's wording never is."""
    want = [t for t in (_tok(w) for w in quote.split()) if t]
    if not 3 <= len(want) <= 12:
        return None
    for pg in pages:
        raw = pg["text"].split()
        toks = [_tok(w) for w in raw]
        for i in range(len(toks)):
            window = toks[i:i + len(want) + 2]  # the same words, allowing two in between at most
            if want[0] not in window and toks[i] not in want:
                continue
            left = list(want)
            used = []
            for j, t in enumerate(window):
                if t in left:
                    left.remove(t)
                    used.append(i + j)
            if not left:
                return pg["url"], " ".join(raw[min(used):max(used) + 1])
    return None


def check_quotes(raw_facts, pages: list[dict]) -> tuple[list[dict], list[dict]]:
    """Keep a fact only if its quote is really on the page it names (or, failing that, any page read)."""
    by_url = {p["url"]: site.norm(p["text"]) for p in pages}
    every = " ".join(by_url.values())
    kept, dropped = [], []
    for f in raw_facts if isinstance(raw_facts, list) else []:
        if not isinstance(f, dict):
            continue
        quote, fact, url = str(f.get("quote", "")).strip(), str(f.get("fact", "")).strip(), str(f.get("url", ""))
        q = site.norm(quote)
        words = len(q.split())
        if not fact or words < 2 or words > 40:
            dropped.append({**f, "why": "quote missing or wrong length"})
            continue
        extra = [n for n in _numbers(fact) if n not in _numbers(quote)]
        if extra:  # the summary says more than the words it came from
            dropped.append({**f, "why": f"summary has {', '.join(extra)}, which the quote doesn't"})
            continue
        if q in by_url.get(url, ""):
            kept.append({"fact": fact, "quote": quote, "url": url})
        elif q in every:  # right words, wrong page named: take the page it's actually on
            real = next(u for u, t in by_url.items() if q in t)
            kept.append({"fact": fact, "quote": quote, "url": real})
        elif (near := _same_words_nearby(quote, pages)) and not [n for n in _numbers(fact) if n not in _numbers(near[1])]:
            kept.append({"fact": fact, "quote": near[1], "url": near[0]})
        else:
            dropped.append({**f, "why": "quote not found on the page"})
    return kept, dropped


def unsupported(body: str, allowed_text: str, seller: str) -> list[str]:
    """Anything in the draft that neither the checked facts nor the offer says. Empty = passes."""
    problems = []
    allowed_words = _words(allowed_text) | ALWAYS_OK | _words(seller)
    allowed_nums = set(re.findall(r"\d+", allowed_text))
    for n in re.findall(r"\d+", body):
        if n not in allowed_nums:
            problems.append(f"number '{n}' is not in the facts")
    low, allowed_low = body.lower(), allowed_text.lower()
    for p in RISKY:
        if p in low and p not in allowed_low:
            problems.append(f"unsupported claim ('{p}')")
    for m in re.finditer(r"\b[A-Z][a-zA-Z'\-]*", body):
        before = body[:m.start()].rstrip(" \t\"'(*")
        if not before or before[-1] in ".!?:\n":
            continue
        w = m.group(0).lower()
        if w not in allowed_words and w.removesuffix("'s") not in allowed_words:
            problems.append(f"name '{m.group(0)}' is not in the facts")
    return sorted(set(problems))


STOP = set("the a an and or of for to in on at by with from that this their your you they our we is are has have "
           "been be as it its can also all any more most very well various range many different number "
           "variety wide including include offer offers provide provides".split())


def _stem(w: str) -> str:
    """undertakes / undertaking / undertake -> undertak; largest -> larg. Rough, but the same for both sides."""
    for end in ("ing", "est", "es", "ed", "s", "e"):
        if w.endswith(end) and len(w) - len(end) >= 4:
            return w[: -len(end)]
    return w


def _content(text: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in STOP}


def opener_unsupported(body: str, facts: list[dict], name: str) -> list[str]:
    """The opening sentence ('I saw on your website that...' or 'Your site says...') must be built mostly from
    their own words."""
    m = re.match(r"\s*(?:I saw on (?:your|their) website that|Your (?:web)?site (?:says|mentions)(?: that)?) "
                 r"(.+?[.!?])(?:\s|$)", body, re.S)
    if not m:
        return ["doesn't open with 'I saw on your website that...' or 'Your site says...'"]
    said = _content(m.group(1)) - _content(name) - {"website", "offer", "provide", "service"}
    # It may name one or two things from the site, so it is measured against the best quote or pair of quotes.
    quotes = [_content(f["quote"]) for f in facts]
    pairs = [a | b for i, a in enumerate(quotes) for b in quotes[i:]]
    best = max((len(said & q) / max(1, len(said)) for q in pairs), default=0)
    if said and best < 0.6:
        missing = sorted(said - set().union(*(_content(f["quote"]) for f in facts)))
        return [f"opening says things their website doesn't ({', '.join(missing[:5])})"]
    return []


def is_suppressed(email: str, website_domain: str = "") -> bool:
    """Blocked by address, by the email's domain, or by the business's website domain."""
    email = email.lower()
    values = {email, email.split("@")[-1], website_domain.lower().removeprefix("www.")} - {""}
    with SessionLocal() as s:
        return s.scalar(select(Suppression).where(Suppression.value.in_(values))) is not None


def suppress(value: str, reason: str):
    value = value.strip().lower()
    with SessionLocal() as s:
        if not s.scalar(select(Suppression).where(Suppression.value == value)):
            s.add(Suppression(value=value, reason=reason))
            s.commit()


# ---- steps ------------------------------------------------------------------------------------

def add_prospects(offer_key: str, found: list[dict]) -> list[int]:
    """Store new businesses; one already stored for this offer (same domain) is skipped."""
    ids = []
    with SessionLocal() as s:
        for p in found:
            if s.scalar(select(Prospect).where(Prospect.domain == p["domain"], Prospect.offer == offer_key)):
                continue
            row = Prospect(offer=offer_key, **p)
            if is_suppressed(p["domain"]):
                row.status, row.status_reason = "suppressed", "On the do-not-contact list."
            s.add(row)
            s.flush()
            ids.append(row.id)
        s.commit()
    return ids


def _update(pid: int, **fields):
    with SessionLocal() as s:
        row = s.get(Prospect, pid)
        for k, v in fields.items():
            setattr(row, k, v)
        s.commit()


# One at a time: a local model given several sites at once times out on all of them.
_ONE_AT_A_TIME = threading.Lock()


def research(pid: int, llm: LLM | None = None, reader=site.read_site) -> str:
    """Read their site, keep only quoted facts, score, and draft an email. Returns the new status."""
    with _ONE_AT_A_TIME:
        return _research(pid, llm, reader)


def _research(pid: int, llm: LLM | None, reader) -> str:
    llm = llm or get_llm()
    tracer = NullTracer()
    with SessionLocal() as s:
        p = s.get(Prospect, pid)
        offer = offers.get(p.offer)
        pdict = {"name": p.name, "website": p.website, "domain": p.domain, "country": p.country}
    _update(pid, status="researching", status_reason="", draft={}, facts=[], dropped=[])  # a re-read starts clean

    got = reader(pdict["website"])
    if not got["pages"]:
        _update(pid, status="unreadable", status_reason=got["error"] or "Couldn't read their website.")
        return "unreadable"
    # A local 7B model handles about 12,000 characters well; share it across the pages, home page first.
    share = max(2000, 12000 // len(got["pages"]))
    got["pages"] = [{**pg, "text": pg["text"][:share]} for pg in got["pages"]]
    pages_text = "\n\n".join(f"PAGE {pg['url']}\n{pg['text']}" for pg in got["pages"])
    try:
        out = tracer.llm(AGENT, llm, "read_site", FACTS_SYSTEM.format(offer=offer.label,
                                                                       looking_for=offer.looking_for),
                         f"Business: {pdict['name']} ({pdict['website']})\n\n{pages_text}").data
    except LLMError as e:
        _update(pid, status="unreadable", status_reason=f"Couldn't read the pages: {e}")
        return "unreadable"
    facts, dropped = check_quotes(out.get("facts"), got["pages"])
    contact = str(out.get("contact_name") or "").strip()
    if contact and site.norm(contact) not in site.norm(pages_text):
        contact = ""  # a name the pages don't contain is not used
    email = got["emails"][0] if got["emails"] else None
    pdict["email"] = email["email"] if email else ""
    points, breakdown = offers.score(offer, pdict, facts)
    band = offers.band(points)
    common = dict(facts=facts, dropped=dropped, score=points, band=band, breakdown=breakdown,
                  email=pdict["email"], email_url=email["url"] if email else "",
                  category=p.category if p.category != "from list" else str(out.get("business_type") or "")[:120])
    if not email:
        _update(pid, status="no_contact", status_reason="No email address published on their website; "
                "find a contact by hand (nothing is guessed).", **common)
        return "no_contact"
    if is_suppressed(email["email"], p.domain):
        _update(pid, status="suppressed", status_reason="On the do-not-contact list.", **common)
        return "suppressed"
    if not facts:
        _update(pid, status="not_a_fit", status_reason="Nothing specific could be confirmed from their site "
                f"({len(dropped)} quotes didn't match the pages), so there's nothing honest to write.", **common)
        return "not_a_fit"
    proof = [b for b in breakdown if b["criterion"] in offer.evidence and b["points"] > 0]
    if offer.evidence and not proof:
        _update(pid, status="not_a_fit", status_reason="Nothing on their site shows they need this ("
                + "; ".join(b["reason"] for b in breakdown if b["criterion"] in offer.evidence) + ").", **common)
        return "not_a_fit"
    if band == "cold":
        _update(pid, status="not_a_fit", status_reason=f"Fit {points}/100: not worth a cold email.", **common)
        return "not_a_fit"

    draft = write_draft(offer, pdict["name"], contact, facts, llm, tracer)
    status = "draft_ready" if not draft["problems"] else "needs_review"
    _update(pid, status=status, draft=draft, **common,
            status_reason="Draft ready: check it and approve to send." if status == "draft_ready"
            else "Draft failed the fact check twice: " + "; ".join(draft["problems"]))
    return status


def write_draft(offer, name: str, contact: str, facts: list[dict], llm: LLM, tracer=None) -> dict:
    tracer = tracer or NullTracer()
    seller = offers.SELLER_NAME
    # Only their own words go to the writer: a summary can stretch a quote, the quote can't.
    facts_text = json.dumps({"business": name, "from_their_website": [f["quote"] for f in facts]},
                            ensure_ascii=False)
    fixed = bool(offer.proof)  # the model writes only the opening; our claims are added word for word below
    allowed = f"{facts_text}\n{name}" if fixed else f"{facts_text}\n{offer.about_us}\n{name}"
    system = OPENER_SYSTEM if fixed else DRAFT_SYSTEM.format(seller=seller, about_us=offer.about_us)
    key = "opening" if fixed else "paragraph"
    user = f"Facts about them:\n{facts_text}"
    first, body, problems = None, "", []
    for attempt in (1, 2):
        try:
            body = tidy(str(tracer.llm(AGENT, llm, f"write_email#{attempt}", system, user).data.get(key, "")))
            problems = unsupported(body, allowed, seller) if body else ["empty draft"]
            for phrase, context in offer.results_need.items():
                if phrase in body and not any(c in body.lower() for c in context):
                    problems.append(f"'{phrase}' needs its context ({' or '.join(context)}): it isn't a promise to them")
            problems += opener_unsupported(body, facts, name)
            if fixed:
                problems += opening_shape(body, " ".join(f["quote"] for f in facts))
        except LLMError as e:
            body, problems = "", [str(e)]
        first = problems if first is None else first
        if not problems:
            break
        user = (f"Facts about them:\n{facts_text}\n\nYour previous draft was rejected:\n- " + "\n- ".join(problems)
                + f"\n\nPrevious draft:\n{body}\n\nRewrite it without those problems.")
    short = short_name(name)
    greeting = f"Hi {contact.split()[0]}," if contact else f"Hi {short} team,"
    middle = f"{body}\n\n{offer.proof}\n\n{offer.close}" if fixed else body
    full = f"{greeting}\n\n{middle}\n\n{sign_off(seller)}" if body else ""
    return {"subject": offer.subject.format(name=short, topic=subject_topic(facts)), "body": full,
            "paragraph": body, "problems": problems, "first_draft_problems": first, "contact_name": contact}


def opening_shape(opening: str, quotes: str = "") -> list[str]:
    """With fixed proof, the opening is one checked sentence about them: no second sentence for guesses to hide in.
    A word like 'challenging' is fine when it is their own word."""
    problems, quotes = [], quotes.lower()
    if len(re.findall(r"[.!?](?:\s|$)", opening.strip())) > 1:
        problems.append("the opening must be one sentence")
    if re.search(r"\b(?:we|our|us)\b", opening, re.I):
        problems.append("the opening speaks as them ('we', 'our'): write about them")
    if any(w in opening.lower() and w not in quotes for w in ("challeng", "must be", "difficult", "struggl", "hard to")):
        problems.append("the opening guesses at a problem they didn't mention")
    return problems


_SUFFIX = re.compile(r"[\s,]+(?:W\.?L\.?L\.?|L\.?L\.?C\.?|Co\.?(?:\s+Ltd\.?)?|Ltd\.?|Company|Est\.?|S\.?P\.?C\.?)\s*$",
                     re.I)


def short_name(name: str) -> str:
    """'Acme Chemicals (Doha, Qatar)' -> 'Acme Chemicals'; 'Northwind Construction Co Ltd' -> 'Northwind Construction'."""
    out = re.sub(r"\s*\([^)]*\)", "", name)
    out = re.sub(r"[\u0600-\u06FF]+", "", out).strip()  # an Arabic name after the English one
    while (cut := _SUFFIX.sub("", out)) != out and cut:
        out = cut.strip()
    return out or name


def subject_topic(facts: list[dict]) -> str:
    """Name what their own site talks about: camps first, then vehicles, else staff records."""
    text = " ".join(f.get("quote", "") for f in facts).lower()
    if offers.STAFF_HOUSING_RE.search(text):
        return "Staff and camp records"
    if re.search(r"\b(?:fleet|vehicles?|trucks?|trailers?|drivers?)\b", text):
        return "Driver and fleet records"
    return "Staff records"


def sign_off(seller: str) -> str:
    lines = ["Best,", seller]
    if offers.SENDER_ADDRESS:
        lines.append(offers.SENDER_ADDRESS)
    lines.append("\nIf this isn't relevant, just reply \"no\" and I won't email again.")
    return "\n".join(lines)


class NotAllowed(Exception):
    pass


def sent_today() -> int:
    day = config.now().date()
    with SessionLocal() as s:
        rows = s.scalars(select(Lead).where(Lead.source == "outbound")).all()
        return sum(1 for r in rows if config.as_utc(r.created_at).date() == day)


def approve_and_send(pid: int, subject: str | None = None, body: str | None = None,
                     faults: set[str] | None = None) -> int:
    """A person approved the draft (maybe edited). Send it, then hand the thread to the normal agents: the
    chaser follows up if they don't answer, and a reply goes to a person (no times were offered)."""
    from .. import orchestrator  # here: the orchestrator imports agents that import this package's neighbours
    with SessionLocal() as s:
        p = s.get(Prospect, pid)
        if p.status not in ("draft_ready", "needs_review"):
            raise NotAllowed(f"Prospect is '{p.status}'; only a drafted email can be sent.")
        if not p.email:
            raise NotAllowed("No published email address.")
        if is_suppressed(p.email, p.domain):
            raise NotAllowed("On the do-not-contact list.")
        if config.EMAIL_BACKEND == "gmail" and os.getenv("OUTBOUND_REAL_SEND") != "1":
            raise NotAllowed("Real sending is off. Set OUTBOUND_REAL_SEND=1 to send approved emails from Gmail.")
        if sent_today() >= DAILY_CAP:
            raise NotAllowed(f"Daily limit of {DAILY_CAP} outbound emails reached (OUTBOUND_DAILY_CAP).")
        subject = (subject or p.draft.get("subject") or "").strip()
        body = (body or p.draft.get("body") or "").strip()
        if not subject or not body:
            raise NotAllowed("Subject and body are required.")
        if not offers.SELLER_NAME or offers.SELLER_NAME not in body:
            raise NotAllowed("The email must be signed with your name: set SELLER_NAME and keep it in the sign-off.")
        lead = Lead(source="outbound", name=p.draft.get("contact_name") or p.name, email=p.email,
                    company=p.name, title="", message=f"(outbound) {p.category} found via {p.source}: {p.website}",
                    memory={"prospect_id": p.id, "outbound": True, "website_domain": p.domain})
        s.add(lead)
        s.flush()
        p.lead_id = lead.id
        s.commit()
        lead_id, email, name = lead.id, p.email, p.name
    if config.EMAIL_BACKEND == "gmail":
        from .. import real_backends
        real_backends.ALLOWED.add(email)  # approved by a person, this one address only

    result = {}

    def run(run_id, tracer, faults):
        tools = Tools(tracer, faults, agent=AGENT)
        tracer.record(AGENT, "decision", "approved_by_person", output={"to": email, "subject": subject})
        tools.crm_upsert_contact(email, name, "", name)
        sent = tools.email_send(email, subject, body)
        tools.crm_update(email, "contacted", note="Outbound first email sent (approved by a person).")
        claims = [{"agent": AGENT, "kind": "email_sent",
                   "detail": {"message_id": sent["message_id"], "to": email, "subject": "outbound first email"}},
                  {"agent": AGENT, "kind": "crm_updated", "detail": {"email": email, "stage": "contacted"}}]
        failed = orchestrator._checked(run_id, lead_id, claims, tools)
        if failed:
            orchestrator._stop_for_human(lead_id, tracer, orchestrator._caught(failed[0]))
            result["status"] = "failed"
            return "stopped"
        now = config.now().isoformat()
        orchestrator._update_lead(lead_id, status="awaiting_reply",
                                  status_reason="Outbound email sent; follow-ups go out if they don't reply.",
                                  memory={"followup": {"outcome": "sent", "message_id": sent["message_id"],
                                                       "body": body}, "last_contact_at": now, "follow_ups": 0,
                                          "offered_slots": []})
        result["status"] = "sent"
        return "ok"

    orchestrator._execute(lead_id, "outbound", run, faults)
    _update(pid, status="sent" if result.get("status") == "sent" else "needs_review",
            status_reason="Sent; the lead is in the pipeline." if result.get("status") == "sent"
            else "Send couldn't be confirmed; see the lead.",
            draft={**(p.draft or {}), "sent_subject": subject, "sent_body": body})
    return lead_id
