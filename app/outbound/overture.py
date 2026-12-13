"""Find businesses in Overture Maps Places: free open data from overturemaps.org (records are CDLA Permissive
2.0, a few Apache 2.0 or CC0; each record's licence is in its `sources`).

The data is published as GeoParquet on a public S3 bucket. A country is downloaded once (only the rows inside
its bounding box are read, about 2 minutes) into OVERTURE_DIR, then every search runs locally with no rate
limit. Overture is used to find a business and its website only: facts and the email address still come from
the business's own site, like every other source.
"""
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx

from .site import normalise_url

RELEASES = "https://overturemaps-us-west-2.s3.us-west-2.amazonaws.com/?list-type=2&prefix=release/&delimiter=/"
BUCKET = "s3://overturemaps-us-west-2/release/{release}/theme=places/type=place/*"

# ISO code -> (name people type, bounding box xmin, ymin, xmax, ymax). Rows are kept only if Overture's own
# address says that country, so a box that overlaps a neighbour does no harm.
COUNTRIES = {
    "QA": ("Qatar", (50.7, 24.4, 51.7, 26.2)),
    "AE": ("United Arab Emirates", (51.5, 22.6, 56.4, 26.1)),
    "SA": ("Saudi Arabia", (34.5, 16.3, 55.7, 32.2)),
    "KW": ("Kuwait", (46.5, 28.5, 48.5, 30.1)),
    "BH": ("Bahrain", (50.3, 25.5, 50.9, 26.4)),
    "OM": ("Oman", (51.9, 16.6, 59.9, 26.4)),
    "GB": ("United Kingdom", (-8.7, 49.8, 1.8, 60.9)),
    "IE": ("Ireland", (-10.7, 51.4, -5.9, 55.4)),
}
ALIASES = {"uae": "AE", "emirates": "AE", "uk": "GB", "great britain": "GB", "england": "GB", "scotland": "GB",
           "wales": "GB", "ksa": "SA"}

# Overture keeps most Gulf place names in Arabic; match what people type in English too.
CITY_NAMES = {
    "doha": ["الدوحة"], "al rayyan": ["الريان"], "rayyan": ["الريان"], "al wakrah": ["الوكرة"],
    "wakrah": ["الوكرة"], "lusail": ["لوسيل"], "al khor": ["الخور و الذخيرة", "الخور"],
    "dubai": ["دبي"], "abu dhabi": ["أبوظبي", "ابوظبي"], "sharjah": ["الشارقة"], "ajman": ["عجمان"],
    "al ain": ["العين"], "ras al khaimah": ["راس الخيمة", "رأس الخيمة"], "fujairah": ["الفجيرة"],
    "riyadh": ["الرياض"], "jeddah": ["جدة"], "dammam": ["الدمام"], "khobar": ["الخبر"], "al khobar": ["الخبر"],
    "kuwait city": ["مدينة الكويت", "الكويت"], "manama": ["المنامة"], "muscat": ["مسقط"],
}


NOT_A_WEBSITE = {"instagram.com", "facebook.com", "fb.com", "linkedin.com", "twitter.com", "x.com", "tiktok.com",
                 "youtube.com", "wa.me", "whatsapp.com", "linktr.ee", "google.com", "goo.gl", "snapchat.com",
                 "t.me", "booking.com", "tripadvisor.com"}


def data_dir() -> Path:
    return Path(os.getenv("OVERTURE_DIR", "private/overture"))


def country_code(country: str) -> str:
    c = country.strip().lower()
    if c.upper() in COUNTRIES:
        return c.upper()
    if c in ALIASES:
        return ALIASES[c]
    for code, (name, _) in COUNTRIES.items():
        if name.lower() == c:
            return code
    raise ValueError(f"Overture search covers {', '.join(n for n, _ in COUNTRIES.values())}; not '{country}'.")


def _path(code: str) -> Path:
    return data_dir() / f"{code}.parquet"


