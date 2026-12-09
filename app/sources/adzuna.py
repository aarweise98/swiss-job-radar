"""Adzuna API (optional, server-wide key via ADZUNA_APP_ID / ADZUNA_APP_KEY)."""
from .. import config
from ..textutil import html_to_text
from .base import Http, JobStub, parse_date

API = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"


class AdzunaSource:
    key = "adzuna"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.http = Http(interval=1.0, headers={"Accept": "application/json"})

    @staticmethod
    def available() -> bool:
        return bool(config.ADZUNA_APP_ID and config.ADZUNA_APP_KEY)

    def search(self, term: str, location: str, pages: int = 1) -> list[JobStub]:
        if not self.available():
            return []
        out = []
        countries = [("ch", location)]
        if not self.cfg.get("only_switzerland", True):
            countries.append(("de", self.cfg.get("home_location") or location))
        for country, where in countries:
            r = self.http.get(API.format(country=country, page=1), params={
                "app_id": config.ADZUNA_APP_ID, "app_key": config.ADZUNA_APP_KEY,
                "what": term, "where": where, "results_per_page": 50,
                "distance": int(float(self.cfg.get("max_radius_km", 120) or 120)),
                "max_days_old": int(self.cfg.get("max_age_days", 30) or 30),
            })
            if r.status_code != 200:
                continue
            for it in r.json().get("results") or []:
                out.append(JobStub(
                    source="adzuna", external_id=f"{country}:{it.get('id')}",
                    url=it.get("redirect_url") or "", apply_url=it.get("redirect_url") or "",
                    title=html_to_text(it.get("title") or ""),
                    company=(it.get("company") or {}).get("display_name", ""),
                    location_text=(it.get("location") or {}).get("display_name", ""),
                    posted_at=parse_date(it.get("created")),
                    description=html_to_text(it.get("description") or ""),
                    lat=it.get("latitude"), lon=it.get("longitude"), detail_loaded=True,
                ))
        return out

    def load_detail(self, stub: JobStub) -> JobStub:
        return stub

    def close(self):
        self.http.close()
