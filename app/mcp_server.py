"""MCP server: the same CRM, calendar, email and company-lookup tools the agents use.

Run over stdio for Claude Desktop:   python -m app.mcp_server
Run over HTTP (Docker service):      python -m app.mcp_server --http   (streamable HTTP on :8001/mcp)

Writes made here are real (they hit the same Postgres and Mailpit), so a person in Claude Desktop can
book a meeting and then watch it appear in the dashboard's calendar.
"""
import sys

from mcp.server.fastmcp import FastMCP

from . import config
from .seed import seed
from .tools import Tools

mcp = FastMCP("lead-agents", host="0.0.0.0", port=8001)
tools = Tools(agent="mcp")


@mcp.tool()
def company_lookup(email: str = "", company: str = "") -> dict | None:
    """Look up a company (fictional directory) by a person's email domain, or by company name.
    Returns industry, employee count, country, region and a description, plus which field matched."""
    return tools.company_lookup(email=email, company=company)


@mcp.tool()
def crm_get_contact(email: str) -> dict | None:
    """Get a CRM contact by email: name, title, company, pipeline stage and fit score."""
    return tools.crm_get_contact(email)


@mcp.tool()
def crm_notes(email: str) -> list[dict]:
    """All CRM notes on a contact, oldest first (the agents leave a note at each step)."""
    return tools.crm_notes(email)


@mcp.tool()
def crm_update_stage(email: str, stage: str, note: str = "") -> dict:
    """Move a CRM contact to a pipeline stage (e.g. contacted, meeting_booked, closed_lost), with an optional note."""
    return tools.crm_update(email, stage, note=note)


@mcp.tool()
def calendar_free_slots(count: int = 3) -> list[dict]:
    """Next free 30-minute meeting slots on the sales calendar, one per working day (UK time)."""
    return tools.calendar_free_slots(min(max(count, 1), 10))


@mcp.tool()
def calendar_find_slot(weekday: str | None = None, part_of_day: str | None = None, at: str | None = None) -> dict | None:
    """First free slot matching a request, e.g. weekday='friday', part_of_day='afternoon', or at='15:00'."""
    return tools.calendar_find_slot(weekday, part_of_day, at)


@mcp.tool()
def calendar_book(start: str, attendee_email: str, title: str) -> dict:
    """Book a 30-minute meeting at `start` (ISO 8601, from calendar_free_slots). Refuses taken slots."""
    return tools.calendar_book(start, attendee_email, title)


@mcp.tool()
def calendar_list(days: int = 14) -> list[dict]:
    """Calendar events (busy blocks and booked meetings) for the next `days` days."""
    return tools.calendar_list(days)


@mcp.tool()
def email_send(to: str, subject: str, body: str) -> dict:
    """Send an email from the sales inbox. It lands in Mailpit (nothing leaves the machine)."""
    return tools.email_send(to, subject, body)


@mcp.tool()
def email_find(message_id: str) -> dict | None:
    """Check an email really was sent: look it up in Mailpit by Message-ID."""
    return tools.email_find(message_id)


@mcp.tool()
def email_thread(address: str) -> list[dict]:
    """Every email to or from an address, oldest first."""
    return tools.email_thread(address)


if __name__ == "__main__":
    seed()
    if "--http" in sys.argv:
        mcp.run(transport="streamable-http")
    else:
        mcp.run()
