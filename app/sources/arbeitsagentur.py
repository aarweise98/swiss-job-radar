"""Bundesagentur für Arbeit – Jobsuche API (German side of the border)."""
import base64

from ..textutil import html_to_text
from .base import Http, JobStub, parse_date

API = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service"
KEY = {"X-API-Key": "jobboerse-jobsuche"}


class ArbeitsagenturSource:
    key = "arbeitsagentur"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.http = Http(interval=0.5, headers={**KEY, "Accept": "application/json"})

    def search(self, term: str, location: str, pages: int = 1) -> list[JobStub]:
        # search around the user's home, not the Swiss search location
        wo = self.cfg.get("home_location") or location
        radius = int(min(200, float(self.cfg.get("max_radius_km", 120) or 120)))
        out = []
        for page in range(1, pages + 1):
            r = self.http.get(f"{API}/pc/v4/jobs", params={
                "was": term, "wo": wo, "umkreis": radius, "size": 50, "page": page,
                "angebotsart": 1, "veroeffentlichtseit": int(self.cfg.get("max_age_days", 30) or 30),
            })
            if r.status_code != 200:
                break
            items = r.json().get("stellenangebote") or []
            out += [parse_item(it) for it in items if it.get("refnr")]
            if len(items) < 50:
                break
        return out

    def load_detail(self, stub: JobStub) -> JobStub:
        enc = base64.b64encode(stub.external_id.encode()).decode()
        try:
            r = self.http.get(f"{API}/pc/v4/jobdetails/{enc}")
            if r.status_code == 200:
                d = r.json()
                stub.description = html_to_text(d.get("stellenbeschreibung") or "")
                if d.get("allianzpartnerUrl"):
                    stub.apply_url = d["allianzpartnerUrl"]
        except Exception:
            pass
        stub.detail_loaded = True
        return stub

    def close(self):
        self.http.close()


def parse_item(it: dict) -> JobStub:
    ort = it.get("arbeitsort") or {}
    koord = ort.get("koordinaten") or {}
    refnr = it["refnr"]
    loc = " ".join(x for x in [ort.get("plz"), ort.get("ort")] if x)
    return JobStub(
        source="arbeitsagentur", external_id=refnr,
        url=f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}",
        apply_url=it.get("externeUrl") or "",
        title=it.get("titel") or it.get("beruf") or "",
        company=it.get("arbeitgeber") or "",
        location_text=loc or ort.get("region") or "",
        posted_at=parse_date(it.get("aktuelleVeroeffentlichungsdatum")),
        lat=koord.get("lat"), lon=koord.get("lon"),
    )
