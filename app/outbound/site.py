"""Read a prospect's own website politely: robots.txt is obeyed, at most a few pages, short timeouts.

Returns plain text per page (the model reads it, and every fact must be a quote from it) and the email addresses
the business publishes there. Emails are never guessed: an address counts only if it appears on their site.
"""
import html
import re
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import httpx

UA = {"User-Agent": "lead-agents/0.1 (reads public business websites; one visit per site)"}
# Pages worth reading, best first: where the email is, then who they are (size, staff), then what they do.
PAGE_HINTS = (("contact", "get-in-touch", "reach-us", "enquir"), ("about", "who-we-are", "company", "our-story"),
              ("team", "people", "manpower", "workforce", "careers"), ("services", "what-we-do"))
MAX_PAGES = 4
TEXT_PER_PAGE = 6000
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
NOT_CONTACT = ("example.", "sentry", "wixpress", "domain.com", "email.com", "yourname", "u003e", ".png", ".jpg",
               ".webp", ".gif", ".svg", "noreply", "no-reply")


def normalise_url(url: str) -> str:
    url = url.strip().split()[0] if url.strip() else ""
    if not url:
        return ""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    try:
        u = httpx.URL(url)
    except Exception:
        return ""
    return str(u.copy_with(path=u.path or "/", query=None, fragment=None)) if u.host and "." in u.host else ""


def text_of(page: str) -> str:
    page = re.sub(r"(?is)<(script|style|noscript|svg|template)[^>]*>.*?</\1>", " ", page)
    page = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr|section|header|footer)>", "\n", page)
    t = html.unescape(re.sub(r"<[^>]+>", " ", page))
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n", t).strip()


def norm(s: str) -> str:
    """For checking quotes: case, spacing and curly quotes don't count."""
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"').replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", s).strip().lower()


ROLE_INBOXES = {"info", "hello", "enquiries", "enquiry", "inquiries", "contact", "office", "sales", "admin",
                "reception", "mail", "team", "bookings", "lettings", "help", "support"}


def _cloudflare_emails(page: str) -> set[str]:
    """Cloudflare hides published addresses from scrapers by XOR-ing them with the first byte (data-cfemail).
    Undoing that reads the address the business published; nothing is guessed."""
    out = set()
    for hexed in re.findall(r'(?:data-cfemail=["\']|/cdn-cgi/l/email-protection#)([0-9a-f]{4,})', page, re.I):
        try:
            raw = bytes.fromhex(hexed)
            out.add("".join(chr(b ^ raw[0]) for b in raw[1:]))
        except ValueError:
            continue
    return out


def published_emails(page: str, domain: str) -> list[str]:
    found = (set(re.findall(r'mailto:([^"\'?>\s]+)', page, re.I)) | set(EMAIL_RE.findall(text_of(page)))
             | _cloudflare_emails(page))
    out = []
    for e in found:
        e = html.unescape(e).strip().strip(".").lower()
        if not EMAIL_RE.fullmatch(e) or any(x in e for x in NOT_CONTACT):
            continue
        out.append(e)
    # A shared business inbox first (not a named person's), then their own domain, then e.g. a Gmail they list.
    def rank(e):
        role = e.split("@")[0] in ROLE_INBOXES
        own = e.endswith("@" + domain) or e.endswith("." + domain)
        return (not role, not own, e)
    return sorted(set(out), key=rank)


def _links(page: str, base: str, domain: str) -> list[str]:
    """Their own pages that match a hint, the most useful kind first and top-level pages before deep ones
    (a contact page beats /project/...-services/)."""
    found = {}
    for href in re.findall(r'<a[^>]+href=["\']([^"\'#]+)', page, re.I):
        url = urljoin(base, href).split("?")[0]
        host = httpx.URL(url).host if url.startswith("http") else ""
        if host.removeprefix("www.") != domain or url in found:
            continue
        path = httpx.URL(url).path.lower()
        rank = next((i for i, hints in enumerate(PAGE_HINTS) if any(h in path for h in hints)), None)
        if rank is not None:
            found[url] = (rank, path.strip("/").count("/"), len(found))
    return sorted(found, key=found.get)


def read_site(url: str, timeout: float = 10) -> dict:
    """{'pages': [{'url', 'text'}], 'emails': [{'email', 'url'}], 'error': str|None}"""
    domain = httpx.URL(url).host.removeprefix("www.")
    pages, emails, error = [], {}, None
    with httpx.Client(headers=UA, follow_redirects=True, timeout=timeout) as c:
        robots = RobotFileParser()
        try:
            r = c.get(urljoin(url, "/robots.txt"))
            robots.parse(r.text.splitlines() if r.status_code == 200 else [])
        except httpx.HTTPError:
            robots.parse([])
        queue = [url]
        while queue and len(pages) < MAX_PAGES:
            target = queue.pop(0)
            if any(p["url"] == target for p in pages):
                continue
            if not robots.can_fetch(UA["User-Agent"], target):
                error = error or f"robots.txt asks us not to read {target}"
                continue
            try:
                r = c.get(target)
            except httpx.HTTPError as e:
                error = error or f"couldn't load {target}: {type(e).__name__}"
                continue
            if r.status_code >= 400 or "html" not in r.headers.get("content-type", ""):
                error = error or f"{target} answered {r.status_code}"
                continue
            raw = r.text[:500_000]
            final = str(r.url)
            pages.append({"url": final, "text": text_of(raw)[:TEXT_PER_PAGE]})
            for e in published_emails(raw, domain):
                emails.setdefault(e, final)
            if len(pages) == 1:
                queue += _links(raw, final, domain)[:MAX_PAGES]
    return {"pages": pages, "emails": [{"email": e, "url": u} for e, u in emails.items()],
            "error": None if pages else (error or "no readable pages")}
