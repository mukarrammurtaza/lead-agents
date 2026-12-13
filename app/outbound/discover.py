"""Find real businesses to contact, from OpenStreetMap (free, open data, ODbL) or from a list of websites.

Only businesses that list a website are kept: everything said about a prospect later has to be read from that
site. Each prospect keeps a link back to the map record it came from.
"""
import re
import time

import httpx

from .site import UA, normalise_url

OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter",
            "https://overpass.private.coffee/api/interpreter"]


def _query(tags: list[tuple[str, str]], area: str, limit: int, country: str = "") -> str:
    sel = "".join(f'["{k}"="{v}"]' for k, v in tags)
    area_q, country_q = area.replace('"', ""), country.replace('"', "")
    # Many places are stored under a local-language name (Doha is الدوحة), so match the English name too.
    q = (f'[out:json][timeout:60];(area["name"="{area_q}"]["boundary"="administrative"];'
         f'area["name:en"="{area_q}"]["boundary"="administrative"];)->.a;')
    inside = "(area.a)"
    if country_q:  # "York" is also a part of Toronto: keep only results inside the country asked for
        q += (f'(area["name"="{country_q}"]["admin_level"="2"];'
              f'area["name:en"="{country_q}"]["admin_level"="2"];)->.c;')
        inside += "(area.c)"
    return q + (f'(nwr{sel}["website"]{inside};nwr{sel}["contact:website"]{inside};);'
                f'out center tags {limit * 3};')


def from_openstreetmap(tags: list[tuple[str, str]], area: str, limit: int = 20, timeout: float = 40,
                       country: str = "") -> list[dict]:
    """Businesses with these map tags inside a named place (a city or region, e.g. "Leeds" or "Doha"),
    and inside `country` when given. The country is then known for every result, so it is filled in."""
    last, elements = None, None
    # The public servers are often at capacity and ask for retries with growing waits; then try the next server.
    # Go round the servers first (one may be down), then wait longer before each next round.
    for url, wait in [(u, w if i == 0 else 0) for w in (0, 5, 15) for i, u in enumerate(OVERPASS)]:
        time.sleep(wait)
        try:
            r = httpx.post(url, data={"data": _query(tags, area, limit, country)}, headers=UA, timeout=timeout)
            r.raise_for_status()
            elements = r.json().get("elements", [])
            break
        except (httpx.HTTPError, ValueError) as e:
            last = e
    if elements is None:
        raise RuntimeError(f"OpenStreetMap servers busy, try again in a minute ({type(last).__name__})")
    out, seen = [], set()
    for el in elements:
        t = el.get("tags", {})
        url = normalise_url(t.get("website") or t.get("contact:website") or "")
        if not url or not t.get("name"):
            continue
        domain = httpx.URL(url).host.removeprefix("www.")
        if domain in seen:  # chains list every branch with one website
            continue
        seen.add(domain)
        out.append({"name": t["name"], "website": url, "domain": domain,
                    "category": ", ".join(f"{k}={v}" for k, v in tags),
                    # Only what the map record says: the search area is not their address.
                    "city": t.get("addr:city", ""), "country": country or t.get("addr:country", ""),
                    "source": "openstreetmap",
                    "source_url": f"https://www.openstreetmap.org/{el['type']}/{el['id']}"})
        if len(out) >= limit:
            break
    return out


def from_websites(lines: list[str], country: str = "") -> list[dict]:
    """A pasted list: one website per line, optionally 'Name | https://site'."""
    out, seen = [], set()
    for line in lines:
        line = line.strip()
        if not line:
            continue
        name, _, url = line.rpartition("|") if "|" in line else ("", "", line)
        url = normalise_url(url.strip())
        if not url:
            continue
        domain = httpx.URL(url).host.removeprefix("www.")
        if domain in seen:
            continue
        seen.add(domain)
        out.append({"name": name.strip() or re.sub(r"\.[a-z.]+$", "", domain).replace("-", " ").title(),
                    "website": url, "domain": domain, "category": "from list", "city": "", "country": country,
                    "source": "list", "source_url": url})
    return out
