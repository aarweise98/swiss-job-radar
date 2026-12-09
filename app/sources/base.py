"""Shared pieces for job sources: data class, polite HTTP client."""
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlparse

import httpx

from .. import config


@dataclass
class JobStub:
    source: str
    external_id: str
    url: str
    title: str = ""
    company: str = ""
    location_text: str = ""
    posted_at: datetime | None = None
    apply_url: str = ""
    description: str = ""          # plain text
    lat: float | None = None
    lon: float | None = None
    detail_loaded: bool = False
    meta: dict = field(default_factory=dict)


class SourceBlocked(Exception):
    """The portal rate-limits or blocks us – stop this source for the run."""


class Throttle:
    _locks: dict[str, threading.Lock] = {}
    _last: dict[str, float] = {}
    _g = threading.Lock()

    @classmethod
    def wait(cls, host: str, interval: float) -> None:
        with cls._g:
            lock = cls._locks.setdefault(host, threading.Lock())
        with lock:
            delta = time.time() - cls._last.get(host, 0)
            if delta < interval:
                time.sleep(interval - delta)
            cls._last[host] = time.time()


class Http:
    def __init__(self, interval: float = 1.0, headers: dict | None = None):
        self.interval = interval
        h = {
            "User-Agent": config.BROWSER_UA,
            "Accept-Language": "de-CH,de;q=0.9,en;q=0.8",
        }
        if headers:
            h.update(headers)
        self.client = httpx.Client(headers=h, timeout=25, follow_redirects=True)

    def request(self, method: str, url: str, **kw) -> httpx.Response:
        Throttle.wait(urlparse(url).netloc, self.interval)
        r = self.client.request(method, url, **kw)
        if r.status_code in (429, 999) or (r.status_code == 403 and "captcha" in r.text.lower()):
            raise SourceBlocked(f"{urlparse(url).netloc} antwortet mit {r.status_code} (Rate-Limit/Block)")
        return r

    def get(self, url: str, **kw) -> httpx.Response:
        return self.request("GET", url, **kw)

    def post(self, url: str, **kw) -> httpx.Response:
        return self.request("POST", url, **kw)

    def close(self):
        self.client.close()


def parse_date(s: str | None) -> datetime | None:
    if not s:
        return None
    s = s.strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%SZ",
                "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%d.%m.%Y"):
        try:
            d = datetime.strptime(s, fmt)
            return d.replace(tzinfo=None) if d.tzinfo is None else d.astimezone().replace(tzinfo=None)
        except ValueError:
            continue
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
    if m:
        return datetime.strptime(m.group(1), "%Y-%m-%d")
    return None


ATS_HINTS = ("myworkday", "workday", "successfactors", "umantis", "softgarden", "greenhouse", "lever.co",
             "smartrecruiters", "personio", "recruitee", "icims", "taleo", "jobs.", "/job", "career",
             "karriere", "stellen", "jobdetail", "apply", "bewerb", "join.com", "refline", "prescreen",
             "onlyfy", "dvinci", "rexx", "jobbase", "concludis")
NOT_APPLY = ("jobs.ch", "jobup.ch", "jobscout24", "jobcloud", "linkedin.com", "facebook", "instagram",
             "youtube", "tiktok", "xing.com", "twitter", "x.com/", "apple.com", "google.com",
             "surveymonkey", "kununu", "glassdoor", "iventajobdata", ".pdf")


def pick_apply_url(links: list[str]) -> str:
    """From the links of a posting, choose the one that most likely leads to the employer's application."""
    cands = [l for l in links if l.startswith("http") and not any(b in l.lower() for b in NOT_APPLY)]
    scored = sorted(cands, key=lambda l: -sum(h in l.lower() for h in ATS_HINTS))
    if scored and any(h in scored[0].lower() for h in ATS_HINTS):
        return scored[0]
    return ""
