"""Employer career sites on Workday (Novartis, Lonza, …).

Give the public career page URL, e.g.
https://novartis.wd3.myworkdayjobs.com/Novartis_Careers
The source talks to the JSON API that page uses itself.
"""
import re
from datetime import datetime, timedelta
from urllib.parse import urlparse

from ..geo import geocode, haversine
from ..textutil import html_to_text
from .base import Http, JobStub, parse_date


def parse_workday_url(url: str) -> tuple[str, str, str] | None:
    """-> (host, tenant, site)"""
    try:
        u = urlparse(url.strip())
    except ValueError:
        return None
    if not u.netloc.endswith("myworkdayjobs.com"):
        return None
    tenant = u.netloc.split(".")[0]
    parts = [p for p in u.path.split("/") if p]
    parts = [p for p in parts if not re.fullmatch(r"[a-z]{2}-[A-Z]{2}", p)]
    if not parts:
        return None
    return u.netloc, tenant, parts[0]


def _posted_on(text: str | None) -> datetime | None:
    """'Posted Today' / 'Posted Yesterday' / 'Posted 3 Days Ago' / 'Posted 30+ Days Ago'."""
    if not text:
        return None
    t = text.lower()
    now = datetime.now()
    if "today" in t or "heute" in t:
        return now
    if "yesterday" in t or "gestern" in t:
        return now - timedelta(days=1)
    m = re.search(r"(\d+)\+?\s*(day|tag)", t)
    if m:
        return now - timedelta(days=int(m.group(1)))
    return None


class WorkdaySource:
    key = "workday"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.http = Http(interval=0.6, headers={"Accept": "application/json",
                                                 "Content-Type": "application/json"})
        self.sites = [p for p in (parse_workday_url(u) for u in cfg.get("workday_urls", [])) if p]
        home = cfg.get("home_lat"), cfg.get("home_lon")
        self.home = home if None not in home else None

    def search(self, term: str, location: str, pages: int = 2) -> list[JobStub]:
        out: list[JobStub] = []
        max_km = float(self.cfg.get("max_radius_km", 120) or 120)
        for host, tenant, site in self.sites:
            api = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
            for page in range(pages):
                body = {"appliedFacets": {}, "limit": 20, "offset": page * 20, "searchText": term}
                r = self.http.post(api, json=body)
                if r.status_code != 200:
                    break
                data = r.json()
                posts = data.get("jobPostings") or []
                for p in posts:
                    path = p.get("externalPath") or ""
                    if not path:
                        continue
                    loc = p.get("locationsText") or ""
                    # skip postings that are clearly far away before loading details
                    if self.home and loc and not re.search(r"\d+\s+locations", loc, re.I):
                        c = geocode(re.sub(r"\(.*?\)", "", loc).split(",")[0])
                        if c is None or haversine(self.home, c) > max_km * 1.5:
                            continue   # abroad (not found in CH/DE/FR/AT/LI) or too far
                    out.append(JobStub(
                        source="workday", external_id=f"{tenant}:{path}",
                        url=f"https://{host}/{site}{path}", apply_url=f"https://{host}/{site}{path}",
                        title=p.get("title") or "", company=tenant.capitalize(), location_text=loc,
                        posted_at=_posted_on(p.get("postedOn")),
                        meta={"api": f"https://{host}/wday/cxs/{tenant}/{site}{path}"},
                    ))
                if len(posts) < 20:
                    break
        return out

    def load_detail(self, stub: JobStub) -> JobStub:
        r = self.http.get(stub.meta.get("api", ""))
        if r.status_code == 200:
            parse_detail(r.json(), stub)
        return stub

    def close(self):
        self.http.close()


def parse_detail(data: dict, stub: JobStub) -> JobStub:
    info = data.get("jobPostingInfo") or {}
    stub.title = info.get("title") or stub.title
    stub.description = html_to_text(info.get("jobDescription") or "")
    locs = [info.get("location")] + list(info.get("additionalLocations") or [])
    locs = [l for l in locs if l]
    if locs:
        stub.location_text = ", ".join(dict.fromkeys(locs))
    if info.get("externalUrl"):
        stub.apply_url = info["externalUrl"]
        stub.url = info["externalUrl"]
    stub.posted_at = parse_date(info.get("startDate")) or stub.posted_at
    org = data.get("hiringOrganization") or {}
    if org.get("name"):
        stub.company = org["name"]
    stub.meta["req_id"] = info.get("jobReqId")
    stub.detail_loaded = True
    return stub
