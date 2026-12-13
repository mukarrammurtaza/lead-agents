# Lead Agents

**Every enquiry answered in seconds, followed up if they go quiet, and booked into your calendar. Nothing
counts as done until it's been checked.**

For a business that gets enquiries through its website: when someone fills in the form, the agents look up
who they are, reply in about 6 seconds with three times you're free, follow up twice if they don't answer, and
book the call into your calendar when they pick a time. Job seekers, sales pitches and spam get no reply.
Anything unclear (an unknown company, an out-of-office reply) is handed to you instead of guessed at.

What makes it safe to leave running: after every step, a separate checker looks in the real mailbox, calendar
and CRM. If the system says an email went out or a meeting was booked and it didn't happen, that's caught and
the lead stops for a person. In testing it caught 4 out of 4 of these.

It runs on a free AI model on your own computer, so enquiries never leave your machine, or on OpenAI or
Claude if you prefer.

**For developers:** most agent demos stop at "the agent says it sent the email". This one checks: is the
message in the mailbox, is the meeting in the calendar at that time with that attendee, does the CRM show that
stage? Every step (model call, tool call, check, decision) is traced per lead. The model sits behind one
interface, so Ollama, OpenAI or Claude is three environment variables.

![Lead page: the follow-up agent reported "email sent", the checker found no such email, and the lead stopped for a person](portfolio-upload/2-caught-false-claim.png)

## Measured accuracy

