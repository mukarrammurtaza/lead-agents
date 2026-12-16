"""Outbound: facts must be real quotes, emails must be published, nothing goes out without approval."""
import pytest
from sqlalchemy import select

from app import orchestrator
from app.db import Claim, Lead, Prospect, SessionLocal
from app.llm import FakeLLM
from app.outbound import agent, discover, offers, site


@pytest.fixture(autouse=True)
def seller(monkeypatch):
    monkeypatch.setattr(offers, "SELLER_NAME", "Sam Seller")

HOME = ("Brightsmile Dental is a family dental practice in Leeds. Book an appointment online or call us. "
        "Our team of 12 staff has cared for local families since 2009. Email us at hello@brightsmile.example")
ABOUT = "Dr Amara Lewis, principal dentist, opened the practice. We offer check-ups, hygiene and Invisalign."


def fake_site(emails=("hello@brightsmile.example",)):
    def reader(url):
        return {"pages": [{"url": "https://brightsmile.example/", "text": HOME},
                          {"url": "https://brightsmile.example/about", "text": ABOUT}],
                "emails": [{"email": e, "url": "https://brightsmile.example/"} for e in emails], "error": None}
    return reader


GOOD_FACTS = {"business_type": "family dental practice", "contact_name": "Amara Lewis", "facts": [
    {"fact": "They take bookings online.", "quote": "Book an appointment online or call us",
     "url": "https://brightsmile.example/"},
    {"fact": "Small team.", "quote": "Our team of 12 staff", "url": "https://brightsmile.example/"},
    {"fact": "They see 400 patients a week.", "quote": "we see 400 patients every week",  # not on the site
     "url": "https://brightsmile.example/"}]}

GOOD_PARAGRAPH = ("I saw on your website that patients can book an appointment online or call. I build AI "
                  "automations for small businesses; in testing, one answered website enquiries in about 6 seconds "
                  "and booked the call. Would a short call be useful?")


def llm(facts=GOOD_FACTS, paragraphs=(GOOD_PARAGRAPH,)):
    paras = list(paragraphs)

    def respond(system, user):
        if "List what the pages say" in system:
            return facts
        if "first email" in system:
            return {"paragraph": paras.pop(0) if len(paras) > 1 else paras[0]}
        if "Your site says" in system:  # offers with fixed proof: the model writes only the opening
            return {"opening": paras.pop(0) if len(paras) > 1 else paras[0]}
        raise AssertionError("unexpected prompt")
    return FakeLLM(respond)


def new_prospect(offer="consulting", **kw):
    found = [{"name": "Brightsmile Dental", "website": "https://brightsmile.example/", "domain": "brightsmile.example",
              "category": "amenity=dentist", "city": "Leeds", "country": "United Kingdom", "source": "openstreetmap",
              "source_url": "https://www.openstreetmap.org/node/1", **kw}]
    return agent.add_prospects(offer, found)[0]


def get(pid):
    with SessionLocal() as s:
        return s.get(Prospect, pid)


# ---- the no-faked-data rules ------------------------------------------------------------------

def test_a_fact_is_kept_only_if_its_quote_is_on_the_page(mailbox):
    pid = new_prospect()
    assert agent.research(pid, llm(), reader=fake_site()) == "draft_ready"
    p = get(pid)
    assert [f["quote"] for f in p.facts] == ["Book an appointment online or call us", "Our team of 12 staff"]
    assert [d["quote"] for d in p.dropped] == ["we see 400 patients every week"]
    pages = site.norm(HOME + " " + ABOUT)
    assert all(site.norm(f["quote"]) in pages for f in p.facts)


def test_quote_on_another_page_is_moved_to_the_right_page():
    pages = [{"url": "a", "text": "Nothing here."}, {"url": "b", "text": "We run three clinics in Leeds."}]
    kept, dropped = agent.check_quotes([{"fact": "Three clinics", "quote": "We run three clinics", "url": "a"}], pages)
    assert kept == [{"fact": "Three clinics", "quote": "We run three clinics", "url": "b"}] and not dropped


