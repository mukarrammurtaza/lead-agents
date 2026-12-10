"""Real company lookup from free public sources: the company's own website and Wikidata.

Precision over recall: a lead matched to the *wrong* company gets a confident, wrong reply, which is
worse than "not found" (that goes to a person). So Wikidata only counts on an exact name match, and a
website only counts when it is the lead's own email domain.
"""
import html
import json
import os
import re
import time
from pathlib import Path

import httpx

UA = {"User-Agent": "lead-agents/0.1 (company lookup for inbound leads)"}
REAL_FREE_MAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com",
                  "me.com", "aol.com", "proton.me", "protonmail.com", "gmx.com", "gmx.de", "mail.com", "yandex.com",
                  "zoho.com"}
WIKIDATA = "https://www.wikidata.org/w/api.php"
CACHE = Path(os.getenv("LOOKUP_CACHE", "private/lookup_cache.json"))  # real lookups stay out of git


def _wd_get(c: httpx.Client, params: dict) -> dict:
    """Wikidata asks bots to go slowly: wait between calls and back off on 429."""
    for wait in (1, 4, 10, 30):
        time.sleep(1)
        r = c.get(WIKIDATA, params={**params, "format": "json", "maxlag": 5})
        if r.status_code != 429:
            r.raise_for_status()
            return r.json()
        time.sleep(float(r.headers.get("retry-after") or wait))
    raise httpx.HTTPError("Wikidata still rate-limiting after retries")


def _cached(key: str, fn):
    data = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    if key not in data:
        data[key] = fn()
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(data, indent=1))
    return data[key]


def _meta(page: str, *names) -> str:
    for n in names:
        m = (re.search(rf'<meta[^>]+(?:name|property)=["\']{n}["\'][^>]*content=["\']([^"\']*)', page, re.I)
             or re.search(rf'<meta[^>]+content=["\']([^"\']*)["\'][^>]*(?:name|property)=["\']{n}["\']', page, re.I))
        if m and m.group(1).strip():
            return html.unescape(m.group(1).strip())
    return ""


def website(domain: str, timeout: float = 8) -> dict | None:
    """Fetch https://<domain> and read its name and description. None if it doesn't answer with HTML."""
    try:
        with httpx.Client(headers=UA, follow_redirects=True, timeout=timeout) as c:
            r = c.get(f"https://{domain}")
    except httpx.HTTPError:
        return None
    if r.status_code >= 400 or "html" not in r.headers.get("content-type", ""):
        return None
    page = r.text[:400_000]
    title = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
    title = html.unescape(re.sub(r"\s+", " ", title.group(1))).strip() if title else ""
    name = _meta(page, "og:site_name") or re.split(r"\s[|\-–—:]\s", title)[0].strip() or domain
    return {"name": name[:120], "domain": r.url.host.removeprefix("www."), "title": title[:200],
            "description": _meta(page, "description", "og:description")[:400], "source": "website"}


def _norm(s: str) -> str:
    s = s.lower().replace("&", "and")
    s = re.sub(r"\b(inc|ltd|llc|limited|plc|gmbh|corp|corporation|co|company)\b\.?", "", s)
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", s).split())


def _claim_ids(claims: dict, prop: str) -> list[str]:
    out = []
    for c in claims.get(prop, []):
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(v, dict) and "id" in v:
            out.append(v["id"])
    return out


def wikidata(name: str, timeout: float = 10) -> dict | None:
    """Find an organisation on Wikidata by its exact name; return country, industry, employees, website."""
    if not name.strip():
        return None
    try:
        with httpx.Client(headers=UA, timeout=timeout) as c:
            hits = _wd_get(c, {"action": "wbsearchentities", "search": name, "language": "en",
                                "type": "item", "limit": 7}).get("search", [])
            want = _norm(name)
            ids = [h["id"] for h in hits if _norm(h.get("label", "")) == want
                   or any(_norm(a) == want for a in h.get("aliases", []))]
            if not ids:
                return None
            ents = _wd_get(c, {"action": "wbgetentities", "ids": "|".join(ids), "props": "claims|labels",
                                "languages": "en"})["entities"]
            for qid in ids:
                claims = ents[qid].get("claims", {})
                # Only organisations: they have a website, an industry or an employee count.
                if not any(p in claims for p in ("P856", "P452", "P1128")):
                    continue
                refs = _claim_ids(claims, "P17")[:1] + _claim_ids(claims, "P452")[:1]
                labels = {}
                if refs:
                    lab = _wd_get(c, {"action": "wbgetentities", "ids": "|".join(refs), "props": "labels",
                                       "languages": "en"})["entities"]
                    labels = {k: v.get("labels", {}).get("en", {}).get("value", "") for k, v in lab.items()}
                emp = [x["mainsnak"]["datavalue"]["value"]["amount"] for x in claims.get("P1128", [])
                       if x.get("mainsnak", {}).get("datavalue")]
                site = [x["mainsnak"]["datavalue"]["value"] for x in claims.get("P856", [])
                        if x.get("mainsnak", {}).get("datavalue")]
                country = _claim_ids(claims, "P17")
                industry = _claim_ids(claims, "P452")
                return {"name": ents[qid]["labels"].get("en", {}).get("value", name), "wikidata": qid,
                        "country": labels.get(country[0], "") if country else "",
                        "industry": labels.get(industry[0], "") if industry else "",
                        "employees": int(float(emp[-1])) if emp else None,
                        "website": site[0] if site else "", "source": "wikidata"}
    except (httpx.HTTPError, ValueError, KeyError) as e:
        # Unknown is not "doesn't exist": raise so the caller can tell the two apart.
        raise LookupError(f"Wikidata lookup failed: {e}") from e
    return None


def lookup(email: str = "", company: str = "") -> dict | None:
    """Cached: the same lead looked up twice gets the same answer (and Wikidata is asked once)."""
    return _cached(f"{email.lower()}|{company.strip().lower()}", lambda: _lookup(email, company))


def _lookup(email: str, company: str) -> dict | None:
    """Website of the email's own domain first (proves the person writes from that company), then Wikidata."""
    domain = email.split("@")[-1].lower() if "@" in email else ""
    if domain and domain not in REAL_FREE_MAIL:
        site = website(domain)
        if site:
            try:  # extra facts only; the website already proved the company exists
                wd = wikidata(company or site["name"])
            except LookupError:
                wd = None
            return {**site, **({k: v for k, v in wd.items() if k not in ("name", "source")} if wd else {}),
                    "matched_by": "email_domain"}
    wd = wikidata(company)
    if wd:
        return {**wd, "matched_by": "company_name"}
    return None
