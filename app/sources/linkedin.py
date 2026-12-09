"""LinkedIn public (logged-out) job search.

Uses the same endpoints LinkedIn's public job pages load. No login, no
account credentials. LinkedIn rate-limits these quickly, so requests are
slow and the source is stopped for the run on the first 429.
"""
import re
import time
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

from bs4 import BeautifulSoup, Comment

from ..textutil import html_to_text
from .base import Http, JobStub, SourceBlocked, parse_date

WAITS = (25, 60)  # seconds to wait after a 429 before trying again

SEARCH = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
DETAIL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{id}"


class LinkedInSource:
    key = "linkedin"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.http = Http(interval=5.0)

    def _get(self, url: str):
        for wait in (*WAITS, None):
            try:
                return self.http.get(url)
            except SourceBlocked:
                if wait is None:
                    raise
                time.sleep(wait)

    def search(self, term: str, location: str, pages: int = 2) -> list[JobStub]:
        miles = max(5, int(float(self.cfg.get("max_radius_km", 120)) / 1.609))
        miles = min([m for m in (10, 25, 50, 100) if m >= miles] or [100])
        days = int(self.cfg.get("max_age_days", 30) or 30)
        loc = location if "," in location else f"{location}, Switzerland"
        out: dict[str, JobStub] = {}
        for page in range(pages):
            url = (f"{SEARCH}?keywords={quote_plus(term)}&location={quote_plus(loc)}"
                   f"&distance={miles}&f_TPR=r{days * 86400}&start={page * 25}")
            r = self._get(url)
            if r.status_code != 200:
                break
            found = parse_search(r.text)
            if not found:
                break
            for s in found:
                out.setdefault(s.external_id, s)
        return list(out.values())

    def load_detail(self, stub: JobStub) -> JobStub:
        r = self._get(DETAIL.format(id=stub.external_id))
        if r.status_code == 200:
            parse_detail(r.text, stub)
        return stub

    def close(self):
        self.http.close()


def parse_search(html: str) -> list[JobStub]:
    soup = BeautifulSoup(html, "lxml")
    out = []
    for card in soup.select("div.base-card, div.base-search-card, li"):
        a = card.select_one("a.base-card__full-link") or card.select_one("a[href*='/jobs/view/']")
        if not a:
            continue
        urn = card.get("data-entity-urn", "")
        m = re.search(r"jobPosting:(\d+)", urn) or re.search(r"-(\d{8,})(?:\?|$|/)", a["href"]) \
            or re.search(r"(\d{8,})", a["href"])
        if not m:
            continue
        jid = m.group(1)
        if any(s.external_id == jid for s in out):
            continue
        title = card.select_one(".base-search-card__title")
        comp = card.select_one(".base-search-card__subtitle")
        loc = card.select_one(".job-search-card__location")
        t = card.select_one("time")
        out.append(JobStub(
            source="linkedin", external_id=jid,
            url=f"https://www.linkedin.com/jobs/view/{jid}/",
            title=title.get_text(" ", strip=True) if title else a.get_text(" ", strip=True),
            company=comp.get_text(" ", strip=True) if comp else "",
            location_text=loc.get_text(" ", strip=True) if loc else "",
            posted_at=parse_date(t.get("datetime")) if t else None,
        ))
    return out


def parse_detail(html: str, stub: JobStub) -> JobStub:
    soup = BeautifulSoup(html, "lxml")
    desc = soup.select_one(".show-more-less-html__markup") or soup.select_one(".description__text")
    if desc:
        stub.description = html_to_text(str(desc))
    # External apply link is hidden in <code id="applyUrl"><!--"https://…"--></code>
    code = soup.find("code", id="applyUrl")
    if code:
        raw = ""
        for c in code.find_all(string=lambda s: isinstance(s, Comment)):
            raw = c.strip().strip('"')
        if not raw:
            raw = code.get_text(strip=True).strip('"')
        if raw.startswith("http"):
            q = parse_qs(urlparse(raw).query)
            stub.apply_url = unquote(q["url"][0]) if "url" in q else raw
    crit = {}
    for li in soup.select("li.description__job-criteria-item"):
        h = li.select_one("h3")
        v = li.select_one("span")
        if h and v:
            crit[h.get_text(strip=True)] = v.get_text(strip=True)
    if crit:
        stub.meta["criteria"] = crit
    stub.detail_loaded = True
    return stub