def test_a_summary_that_adds_a_number_is_dropped_even_if_the_quote_is_real():
    # On a real site: a list of names, summarised as "7 staff including a head dentist".
    pages = [{"url": "a", "text": "Meet The Team Ana Lopez Ben Carter Cleo Dunn"}]
    kept, dropped = agent.check_quotes([{"fact": "A team of 7 staff", "quote": "Meet The Team Ana Lopez",
                                          "url": "a"}], pages)
    assert not kept and "7" in dropped[0]["why"]


def test_the_email_writer_sees_only_their_words_not_the_summaries(mailbox):
    model = llm()
    pid = new_prospect()
    agent.research(pid, model, reader=fake_site())
    writer_prompt = next(u for s, u in model.calls if "first email" in s)
    assert "Book an appointment online or call us" in writer_prompt and "They take bookings online." not in writer_prompt


def test_no_published_email_means_no_draft_and_nothing_guessed(mailbox):
    pid = new_prospect()
    assert agent.research(pid, llm(), reader=fake_site(emails=())) == "no_contact"
    p = get(pid)
    assert p.email == "" and p.draft == {} and "nothing is guessed" in p.status_reason


def test_contact_name_the_pages_dont_contain_is_not_used(mailbox):
    facts = {**GOOD_FACTS, "contact_name": "Dr Jonathan Price"}
    pid = new_prospect()
    agent.research(pid, llm(facts=facts), reader=fake_site())
    assert get(pid).draft["body"].startswith("Hi Brightsmile Dental team,")


def test_real_contact_name_is_used(mailbox):
    pid = new_prospect()
    agent.research(pid, llm(), reader=fake_site())
    assert get(pid).draft["body"].startswith("Hi Amara,")


def test_draft_with_invented_numbers_or_clients_is_redrafted_then_held(mailbox):
    bad = "We helped 40 dentists like Smile Co cut no-shows by half. Want the same?"
    model = llm(paragraphs=(bad, bad))
    pid = new_prospect()
    assert agent.research(pid, model, reader=fake_site()) == "needs_review"
    p = get(pid)
    assert any("40" in x for x in p.draft["problems"]) and any("Smile" in x for x in p.draft["problems"])
    assert sum(1 for s, _ in model.calls if "first email" in s) == 2
    assert mailbox.messages == []


def test_offer_facts_may_be_used(mailbox):
    # "6 seconds" and "OpenAI" come from the offer text, so they pass; numbers from nowhere don't.
    allowed = f"{offers.CONSULTING.about_us}\nBrightsmile Dental"
    assert agent.unsupported("One answers enquiries in about 6 seconds, on OpenAI or Claude.", allowed, "Sam") == []
    assert agent.unsupported("It saves 20 hours a week.", allowed, "Sam") == ["number '20' is not in the facts"]


# ---- approval and sending ---------------------------------------------------------------------

def test_nothing_is_sent_until_approved_then_the_send_is_checked(mailbox):
    pid = new_prospect()
    agent.research(pid, llm(), reader=fake_site())
    assert mailbox.messages == [] and get(pid).status == "draft_ready"
    lead_id = agent.approve_and_send(pid)
    assert len(mailbox.messages) == 1 and mailbox.messages[0]["To"] == "hello@brightsmile.example"
    body = mailbox.messages[0].get_body(("plain",)).get_content()
    assert "won't email again" in body
    with SessionLocal() as s:
        lead = s.get(Lead, lead_id)
        claims = s.scalars(select(Claim).where(Claim.lead_id == lead_id)).all()
    assert lead.status == "awaiting_reply" and lead.source == "outbound"
    assert {c.kind for c in claims} == {"email_sent", "crm_updated"} and all(c.verified for c in claims)
    assert get(pid).status == "sent"


