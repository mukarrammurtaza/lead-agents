"""What the outbound agent sells, and to whom. Two offers; pick one per search.

Everything under ABOUT_US is something we can stand behind: the model may repeat it, never add to it. Facts about
the prospect come only from their own website (see research.py), each with the exact words it was read from.
"""
import os
import re
from dataclasses import dataclass, field

SELLER_NAME = (os.getenv("SELLER_NAME") or "").strip()  # empty means sending is refused: no unsigned emails
SENDER_ADDRESS = os.getenv("SENDER_ADDRESS", "")  # postal address; US law (CAN-SPAM) wants one in cold email


@dataclass
class Offer:
    key: str
    label: str
    about_us: str          # facts the email may use about us
    looking_for: str       # what the model should look for on a prospect's site
    subject: str           # code-written subject; {name} is the business name
    # OpenStreetMap presets: label -> list of (tag, value). Discovery needs one, plus a place name.
    categories: dict = field(default_factory=dict)
    good_countries: set = field(default_factory=set)
    # A result may only appear with its context: phrase -> words, one of which must be in the same email.
    results_need: dict = field(default_factory=dict)
    # A prospect needs at least one of these criteria to score above 0: proof on their site that they need us.
    evidence: tuple = ()


CONSULTING = Offer(
    key="consulting",
    label="AI automation for small businesses",
    about_us=("I build AI automations for small businesses. In testing, one answered website enquiries in about 6 seconds, "
              "followed up twice if people went quiet, and booked the call into the calendar. Others read invoices and "
              "documents, and import messy spreadsheets into clean records. They can run on a local AI model on your "
              "own computer, so customer data stays in-house, or on OpenAI or Claude."),
    looking_for=("how they take enquiries or bookings (contact form, phone, email, online booking), the services "
                 "they offer, opening hours, how many locations or staff they mention, and any paperwork they handle"),
    subject="Enquiries at {name}",
    categories={
        "Dentists": [("amenity", "dentist")],
        "Clinics": [("amenity", "clinic")],
        "Vets": [("amenity", "veterinary")],
        "Physiotherapists": [("healthcare", "physiotherapist")],
        "Estate agents": [("office", "estate_agent")],
        "Accountants": [("office", "accountant")],
        "Solicitors / lawyers": [("office", "lawyer")],
        "Plumbers": [("craft", "plumber")],
        "Electricians": [("craft", "electrician")],
        "Car repair": [("shop", "car_repair")],
    },
    good_countries={"united kingdom", "uk", "united states", "usa", "canada", "australia", "new zealand", "ireland"},
    results_need={"6 seconds": ("in testing",)},
    evidence=("takes enquiries",),
)

FLOWSENSE = Offer(
    key="flowsense",
    label="Flowsense: workforce management for mid-size firms",
    about_us=("Flowsense is one system for running a large workforce: staff records, leave, payroll, fleet and "
              "staff housing. Old Excel spreadsheets can be imported as they are; the AI matches the columns and "
              "checks each row. Managers can ask questions in plain language and get a table back, and HR gets a "
              "weekly email of who is leaving, who is back and what needs action. It was built for a company in Qatar "
              "with 3,000 employees and 1,200+ users, and cut its reporting effort by 90%."),
    looking_for=("how many employees, workers or staff they mention, whether they provide staff accommodation, "
                 "camps or housing, vehicles or a fleet, manpower supply, the sectors and countries they work in, "
                 "and how many sites or projects they run"),
    subject="Staff, housing and fleet records at {name}",
    categories={
        "Construction companies": [("office", "construction_company")],
        "Builders (contractors)": [("craft", "builder")],
        "Logistics companies": [("office", "logistics")],
        "Facility management": [("office", "property_management")],
        "Employment / manpower agencies": [("office", "employment_agency")],
    },
    good_countries={"qatar", "united arab emirates", "uae", "saudi arabia", "oman", "kuwait", "bahrain"},
    results_need={"90%": ("3,000", "qatar"), "1,200": ("3,000", "qatar")},
    evidence=("size", "fit"),
)

OFFERS = {o.key: o for o in (CONSULTING, FLOWSENSE)}


def get(key: str) -> Offer:
    if key not in OFFERS:
        raise ValueError(f"Unknown offer {key!r}; use one of {sorted(OFFERS)}")
    return OFFERS[key]


# ---- scoring: code decides, from verified facts only -------------------------------------------

STAFF_RE = re.compile(r"(\d[\d,.]*)\s*\+?\s*(?:k\b)?\s*(?:employees|staff|workers|people|professionals|"
                      r"workforce|team members|personnel|manpower)", re.I)


def staff_count(text: str) -> int | None:
    """'over 2,500 employees' -> 2500. Only from a verified quote, never estimated."""
    best = None
    for m in STAFF_RE.finditer(text):
        raw = m.group(1).replace(",", "")
        try:
            n = float(raw)
        except ValueError:
            continue
        if re.search(r"\d\s*k\b", m.group(0), re.I):
            n *= 1000
        best = max(best or 0, int(n))
    return best


def score(offer: Offer, prospect: dict, facts: list[dict]) -> tuple[int, list[dict]]:
    """Points per criterion, each with the reason, so a score can be argued with."""
    text = " ".join(f["quote"] for f in facts).lower()
    parts = []

    def add(criterion, points, mx, reason):
        parts.append({"criterion": criterion, "points": points, "max": mx, "reason": reason})

    add("contact", 20 if prospect.get("email") else 0, 20,
        f"published email {prospect['email']}" if prospect.get("email") else "no email published on their site")
    country = (prospect.get("country") or "").lower()
    add("region", 15 if country in offer.good_countries else 0, 15, prospect.get("country") or "unknown")
    add("facts found", min(15, 5 * len(facts)), 15, f"{len(facts)} facts confirmed on their site")

    staff = staff_count(text)
    if offer.key == "flowsense":
        add("size", 30 if staff and staff >= 500 else 18 if staff and staff >= 150 else 0, 30,
            f"{staff} staff (quoted)" if staff else "no staff number on their site")
        hits = [w for w in ("accommodation", "camp", "housing", "fleet", "vehicle", "manpower", "payroll")
                if w in text]
        add("fit", min(20, 7 * len(hits)), 20, ", ".join(hits) or "no housing, fleet or manpower mentioned")
    else:
        # Read from the verified quotes only. Includes the wording of web forms, which is how most enquiries arrive.
        hits = [w for w in ("book", "appointment", "enquir", "inquir", "contact us", "quote", "consultation",
                            "send us a message", "get back to you", "get in touch", "contact form", "email (required)",
                            "call back", "callback", "valuation", "value my property", "viewing")
                if w in text]
        add("takes enquiries", min(30, 10 * len(hits)), 30, ", ".join(hits) or "no enquiry or booking wording found")
        small = staff is None or staff <= 100
        add("size", 20 if small else 5, 20, "small business" if staff is None else f"{staff} staff (quoted)")
    return min(100, sum(p["points"] for p in parts)), parts


def band(points: int) -> str:
    return "hot" if points >= 70 else "warm" if points >= 45 else "cold"