def status() -> dict:
    out = {}
    for code, (name, _) in COUNTRIES.items():
        p = _path(code)
        out[code] = {"name": name, "downloaded": p.exists(),
                     "date": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).date().isoformat()
                     if p.exists() else None}
    return out


def latest_release() -> str:
    found = re.findall(r"<Prefix>release/([^<]+)/</Prefix>", httpx.get(RELEASES, timeout=30).text)
    if not found:
        raise RuntimeError("Couldn't list Overture releases")
    return sorted(found)[-1]


def _connect():
    import duckdb  # only needed for this source
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
    return con


def download(country: str, release: str | None = None) -> dict:
    """Read one country's places from Overture's bucket into a local file. Returns {rows, release}."""
    code = country_code(country)
    release = release or latest_release()
    xmin, ymin, xmax, ymax = COUNTRIES[code][1]
    data_dir().mkdir(parents=True, exist_ok=True)
    tmp = _path(code).with_suffix(".part")
    con = _connect()
    con.execute(f"""
        COPY (
          SELECT id, names.primary AS name, basic_category, taxonomy.primary AS category, websites, phones,
                 addresses[1].locality AS city, addresses[1].country AS cc, confidence, operating_status,
                 bbox.xmin AS lon, bbox.ymin AS lat, '{release}' AS release
          FROM read_parquet('{BUCKET.format(release=release)}', hive_partitioning=1)
          WHERE bbox.xmin BETWEEN {xmin} AND {xmax} AND bbox.ymin BETWEEN {ymin} AND {ymax}
            AND addresses[1].country = '{code}'
        ) TO '{tmp}' (FORMAT parquet)""")
    tmp.replace(_path(code))
    rows = con.execute(f"SELECT count(*) FROM read_parquet('{_path(code)}')").fetchone()[0]
    return {"country": code, "rows": rows, "release": release}


def search(categories: list[str], area: str, country: str, limit: int = 20,
           min_confidence: float = 0.6) -> list[dict]:
    """Businesses with a website in these Overture categories, in a city (or the whole country if area is
    empty). Most confident records first; one result per website."""
    code = country_code(country)
    path = _path(code)
    if not path.exists():
        raise FileNotFoundError(f"Download {COUNTRIES[code][0]} from Overture first.")
    names = [area.strip()] + CITY_NAMES.get(area.strip().lower(), []) if area.strip() else []
    import duckdb
    con = duckdb.connect()  # local file: no network
    params = [categories, categories, min_confidence]
    where_city = ""
    if names:
        where_city = "AND lower(coalesce(city, '')) IN (SELECT lower(unnest(?)))"
        params.append(names)
    rows = con.execute(f"""
        SELECT id, name, category, websites[1], city, lon, lat, release FROM read_parquet('{path}')
        WHERE websites IS NOT NULL AND len(websites) > 0 AND name IS NOT NULL
          AND (category IN (SELECT unnest(?)) OR basic_category IN (SELECT unnest(?)))
          AND confidence >= ? AND coalesce(operating_status, 'open') <> 'permanently_closed'
          {where_city}
        ORDER BY confidence DESC""", params).fetchall()
    out, seen = [], set()
    for pid, name, category, site, city, lon, lat, release in rows:
        url = normalise_url(site or "")
        if not url:
            continue
        domain = httpx.URL(url).host.removeprefix("www.")
        if domain in seen or not domain or any(domain == d or domain.endswith("." + d) for d in NOT_A_WEBSITE):
            continue  # a social page isn't their own site: nothing could be checked against it
        seen.add(domain)
        out.append({"name": name, "website": url, "domain": domain, "category": category or "",
                    "city": city or "", "country": COUNTRIES[code][0], "source": "overture",
                    # Overture has no page per place: link to the spot on its map explorer instead.
                    "source_url": f"https://explore.overturemaps.org/#18/{lat:.5f}/{lon:.5f}"})
        if len(out) >= limit:
            break
    return out