def test_a_person_can_edit_the_draft_before_sending(mailbox):
    pid = new_prospect()
    agent.research(pid, llm(), reader=fake_site())
    agent.approve_and_send(pid, "Quick question", "Hi Amara,\n\nMy own words.\n\nSam Seller")
    msg = mailbox.messages[0]
    assert msg["Subject"] == "Quick question" and "My own words." in msg.get_body(("plain",)).get_content()


def test_send_that_never_happened_is_caught(mailbox):
    pid = new_prospect()
    agent.research(pid, llm(), reader=fake_site())
    lead_id = agent.approve_and_send(pid, faults={"email_drop"})
    with SessionLocal() as s:
        assert s.get(Lead, lead_id).status == "needs_human"
    assert mailbox.messages == [] and get(pid).status == "needs_review"


def test_cannot_send_twice_or_without_a_draft(mailbox):
    import pytest
    pid = new_prospect()
    with pytest.raises(agent.NotAllowed):
        agent.approve_and_send(pid)  # not researched yet
    agent.research(pid, llm(), reader=fake_site())
    agent.approve_and_send(pid)
    with pytest.raises(agent.NotAllowed):
        agent.approve_and_send(pid)
    assert len(mailbox.messages) == 1


def test_daily_cap(mailbox, monkeypatch):
    import pytest
    monkeypatch.setattr(agent, "DAILY_CAP", 1)
    a, b = new_prospect(), new_prospect(domain="other.example", name="Other")
    for pid in (a, b):
        agent.research(pid, llm(), reader=fake_site())
    agent.approve_and_send(a)
    with pytest.raises(agent.NotAllowed, match="Daily limit"):
        agent.approve_and_send(b)


# ---- opting out ----------------------------------------------------------------------------------

def test_no_means_never_again(mailbox, monkeypatch):
    pid = new_prospect()
    agent.research(pid, llm(), reader=fake_site())
    lead_id = agent.approve_and_send(pid)
    orchestrator.simulate_reply(lead_id, "No thanks.")
    orchestrator.process_reply(lead_id, llm())
    with SessionLocal() as s:
        assert s.get(Lead, lead_id).status == "closed"
    # "Take us off your list" blocks the business (its website domain), not just the one inbox ...
    assert agent.is_suppressed("hello@brightsmile.example") and agent.is_suppressed("info@brightsmile.example")
    # ... but never a whole shared mail service: another business on the same webmail is still fine.
    assert not agent.is_suppressed("someone@hotmail.example", "otherbusiness.example")
    monkeypatch.setenv("CLOCK_NOW", "2027-01-20T09:00:00+00:00")
    assert orchestrator.run_due_follow_ups() == []  # closed: no follow-up
    again = agent.add_prospects("flowsense", [{"name": "Brightsmile", "website": "https://brightsmile.example/",
                                               "domain": "brightsmile.example", "category": "", "city": "",
                                               "country": "", "source": "list",
                                               "source_url": "https://brightsmile.example/"}])
    assert get(again[0]).status == "suppressed"


def test_quiet_outbound_lead_gets_follow_ups(mailbox, monkeypatch):
    pid = new_prospect()
    agent.research(pid, llm(), reader=fake_site())
    lead_id = agent.approve_and_send(pid)
    monkeypatch.setenv("CLOCK_NOW", "2027-01-13T09:00:00+00:00")
    assert orchestrator.run_due_follow_ups() == [lead_id]
    assert mailbox.messages[-1]["In-Reply-To"] == mailbox.messages[0]["Message-ID"]


# ---- discovery and reading ----------------------------------------------------------------------

