"""jobs.ch – search result pages + JSON-LD JobPosting on the detail page."""
import json
import re
from urllib.parse import quote_plus

from bs4 import BeautifulSoup

from ..textutil import html_to_text
from .base import Http, JobStub, parse_date, pick_apply_url

BASE = "https://www.jobs.ch"
_DETAIL_RE = re.compile(r"/(?:en|de|fr)/(?:vacancies|stellenangebote|offres-emplois)/detail/([0-9a-f-]{36})/?")


class JobsChSource:
    key = "jobsch"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.http = Http(interval=1.2)

    def search(self, term: str, location: str, pages: int = 2) -> list[JobStub]:
        out: dict[str, JobStub] = {}
        for page in range(1, pages + 1):
            url = f"{BASE}/en/vacancies/?term={quote_plus(term)}&page={page}"
            if location:
                url += f"&location={quote_plus(location)}"
            r = self.http.get(url)
            if r.status_code != 200:
                break
            found = parse_search(r.text)
            new = [s for s in found if s.external_id not in out]
            for s in new:
                out[s.external_id] = s
            if not new:
                break
        return list(out.values())

    def load_detail(self, stub: JobStub) -> JobStub:
        r = self.http.get(stub.url)
        if r.status_code == 200:
            parse_detail(r.text, stub)
        return stub

    def close(self):
        self.http.close()


def parse_search(html: str) -> list[JobStub]:
    soup = BeautifulSoup(html, "lxml")
    out: dict[str, JobStub] = {}
    for a in soup.find_all("a", href=True):
        m = _DETAIL_RE.search(a["href"])
        if not m:
            continue
        jid = m.group(1)
        if jid in out:
            continue
        stub = JobStub(source="jobsch", external_id=jid, url=f"{BASE}/en/vacancies/detail/{jid}/")
        # card text: "<age> <title> Place of work: <place> Workload: … <company>"
        txt = " ".join(a.get_text(" ").split())
        title_el = a.find(["h2", "span", "p"], attrs={"data-cy": re.compile("title", re.I)}) or a.find(["h2", "h3"])
        if title_el:
            stub.title = " ".join(title_el.get_text(" ").split())
        if not stub.title and "Place of work:" in txt:
            head = txt.split("Place of work:")[0]
            head = re.sub(r"^(Promoted\s+)?(New\s+)?(Today|Yesterday|Last (week|month|quarter|year)|"
                          r"\d+\s+(hours?|days?|weeks?|months?|quarters?|years?)\s+ago)\s*", "", head.strip())
            stub.title = head.strip()
        mloc = re.search(r"Place of work:\s*(.+?)\s*(Workload:|Contract type:|$)", txt)
        if mloc:
            stub.location_text = mloc.group(1)
        out[jid] = stub
    return list(out.values())


def parse_detail(html: str, stub: JobStub) -> JobStub:
    soup = BeautifulSoup(html, "lxml")
    posting = None
    for s in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(s.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        items = data if isinstance(data, list) else [data]
        for it in items:
            if isinstance(it, dict) and it.get("@type") == "JobPosting":
                posting = it
    if posting:
        stub.title = posting.get("title") or stub.title
        org = posting.get("hiringOrganization") or {}
        if isinstance(org, dict):
            stub.company = org.get("name") or stub.company
        loc = posting.get("jobLocation")
        locs = loc if isinstance(loc, list) else [loc] if loc else []
        places = []
        for l in locs:
            addr = (l or {}).get("address") or {}
            if isinstance(addr, dict):
                p = addr.get("addressLocality") or addr.get("addressRegion") or ""
                pc = addr.get("postalCode") or ""
                if p:
                    places.append(f"{pc} {p}".strip() if pc and not p[:4].isdigit() else p)
        if places:
            stub.location_text = ", ".join(dict.fromkeys(places))
        stub.posted_at = parse_date(posting.get("datePosted")) or stub.posted_at
        stub.description = html_to_text(posting.get("description") or "")
        stub.meta["valid_through"] = posting.get("validThrough")
        stub.meta["employment_type"] = posting.get("employmentType")
        if posting.get("url") and "jobs.ch" not in str(posting.get("url")):
            stub.apply_url = posting["url"]
    else:
        main = soup.find("main") or soup
        stub.description = html_to_text(str(main))[:20000]
        h1 = soup.find("h1")
        if h1 and not stub.title:
            stub.title = h1.get_text(" ", strip=True)
    if not stub.apply_url:
        links = [a["href"] for a in soup.find_all("a", href=True)]
        stub.apply_url = pick_apply_url(links)
    stub.detail_loaded = True
    return stub