On 41 fictional inbound leads with an answer key (see [the test set](#the-test-set)), model `qwen2.5:7b` on a
laptop, every lead taken from intake to booking:

| Measure | Result |
|---|---|
| Right next step (offer a call / polite no-call reply / no reply / ask a human) | **40 / 41** (98%) |
| Fit band correct (hot / warm / cold) | **29 / 30** (97%) |
| Non-buyers (job seekers, vendors, students, spam) sent nothing | **6 / 6** |
| Leads that need a person (unknown company, free email, mismatched domain) stopped before anything was sent | **5 / 5** |
| Bookings correct (right slot, no double booking; declines and out-of-office replies not booked) | **22 / 22** |
| Agent claims verified against the real system | **154 / 154** |
| **Injected false "done" claims caught** (email never sent, CRM never updated, meeting never saved) | **4 / 4** |
| Replies with an invented price, number, client or name (all 29 read by hand) | **0 / 29** |
| Time per lead, intake to booked (median) | ~9 s |
| Tokens per lead (median) | ~1,100 |

On the 18 demo leads behind the screenshots: median **6.3 s** from enquiry to first reply; 3 quiet leads followed
up (4 follow-ups), 1 of them booked after a follow-up, 1 closed as no response.

The two numbers that matter most:

- **Injected false claims caught, 4 / 4.** The eval re-runs four leads with an integration that *reports
  success without doing the work* (the failure that makes people stop trusting agents). Each was caught by the
  checker and the lead stopped for a person; none was shown as done.
- **Leads needing a person stopped, 5 / 5.** When the company can't be confirmed, nothing is sent.

The one miss: a lead asking for a logo design was read as a vendor pitch and got no reply; the answer key says
it should get a polite "not something we do" reply. And the automatic fact check only catches what it can
see: reading all 29 replies by hand found no invented facts, but two soft promises it can't catch, "streamline
this process for you within a few weeks" (echoing the lead's own timeline) and "AI can significantly reduce
the time spent on supplier emails".

Reproduce it: `docker compose up -d`, then `docker compose run --rm api python -m eval.run_eval` (about
6 minutes; writes every lead's result to `eval/results/latest.json`). With the model at temperature 0, repeat
runs gave the same numbers.

**How these numbers were reached, honestly.** The eval set was written before the agents were tuned, and the
first full run scored 18 / 22 on bookings and 3 / 4 on injected faults. It exposed two general bugs, both
fixed in code rather than by fitting prompts to cases: the model invented a weekday and time when a reply said
only "2 please", and an out-of-office auto-reply was read as "not interested". The set was then used during
development, so expect lower numbers on leads unlike these.

## How it works

```
web form ─► orchestrator ─► research ──┬─ needs a person ──────────────► stop, ask (nothing sent)
                │                      ├─ not a buyer ─────────────────► CRM only, no email
                │                      ├─ cold ─► follow-up (no call) ─► nurture
                │                      └─ warm/hot ─► follow-up (3 times) ─► awaiting reply
lead replies ───┴─► booking ─┬─ picks / proposes a free time ─► book + invite ─► booked
  (via Mailpit)              ├─ proposes a busy time ─► offer new times
                             ├─ declines ─► close
                             └─ auto-reply / unclear ─► stop, ask
no reply ───► chaser ─► follow-up 1 (2 working days) ─► follow-up 2 (3 more) ─► closed: no response (3 more)
              (any reply stops it and goes to booking)
after every agent: verifier ─► Mailpit / calendar / CRM ─► any claim unconfirmed ─► stop, ask
```

The rule throughout: **the model reads, code decides.**

**Research agent.** Company facts come from a lookup tool (a fictional directory standing in for an
enrichment API), never from the model's memory. The model reads only the message: is this a buyer, what do
they need, how soon. Code turns that into points against the written ideal customer profile
([data/icp.md](data/icp.md)): industry, size, region, role, need, timeline. Each lead's dashboard page shows the
point breakdown. Code also decides when to stop: company not found, a free email address claiming a known
company, or an email domain that belongs to a different company.

**Follow-up agent.** The model writes one paragraph. Code writes the greeting, the meeting times, the
signature and the subject, so a lead never sees a time or a name the model made up. Before sending, a fact
check rejects any number, price, capitalised name or claim ("case study", "%", "guarantee") that isn't in the
facts the model was given. One redraft with the problems listed; if it fails again, nothing is sent and a
person gets the draft.

**Booking agent.** The model interprets the reply (accept option 2, propose Friday afternoon, decline). Then
code checks that interpretation against the words of the reply: a weekday, time or part of day counts only if
the reply says it. ("2 please" came back from the model as "option 2, Wednesday 13:30", which would have
booked the wrong slot.) Auto-replies are caught by code, not left to the prompt. Code picks the slot, refuses a
taken one, books it, and sends the confirmation with a calendar invite.

**Chaser agent.** Most leads who don't book simply never answer. If a lead offered a call hasn't replied after
2 working days, they get a short follow-up with three fresh free times; 3 working days later a last one; 3
days after that the lead is closed as "no response" in the CRM. Before every follow-up the inbox is checked
first: if they've replied, nothing is sent and the booking agent takes the reply. There's no model in this
agent, so a follow-up can't contain anything made up. Each follow-up is checked like every other email (in
the mailbox, CRM stage `follow_up_1` / `follow_up_2`), so one that "went out" but didn't is caught. A
scheduler in the API checks for due follow-ups every 15 minutes (`FOLLOW_UP_EVERY_MIN`, 0 turns it off); a
lead's page has a "Follow up now" button.

**Checked results.** After each agent, [app/verify.py](app/verify.py) checks each claim in a fresh database
session or through Mailpit's API: `email_sent` (message with that Message-ID, to that address, with the invite
when one was promised), `meeting_booked` (event exists at that time, with that attendee, overlapping nothing),
`crm_updated` (contact has that stage and score).

**Run trace.** Every step is written as it happens, so a crash still leaves the trace up to the crash: the
agent, the kind of step (model / tool / check / decision), input, output, time and tokens.

## Finding clients (outbound)

The same agents, pointed outward: find real businesses, read their websites, and draft a first email that a
person approves before it goes out. Two offers to search for: **AI automation for small businesses**
(dentists, clinics, estate agents, trades...) and **Flowsense** (workforce management for mid-size firms with
staff housing and fleets, mainly in the Gulf). The **Find clients** tab runs it.

No data is made up, and that is checked in code, not left to the prompt:

- **Real businesses.** Found on [OpenStreetMap](https://www.openstreetmap.org) (free, open data) by kind of
  business and place (the search stays inside the country you give), or from a list of websites you paste.
  Only businesses with a website are kept, each with a link to the map record it came from. The map is good
  for UK and US small businesses but thin for Gulf companies (2 construction firms with a website in Doha), so
  for Flowsense a list works better.
- **Every fact is a quote.** The model reads up to 4 pages of their own site (robots.txt obeyed) and must copy
  the exact words each fact comes from. Code checks every quote is really on that page; facts whose quote
  isn't there are thrown out and shown as thrown out. A summary may not count more than its quote ("7 staff"
  from a list of names is thrown out), and the email writer sees only their exact words, never the summaries.
- **No guessed emails.** Only an address the business publishes on its own site (including ones Cloudflare
  scrambles), with the page it's on; a shared inbox like info@ comes before a named person's. No address, no
  draft: the prospect is marked "no published email" for a person to look into.
- **A reason to write.** No email unless their own words show they need it: enquiry or booking wording for
  AI automation, staff numbers, housing, fleet or manpower for Flowsense.
- **No invented claims.** The draft may only use the checked facts and the offer text
  ([app/outbound/offers.py](app/outbound/offers.py)); any other number, name or claim fails the fact check
  (one redraft, then it's held for review). The opening "I saw on your website that..." must be built from
  their words, and a result keeps its context ("in testing", "for a 3,000-employee company in Qatar").
- **A person approves every email**, and can edit it first. There's a daily cap (`OUTBOUND_DAILY_CAP`, 20).
  Real sending from Gmail stays off until `OUTBOUND_REAL_SEND=1`, and an email not signed with `SELLER_NAME`
  is refused.
- **"No" means never again.** A reply of "no", "unsubscribe", "remove me" and similar puts the address on a
  do-not-contact list with the business's website, in code with no model; follow-ups stop, and the business is
  skipped in future searches.
  Every email ends with that opt-out line. Set `SENDER_ADDRESS` (a postal address) before emailing US
  businesses.

After approval the prospect becomes a normal lead: the send is checked in the mailbox like every other email,
the chaser follows up twice if they don't answer, and any other reply goes to a person.

Cold email rules differ by country. In the UK (PECR) cold email to limited companies is fine, but sole traders
and partnerships need consent first; the draft page shows that reminder. Keep volumes small, use a separate sending domain, and don't scrape LinkedIn.

## The dashboard

`http://localhost:8010`.

![Pipeline: headline numbers, a stage bar to filter by, and every lead with its fit, status and checked claims](portfolio-upload/1-pipeline.png)

**Leads.** Headline numbers (median time from enquiry to first reply, meetings booked from offers and how many
came after a follow-up, leads waiting for a person, claims checked and false ones caught), a pipeline bar you can click to filter by stage, and the lead table: fit score, status with the
reason, when its next follow-up goes out, and how many of the agents' claims were confirmed.

**A lead's page** reads top to bottom as what happened: what they asked, how they were researched and scored
(points per criterion, so a score can be argued with), every email in the thread, and on the right each claim
with the evidence the checker found. A caught claim shows as a red banner above everything else.

![A booked lead: research and fit, the checked claims, and the meeting](portfolio-upload/3-booked-lead.png)

Below that is the **run trace** as a timeline: every model call, tool call, check and decision with its time
and tokens; click a step for its full input and output, prompts included
([full page](docs/lead-page-full.png)).

**Results** shows the measured accuracy from the latest eval run, and **Calendar** the sales calendar the
booking agent reads and writes.

| | |
|---|---|
| ![Measured results page](portfolio-upload/4-measured-results.png) | ![Sales calendar, work week](portfolio-upload/5-calendar.png) |

To see the checker work, tick "simulate an email integration that says sent but sends nothing" on the new-lead
form, or "break the calendar" on a lead's reply box.

When the orchestrator stops, the lead shows why and buttons for a person's decision (treat as
hot / warm / cold, or disqualify); the lead then continues from there.

The screenshots come from `python -m tools.demo_data`, which runs 18 of the fictional test leads through the
real agents (two with an injected fault, four that went quiet and were followed up with the clock wound back a few days), then `tools/screenshots.sh` (headless Google Chrome on macOS, 1440×900, light and
dark themes).

## Real-data mode (optional)

The demo and the numbers above are fictional. The same code also runs against real inputs, set in `.env`:

- **Another customer profile.** `PROFILE=consulting` scores against an AI consulting offer instead of the
  fictional Tidewell profile ([app/profiles/](app/profiles/)). Profiles are code: what the model is asked to
  read, the points per criterion, and when to stop.
- **Real company lookup.** The lead's own email domain's website, then Wikidata by exact name; free sources,
  cached, and an outage sends the lead to a person rather than counting as "company doesn't exist".
- **Real email and calendar.** Gmail (SMTP to send, IMAP to check Sent Mail) and Google Calendar (service
  account; free/busy to find slots, events read back to verify). `REAL_ALLOWED_RECIPIENTS` is a hard
  allowlist: in real mode nobody outside it can be emailed, whatever a form says.
- **Real marketplace posts.** [eval/run_real.py](eval/run_real.py) runs the research agent on real job posts
  kept outside git, and refuses to print accuracy until every label has been confirmed by a person, so the
  numbers can't be graded against the system's own guesses.

Setup is credentials only: [docs/REAL_MODE.md](docs/REAL_MODE.md), then
`docker compose run --rm api python -m tools.check_real` checks each one and prints the fix for any that
fail. The real-mode flow is tested end to end with Google's servers faked at the network edge
([tests/test_real_mode.py](tests/test_real_mode.py)); a round trip on real accounts hasn't been run yet.

## MCP server

The same tools the agents use (company lookup, CRM, calendar, email) are exposed over MCP: 11 tools, real
reads and writes against the same Postgres and Mailpit, so a meeting booked from Claude Desktop appears in the
dashboard's calendar.

- HTTP (started by `docker compose up`): `http://localhost:8011/mcp`
- stdio, for Claude Desktop's `claude_desktop_config.json` (stack must be running):

```json
{
  "mcpServers": {
    "lead-agents": {
      "command": "docker",
      "args": ["compose", "-f", "/absolute/path/to/lead-agents/docker-compose.yml",
               "run", "--rm", "-T", "--no-deps", "mcp", "python", "-m", "app.mcp_server"]
    }
  }
}
```

Both transports were tested with the MCP Python client.

## The test set

[eval/leads.json](eval/leads.json): 41 fictional leads and companies (all `.example` domains), each with the
expected outcome, fit band and, for leads offered a call, a reply and the expected booking. The traps are what
break real lead handling:

- a perfect-fit company asking for something we don't do (a website, a logo): must not be offered a call
- a vague "curious about AI" from a decision maker vs. a specific need from someone junior
- job seekers, vendor pitches, a student survey and a gift-card scam, some from companies in the directory
- a free email address claiming a known company; a work email from one company claiming another
- replies: "2 please", "the third one", "Friday morning would suit me better", a busy time (Thursday 2pm,
  during a workshop), a polite decline, an out-of-office auto-reply

Scoring is checked against the written profile, not against the code's own output: a booking expected as
"Friday afternoon" passes if the event is on Friday after 12:00, whatever slot code picked.

## Run it

Needs Docker and [Ollama](https://ollama.com).

```bash
ollama pull qwen2.5:7b      # 4.7 GB
docker compose up --build   # first build ~2 min
```

- Dashboard: http://localhost:8010 (API docs at `/docs`)
- Mailpit, where every email lands: http://localhost:8026
- MCP: http://localhost:8011/mcp

Ports are set in `.env` (see `.env.example`). Tests need no services, model or network (under a second):

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q
```

Fill the dashboard with demo leads (runs them through the real agents, about 4 minutes) and retake the
screenshots:

```bash
DATABASE_URL=postgresql+psycopg://leads:leads@localhost:5433/leads SMTP_PORT=1026 \
  MAILPIT_API=http://localhost:8026 .venv/bin/python -m tools.demo_data
./tools/screenshots.sh
```

### Swap the model

All model calls go through [app/llm.py](app/llm.py) (`llm.json(system, user) -> dict`). Set in `.env`:

| | `LLM_PROVIDER` | `LLM_BASE_URL` | `LLM_MODEL` | `LLM_API_KEY` |
|---|---|---|---|---|
| Ollama (default) | `openai` | `http://host.docker.internal:11434/v1` | `qwen2.5:7b` | |
| OpenAI | `openai` | `https://api.openai.com/v1` | e.g. `gpt-4o-mini` | your key |
| Claude | `anthropic` | | e.g. `claude-sonnet-5-5` | your key |

Any OpenAI-compatible server (vLLM, LM Studio, Together, …) works with `openai`. The eval numbers above are for
`qwen2.5:7b` only; re-run the eval after switching.

## API

| Method | Path | |
|---|---|---|
| `POST` | `/api/leads` | New lead `{name, email, company, title, message}`; runs research → follow-up in the background |
| `GET` | `/api/leads` | All leads with status, fit and verified-claim counts |
| `GET` | `/api/leads/{id}` | Everything about a lead: claims, runs with every trace step, CRM, emails, meetings |
| `POST` | `/api/leads/{id}/reply` | Demo: the lead replies `{text}` (sent through Mailpit); runs the booking agent |
| `POST` | `/api/leads/{id}/check-reply` | Run the booking agent on the newest real reply in the inbox |
| `POST` | `/api/leads/{id}/follow-up` | Send this lead's next follow-up now (the inbox is checked first) |
| `POST` | `/api/follow-ups/run` | Follow up every quiet lead that is due (the scheduler calls the same code) |
| `POST` | `/api/leads/{id}/decision` | A person's answer when the orchestrator stopped: `{outcome: "scored", band}` or `{outcome: "disqualified"}` |
| `POST` | `/api/outbound/discover` | Find businesses `{offer, category, area}` or `{offer, websites}` and research each |
| `GET` | `/api/outbound/prospects` | Found businesses with status, fit and fact counts (`/{id}` for facts, quotes and draft) |
| `POST` | `/api/outbound/prospects/{id}/approve` | Send the (optionally edited) draft `{subject, body}`; only now is anything sent |
| `POST` | `/api/outbound/prospects/{id}/skip` | Skip, or `?block=true` to never contact that business |
| `GET` | `/api/calendar` | The sales calendar |
| `GET` | `/api/stats` | Counts by status, claims verified / failed, tokens, median first-reply time, follow-ups sent |
| `GET` | `/api/eval` | The latest eval run's measures (the Results page) |

## Not done yet

- **Slot holds.** Times offered to one lead aren't held, so two leads can pick the same slot; the second is
  told it's gone and offered new times (tested), but a hold would avoid the back-and-forth.
- **Real-data results.** See [Real-data mode](#real-data-mode-optional): labels to confirm, and a first run
  of the Gmail / Google Calendar path on real accounts.
- **Email intake.** Leads arrive through the form/API; reading them from a mailbox isn't wired up yet.
- Planned next: a prep agent (one-page brief before each call), following up no-shows after a booked call, replaying a failed run from
  the failed step, a cost column (local vs. Claude / OpenAI list prices), an "approve before sending" switch,
  and an audit mode that imports another system's run logs and flags unverified claims.

## Licence

MIT. All companies, people and data are fictional.