def test_openstreetmap_results_need_a_website_and_keep_their_source(monkeypatch):
    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"elements": [
                {"type": "node", "id": 7, "tags": {"name": "Leeds Smile", "website": "leedssmile.example"}},
                {"type": "way", "id": 8, "tags": {"name": "No Site Dental"}},
                {"type": "node", "id": 9, "tags": {"name": "Leeds Smile Branch 2",
                                                   "contact:website": "https://www.leedssmile.example/b2"}}]}
    monkeypatch.setattr(discover.httpx, "post", lambda *a, **kw: R())
    out = discover.from_openstreetmap([("amenity", "dentist")], "Leeds")
    assert [o["name"] for o in out] == ["Leeds Smile"]  # no website dropped, second branch same domain
    assert out[0]["source_url"] == "https://www.openstreetmap.org/node/7"


def test_website_list():
    out = discover.from_websites(["Acme Builders | acme-builders.example", "https://acme-builders.example/x",
                                  "gulfcamps.example", "", "not a url"])
    assert [(o["name"], o["domain"]) for o in out] == [("Acme Builders", "acme-builders.example"),
                                                       ("Gulfcamps", "gulfcamps.example")]


def test_published_emails_skip_junk_and_prefer_their_domain():
    page = ('<a href="mailto:info@acme.example">x</a> office.acme@gmail.com '
            'logo@2x.png sentry@sentry.io u003einfo@x.example')
    assert site.published_emails(page, "acme.example") == ["info@acme.example", "office.acme@gmail.com"]


def test_staff_number_only_from_quotes():
    assert offers.staff_count("a workforce of over 2,500 employees across Qatar") == 2500
    assert offers.staff_count("We have 3k workers") == 3000
    assert offers.staff_count("founded in 1998") is None
    facts = [{"quote": "over 2,500 employees"}, {"quote": "staff accommodation for all workers"},
             {"quote": "a fleet of 300 vehicles"}]
    points, parts = offers.score(offers.FLOWSENSE, {"email": "hr@x.example", "country": "Qatar"}, facts)
    assert offers.band(points) == "hot" and next(p for p in parts if p["criterion"] == "size")["points"] == 30


def test_a_tested_result_must_say_in_testing(mailbox):
    claim = ("I saw on your website that you book appointments online. I build AI automations; one answers website "
             "enquiries in about 6 seconds. Would a short call help?")
    pid = new_prospect()
    assert agent.research(pid, llm(paragraphs=(claim, claim)), reader=fake_site()) == "needs_review"
    assert any("in testing" in x for x in get(pid).draft["problems"])


def test_an_opening_their_site_doesnt_support_is_rejected():
    facts = [{"quote": "Phone: 01632 960 123 Email: smiles@mail.example"},
             {"quote": "Address: 1 High Street, Exampleton"}]
    # From a real draft: nothing on the site says this.
    bad = "I saw on your website that Northgate Dental has a strong focus on customer service. More."
    assert "doesn't" in agent.opener_unsupported(bad, facts, "Northgate Dental")[0]
    ok = "I saw on your website that people can phone or email you. More."
    assert agent.opener_unsupported(ok, [{"quote": "Phone us or email us any time"}], "X") == []


def test_a_result_needs_its_context():
    fs = offers.FLOWSENSE
    allowed = f"{fs.about_us}\nAcme Contracting"
    body = "I saw on your website that you build roads. Flowsense can reduce reporting efforts by 90%."
    model = llm(paragraphs=(body, body))
    draft = agent.write_draft(fs, "Acme Contracting", "", [{"fact": "roads", "quote": "we build roads", "url": "a"}], model)
    assert any("90%" in x for x in draft["problems"])


def test_fixed_proof_is_added_word_for_word_and_the_model_writes_only_the_opening():
    fs = offers.FLOWSENSE
    facts = [{"fact": "camps", "quote": "Acme runs accommodation camps for 900 workers", "url": "a"}]
    opening = "Your site says Acme runs accommodation camps for 900 workers."
    draft = agent.write_draft(fs, "Acme Contracting W.L.L. (Doha)", "", facts, llm(paragraphs=(opening,)))
    assert draft["problems"] == []
    assert draft["subject"] == "Staff and camp records at Acme Contracting"
    assert draft["body"].startswith("Hi Acme Contracting team,\n\n" + opening)
    assert fs.proof in draft["body"] and fs.close in draft["body"]
    # The model may not repeat our claims itself: in the opening, 90% is a number their site doesn't give.
    sneaky = "Your site says Acme runs accommodation camps for 900 workers. Flowsense cut HR work by 90%."
    bad = agent.write_draft(fs, "Acme", "", facts, llm(paragraphs=(sneaky, sneaky)))
    assert any("90%" in p for p in bad["problems"])


