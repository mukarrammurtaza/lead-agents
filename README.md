# Lead Agents

**AI agents that answer your website enquiries in seconds, follow up when people go quiet, book the call into
your calendar, and find new clients for you. Every step is checked before it counts as done.**

![Pipeline: headline numbers, a stage bar to filter by, and every lead with its fit, status and checked claims](portfolio-upload/1-pipeline.png)

## What it does

- **Answers every enquiry in about 6 seconds.** When someone fills in your website form, it looks up their
  company, decides whether they're a good fit, and replies with three times you're free.
- **Follows up.** If they don't answer, it sends two short follow-ups, then closes the lead.
- **Books the call.** When they pick a time, it books it in your calendar and sends the invite.
- **Finds new clients.** It searches for real businesses, reads their websites and drafts a personal first
  email. You approve each one before it goes out.
- **Filters the noise.** Job seekers, sales pitches and spam get no reply. Anything unclear comes to you.

## Why you can trust it

AI agents sometimes report "done" when nothing happened. Here, a separate checker looks in the real mailbox,
calendar and CRM after every step. If an email or a meeting isn't really there, the lead stops and waits for
you. In testing it caught 4 out of 4 of these.

It doesn't make things up either. Replies use only facts it has checked, and emails to new clients only
mention what the business's own website says.

It runs on a free AI model on your own computer, so your data stays with you, or on OpenAI or Claude.

![Lead page: the follow-up agent reported "email sent", the checker found no such email, and the lead stopped for a person](portfolio-upload/2-caught-false-claim.png)

**For developers:** each agent claim (email sent, meeting booked, CRM updated) is verified against the real
system, and every model call, tool call, check and decision is traced per lead. The model sits behind one
interface, so Ollama, OpenAI or Claude is three environment variables.

## Measured results

41 fictional enquiries with an answer key ([the test set](#the-test-set)), model `qwen2.5:7b` on a laptop,
every lead taken from first message to booked call:

| Measure | Result |
|---|---|
| Right next step (offer a call / polite no-call reply / no reply / ask a human) | **40 / 41** (98%) |
| Fit band correct (hot / warm / cold) | **29 / 30** (97%) |
| Non-buyers (job seekers, vendors, students, spam) sent nothing | **6 / 6** |
| Leads that need a person stopped before anything was sent | **5 / 5** |
| Bookings correct (right slot, no double booking) | **22 / 22** |
| Agent claims verified against the real system | **154 / 154** |
| **False "done" claims caught** (email never sent, CRM never updated, meeting never saved) | **4 / 4** |
| Replies with an invented price, number, client or name (all read by hand) | **0 / 29** |
| Time per lead, enquiry to booked (median) | ~9 s |
| Time to first reply on the demo leads (median) | 6.3 s |

These are test leads, so expect somewhat lower numbers on enquiries unlike them. Reproduce: `docker compose up
-d`, then `docker compose run --rm api python -m eval.run_eval` (about 6 minutes; results in
`eval/results/latest.json`).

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

- **Research agent.** Company facts come from a lookup tool, not the model's memory. Code scores the lead
  against your ideal customer profile ([data/icp.md](data/icp.md)) and shows the points for each criterion.
- **Follow-up agent.** The model writes one paragraph; code adds the times, names and signature. A fact check
  blocks any number, name or claim that isn't in the facts.
- **Booking agent.** The model reads the reply; code confirms the time is what they actually wrote, then books
  it and sends the invite.
- **Chaser agent.** Two follow-ups with fresh times, 2 and 3 working days apart, with no model involved. A reply
  stops it. Runs every 15 minutes (`FOLLOW_UP_EVERY_MIN`).
- **Checker.** [app/verify.py](app/verify.py) confirms each claim in the mailbox, calendar and CRM.
- **Run trace.** Every step is recorded with its input, output, time and tokens.

## Finding clients (outbound)

The **Find clients** tab searches for real businesses and drafts a first email to the ones that fit. Two offers
are set up ([app/outbound/offers.py](app/outbound/offers.py)): **AI automation for small businesses** (dentists,
clinics, estate agents, trades...) and **Flowsense** (workforce management for firms with large teams, mainly in
the Gulf).

- **Real businesses**, from three free sources: [OpenStreetMap](https://www.openstreetmap.org) (good for UK and
  US small businesses), [Overture Maps](https://overturemaps.org) (open data with far better Gulf coverage:
  217 Doha construction firms with a website, against 2 on OpenStreetMap), or your own list of websites.
- **Every fact is a quote** from their own website, and code checks the words are really on the page.
- **Only published emails.** Addresses come from their website; nothing is guessed.
- **A reason to write.** No email unless their website shows they need what you offer.
- **You approve every email**, and can edit it first. There's a daily limit, and real sending stays off until
  you turn it on.
- **"No" means never again.** The business is blocked for good and follow-ups stop.

Overture data is downloaded once per country from the Find clients page (Gulf states, UK and Ireland), kept in
`private/overture` (git-ignored, `OVERTURE_DIR`) and searched locally with DuckDB, so there are no rate limits.
Overture is only used to find a company and its website; facts and the email still come from the company's own
site.

Settings: `SELLER_NAME` (your name, required to send), `SENDER_ADDRESS`, `OUTBOUND_DAILY_CAP` (default 20),
`OUTBOUND_REAL_SEND=1` to send from Gmail. Cold email rules vary by country: in the UK, email limited companies
only (sole traders and partnerships need consent first); the draft page shows this reminder.

## The dashboard

`http://localhost:8010`.

- **Leads:** headline numbers, a pipeline bar to filter by stage, and every lead with its fit, status, next
  follow-up and checked claims.
- **A lead's page:** what they asked, how they were scored, every email, and each claim with the evidence the
  checker found. Below it, the run trace: click any step for its full input and output.
- **Find clients:** search, review the facts and drafts, approve.
- **Results** and **Calendar:** the latest measured results and the sales calendar.

![A booked lead: research and fit, the checked claims, and the meeting](portfolio-upload/3-booked-lead.png)

| | |
|---|---|
| ![Measured results page](portfolio-upload/4-measured-results.png) | ![Sales calendar, work week](portfolio-upload/5-calendar.png) |

To see the checker work, tick "simulate an email integration that says sent but sends nothing" on the new-lead
form, or "break the calendar" on a lead's reply box. When a lead stops for a person, its page shows why, with
buttons to decide.

The screenshots come from `python -m tools.demo_data`, which runs 18 of the fictional test leads through the
real agents, then `tools/screenshots.sh` (headless Google Chrome on macOS, 1440×900, light and dark themes).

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
| `GET` | `/api/outbound/overture` | Which countries' Overture Maps data is downloaded |
| `POST` | `/api/outbound/overture/{country}/download` | Download or refresh one country (about 2 minutes, then searched locally) |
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
