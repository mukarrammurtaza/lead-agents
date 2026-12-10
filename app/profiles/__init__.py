"""Who the agents sell for. A profile is the written ideal customer, turned into code:

- SELLER_NAME / SELLER_COMPANY / SERVICES: who signs the emails and what they sell
- CLASSIFY_SYSTEM + validate(read): what the model reads from a message (and the allowed answers)
- lookup(tools, lead) -> (company facts or None, reason to stop or None)
- score(company, lead, read) -> (points, breakdown); band(points)
- not_a_buyer(read) -> reason or None; out_of_scope(read) -> True when we don't do what they ask

PROFILE=tidewell (default, fictional, used by the public demo and eval) or PROFILE=consulting.
"""
import os

from . import consulting, tidewell

PROFILES = {"tidewell": tidewell, "consulting": consulting}


def current():
    name = os.getenv("PROFILE", "tidewell")
    if name not in PROFILES:
        raise ValueError(f"Unknown PROFILE {name!r}; use one of {sorted(PROFILES)}")
    return PROFILES[name]