def test_the_opening_is_one_sentence_about_them_with_no_guessed_problem():
    # From real drafts: the second sentence is where a small model adds things the site never said.
    assert agent.opening_shape("Your site says 400+ Employees. It must be challenging to manage so many vehicles.")
    assert agent.opening_shape("Your site says our 750+ employees work in 30+ countries.")
    assert agent.opening_shape("Your site says Acme has over 750 employees in 30+ countries.") == []
    their_word = "Your site says Acme runs challenging projects."
    assert agent.opening_shape(their_word, "We deliver challenging projects") == []
    assert agent.short_name("Acme Blocks Factory مصنع أكمي") == "Acme Blocks Factory"


def test_only_housing_for_their_own_workers_counts_as_camps():
    assert offers.STAFF_HOUSING_RE.search("Accommodation Camps at Industrial Hubs")
    assert offers.STAFF_HOUSING_RE.search("we provide staff accommodation for all workers")
    # A letting agent's tenants and a mover finding homes for families are not staff housing.
    assert not offers.STAFF_HOUSING_RE.search("placing individuals and families in suitable accommodations")
    assert not offers.STAFF_HOUSING_RE.search("housing options for 2,000 tenants")
    assert agent.subject_topic([{"quote": "a new fleet of closed-van trucks"}]) == "Driver and fleet records"


def test_no_evidence_they_need_it_means_no_email(mailbox):
    facts = {"business_type": "landscaping", "contact_name": "", "facts": [
        {"fact": "Landscaping in Dubai.", "quote": "Inspired Custom Landscaping in Dubai", "url": "https://t.example/"}]}

    def reader(url):
        return {"pages": [{"url": "https://t.example/", "text": "Inspired Custom Landscaping in Dubai & The UAE"}],
                "emails": [{"email": "info@t.example", "url": "https://t.example/"}], "error": None}
    pid = agent.add_prospects("flowsense", [{"name": "Terra", "website": "https://t.example/", "domain": "t.example",
                                             "category": "", "city": "Dubai", "country": "United Arab Emirates",
                                             "source": "list", "source_url": "https://t.example/"}])[0]
    assert agent.research(pid, llm(facts=facts), reader=reader) == "not_a_fit"
    assert "Nothing on their site shows they need this" in get(pid).status_reason


def test_a_summary_that_counts_in_words_is_dropped_too():
    # On a real site: one location in the quote, "three locations" in the summary.
    pages = [{"url": "a", "text": "Exampleton 01632 960 456"}]
    kept, dropped = agent.check_quotes([{"fact": "They have three locations", "quote": "Exampleton 01632 960 456",
                                          "url": "a"}], pages)
    assert not kept and "three" in dropped[0]["why"]


def test_map_search_stays_inside_the_country_and_never_invents_a_town(monkeypatch):
    sent = {}

    class R:
        def raise_for_status(self): pass
        def json(self): return {"elements": [{"type": "node", "id": 1, "tags": {"name": "A", "website": "a.example"}}]}

    def post(url, data, headers, timeout):
        sent["q"] = data["data"]
        return R()
    monkeypatch.setattr(discover.httpx, "post", post)
    out = discover.from_openstreetmap([("office", "accountant")], "York", country="United Kingdom")
    assert '"United Kingdom"' in sent["q"] and "(area.a)(area.c)" in sent["q"]
    assert out[0]["country"] == "United Kingdom" and out[0]["city"] == ""  # "York" was the search, not their address


