# Lead-to-meeting agents: build plan

Working name; rename before publishing. Public repo, MIT, fictional data only, no paid APIs.

## Why this project
- AI agent jobs are the largest group on Upwork, but cheap "AI agents | n8n | RAG" freelancers are everywhere ($5–35/hr).
- Better-paid clients complain about agents that claim work is done without checking it, and they hire people to review and fix agent setups.
- So the selling point is **agents you can trust**: every claimed result checked, every run traced, accuracy measured.
- MCP jobs are growing and less crowded, so tools are exposed through an MCP server.

## The story the demo tells
1. A lead arrives (web form or email).
2. **Research agent:** looks up the company and person, scores fit against a written profile of the ideal customer.
3. **Follow-up agent:** writes and sends a reply within minutes; chases no-shows.
4. **Booking agent:** offers times from the calendar and books the meeting.
5. **Prep agent:** writes a one-page brief before the call.
6. **Orchestrator:** decides who runs next, holds shared memory, stops on low confidence and asks a human.

## Reliability layer (the headline)
- **Checked results:** each agent's claim is verified against the real system ("email sent" → message is in Mailpit; "meeting booked" → event exists in the calendar). Unverified claims show red.
- **Run trace:** every step, input, output, tool call, time and token count, viewable per lead.
- **Replay:** re-run a failed run from the step that failed.
- **Cost column:** what each run cost locally, and what it would have cost on Claude or OpenAI at list prices.
- **Human approval:** optional "approve before sending" switch per agent.

## Evaluation (numbers for the README)
- 30–50 fictional leads with expected outcomes (fit score band, should/shouldn't book, correct facts in the brief).
- Report: fit-scoring accuracy, replies with no made-up facts, bookings correct, claims verified, average time and cost per lead.
- Same style as the invoice matcher's measured-accuracy section.

## Stack (all free)
- Python, FastAPI, Postgres; React dashboard.
- Local models through Ollama; model choice behind one interface so Claude/OpenAI can be swapped in by a client.
- MCP server exposing: CRM (HubSpot free plan, or a local fake CRM for tests), calendar, email (Mailpit), company lookup (cached fictional data).
- The same MCP server works in Claude Desktop, shown in the demo.
- Docker Compose: one command to run everything.

## Phases
1. **Week 1–2, first release:** lead intake → research → reply → booking, with checked results, run trace and the dashboard. Eval set and README numbers. Publish.
2. **After release:** prep agent, no-show chasing, replay, cost comparison.
3. **Optional:** WhatsApp channel (free Cloud API test number), n8n trigger node.

## Doubles as consulting material
- **Audit mode:** the dashboard can import another system's run logs (JSON/CSV) and flag unverified claims, failures and slow steps. This is the demo for the Agent Reliability Audit offer (see `../profile-drafts/consulting-plan.md`).
- **Sample audit report:** a 2–3 page PDF auditing a fictional company's agent setup with this tool: findings, severity, fixes.

## Publishing
- GitHub: README with problem, demo GIF, architecture diagram, eval numbers, "run it yourself".
- Upwork portfolio item (images: dashboard, run trace, eval card, sample audit page).
- Every publish shown as a full preview first.
