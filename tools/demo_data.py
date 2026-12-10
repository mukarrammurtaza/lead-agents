"""Fill the demo database with a realistic pipeline for screenshots: fictional leads from the eval set, run
through the real agents (real model calls, real Mailpit emails, real checks). Nothing on screen is staged.

    python -m tools.demo_data            # wipes the demo database and Mailpit first

Includes two injected faults, so the dashboard shows a false "done" claim being caught.
"""
import json
from datetime import datetime
from pathlib import Path

import httpx

from app import config, orchestrator
from app.db import Lead, SessionLocal
from app.seed import seed

CASES = {c["id"]: c for c in json.loads((Path(__file__).resolve().parent.parent / "eval/leads.json").read_text())}

# (case id, fault on intake, fault on reply). Listed bottom-to-top: the list shows newest first.
DEMO = [
    ("D06", None, None), ("C05", None, None), ("D04", None, None), ("N04", None, None), ("C01", None, None),
    ("W05", None, None), ("H04", None, None), ("W03", None, None), ("H12", None, None), ("W07", None, None),
    ("H08", None, None), ("N02", None, None), ("H10", None, "calendar_drop"), ("H02", None, None),
    ("H06", "email_drop", None), ("H01", None, None),
]


def fill_reply(template: str, slots: list[dict]) -> str:
    """Same as the eval's, copied: importing eval.run_eval would pin the clock to the eval's 2027 date."""
    vals = {}
    for i, s in enumerate(slots, 1):
        loc = datetime.fromisoformat(s["start"]).astimezone(config.CALENDAR_TZ)
        vals |= {f"opt{i}": f"{loc:%A} {loc.day} {loc:%B} at {loc:%H:%M}", f"opt{i}_day": f"{loc:%A}",
                 f"opt{i}_time": f"{loc:%H:%M}"}
    return template.format(**vals)


NO_REPLY_YET = {"W05", "W07"}  # leave a couple waiting, like a real inbox


def main():
    httpx.delete(f"{config.MAILPIT_API}/api/v1/messages", timeout=10).raise_for_status()
    seed(reset=True)
    for cid, intake_fault, reply_fault in DEMO:
        case = CASES[cid]
        with SessionLocal() as s:
            lead = Lead(name=case["name"], email=case["email"].lower(), company=case["company"], title=case["title"],
                        message=case["message"], source="form")
            s.add(lead)
            s.commit()
            lead_id = lead.id
        orchestrator.process_lead(lead_id, faults={intake_fault} if intake_fault else None)
        with SessionLocal() as s:
            row = s.get(Lead, lead_id)
            status, offered = row.status, (row.memory or {}).get("offered_slots") or []
        if status == "awaiting_reply" and case.get("reply") and cid not in NO_REPLY_YET and offered:
            orchestrator.simulate_reply(lead_id, fill_reply(case["reply"], offered))
            orchestrator.process_reply(lead_id, faults={reply_fault} if reply_fault else None)
        with SessionLocal() as s:
            print(f"{cid} {case['name']:22} -> {s.get(Lead, lead_id).status}", flush=True)


if __name__ == "__main__":
    main()