def test_an_unsigned_email_is_never_sent(mailbox, monkeypatch):
    monkeypatch.setattr(offers, "SELLER_NAME", "")
    pid = new_prospect()
    agent.research(pid, llm(), reader=fake_site())
    with pytest.raises(agent.NotAllowed, match="signed with your name"):
        agent.approve_and_send(pid)
    assert not mailbox.messages


def test_cloudflare_hidden_email_is_read_not_guessed():
    key = 0x42
    hexed = f"{key:02x}" + "".join(f"{ord(c) ^ key:02x}" for c in "info@agent.example")
    page = f'<a href="/cdn-cgi/l/email-protection" class="__cf_email__" data-cfemail="{hexed}">[email&#160;protected]</a>'
    assert site.published_emails(page, "agent.example") == ["info@agent.example"]


def test_web_form_wording_counts_as_taking_enquiries():
    facts = [{"fact": "", "quote": "Send Us A Message", "url": "a"}]
    _, parts = offers.score(offers.CONSULTING, {"email": "a@b.example", "country": "United Kingdom"}, facts)
    assert next(p for p in parts if p["criterion"] == "takes enquiries")["points"] > 0


def test_a_shared_inbox_is_preferred_to_a_named_person():
    page = "Email danny@agent.example or sales@agent.example or mark@partner.example"
    assert site.published_emails(page, "agent.example")[0] == "sales@agent.example"


def test_same_words_in_another_order_keep_the_pages_own_text():
    # Seen on a real site: "9,500" sits above "AVERAGE MANPOWER"; the model wrote them the other way round.
    pages = [{"url": "a", "text": "Read more \n 9,500 \n AVERAGE MANPOWER\n 5 \n SUBSIDIARIES"}]
    kept, dropped = agent.check_quotes([{"fact": "Average manpower of 9,500", "quote": "AVERAGE MANPOWER: 9,500",
                                          "url": "a"}], pages)
    assert kept == [{"fact": "Average manpower of 9,500", "quote": "9,500 AVERAGE MANPOWER", "url": "a"}]
    # Words that are on the page but far apart don't count
    far = [{"url": "a", "text": "9,500 visitors a year. " + "word " * 20 + "Our average manpower is growing"}]
    kept, _ = agent.check_quotes([{"fact": "x", "quote": "AVERAGE MANPOWER: 9,500", "url": "a"}], far)
    assert kept == []


def test_staff_numbers_in_the_ways_sites_write_them():
    assert offers.staff_count("9,500 AVERAGE MANPOWER") == 9500
    assert offers.staff_count("a workforce of over 1,200") == 1200
    assert offers.staff_count("Manpower: 3,000") == 3000
    assert offers.staff_count("Founded in 1963, serving 40 countries") is None  # a year is not a headcount


def test_the_contact_page_is_read_before_deep_pages():
    home = ('<a href="/project/mep-maintenance-services/">x</a><a href="/careers/">x</a>'
            '<a href="/who-we-are/">x</a><a href="/get-in-touch/">x</a><a href="https://other.example/contact">x</a>')
    links = site._links(home, "https://www.build.example/", "build.example")
    assert links[:3] == ["https://www.build.example/get-in-touch/", "https://www.build.example/who-we-are/",
                         "https://www.build.example/careers/"]


def test_word_endings_dont_count_as_new_claims():
    facts = [{"quote": "Acme is one of the largest companies undertaking EPIC projects"}]
    ok = "I saw on your website that Acme undertakes EPIC projects. More."
    assert agent.opener_unsupported(ok, facts, "Acme") == []


def test_a_two_word_heading_can_be_a_fact():
    pages = [{"url": "a", "text": "Who we are Manpower Accommodation Offices"}]
    kept, _ = agent.check_quotes([{"fact": "They house their workers", "quote": "Manpower Accommodation",
                                   "url": "a"}], pages)
    assert kept and kept[0]["quote"] == "Manpower Accommodation"
