"""Bundesagentur für Arbeit – Jobsuche API (German side of the border).

The search moved to /pc/v6/jobs in 2026 (v4 search URLs answer 403). Field
names differ between descriptions of v6, so the parser accepts both shapes.
"""
import base64

from ..textutil import html_to_text
from .base import Http, JobStub, parse_date

API = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service"
SEARCH_PATHS = ("/pc/v6/jobs", "/pc/v4/app/jobs")
KEY = {"X-API-Key": "jobboerse-jobsuche"}
SINCE = (0, 1, 7, 14, 28)


class ArbeitsagenturSource:
    key = "arbeitsagentur"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.http = Http(interval=0.5, headers={**KEY, "Accept": "application/json"})
        self.path = None

    def _since(self) -> int:
        days = int(self.cfg.get("max_age_days", 30) or 30)
        return min(SINCE, key=lambda v: (v < days, abs(v - days)))

    def search(self, term: str, location: str, pages: int = 1) -> list[JobStub]:
        # search around the user's home, not the Swiss search location
        wo = self.cfg.get("home_location") or location
        radius = int(min(200, float(self.cfg.get("max_radius_km", 120) or 120)))
        params = {"was": term, "wo": wo, "umkreis": radius, "size": 50, "angebotsart": 1,
                  "veroeffentlichtseit": self._since(), "pav": "false"}
        out = []
        for page in range(1, pages + 1):
            data = None
            for path in ([self.path] if self.path else SEARCH_PATHS):
                r = self.http.get(f"{API}{path}", params={**params, "page": page})
                if r.status_code == 200:
                    self.path, data = path, r.json()
                    break
            if data is None:
                raise RuntimeError(f"Jobsuche-API antwortet mit {r.status_code}")
            items = data.get("stellenangebote") or data.get("ergebnisliste") or []
            out += [s for s in (parse_item(it) for it in items) if s]
            if len(items) < params["size"]:
                break
        return out

    def load_detail(self, stub: JobStub) -> JobStub:
        enc = base64.b64encode(stub.external_id.encode()).decode()
        try:
            r = self.http.get(f"{API}/pc/v4/jobdetails/{enc}")
            if r.status_code == 200:
                d = r.json()
                stub.description = html_to_text(d.get("stellenangebotsBeschreibung")
                                                or d.get("stellenbeschreibung") or "")
                stub.title = d.get("stellenangebotsTitel") or d.get("titel") or stub.title
                if d.get("allianzpartnerUrl") and not stub.apply_url:
                    stub.apply_url = d["allianzpartnerUrl"]
        except Exception:  # noqa: BLE001 – the list data is enough to show the job
            pass
        stub.detail_loaded = True
        return stub

    def close(self):
        self.http.close()


def _place(it: dict) -> tuple[str, float | None, float | None]:
    ort = it.get("arbeitsort")
    if not ort and it.get("stellenlokationen"):
        first = it["stellenlokationen"][0] or {}
        ort = {**(first.get("adresse") or {}), **({"koordinaten": first["koordinaten"]} if first.get("koordinaten") else {})}
    ort = ort or {}
    koord = ort.get("koordinaten") or {}
    loc = " ".join(str(x) for x in [ort.get("plz"), ort.get("ort")] if x) or ort.get("region") or ""
    return loc, koord.get("lat"), koord.get("lon")


def parse_item(it: dict) -> JobStub | None:
    refnr = it.get("refnr") or it.get("referenznummer")
    if not refnr:
        return None
    loc, lat, lon = _place(it)
    return JobStub(
        source="arbeitsagentur", external_id=refnr,
        url=f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}",
        apply_url=it.get("externeUrl") or "",
        title=it.get("titel") or it.get("stellenangebotsTitel") or it.get("beruf") or "",
        company=it.get("arbeitgeber") or it.get("firma") or "",
        location_text=loc,
        posted_at=parse_date(it.get("aktuelleVeroeffentlichungsdatum") or it.get("veroeffentlichungsdatum")),
        lat=lat, lon=lon,
    )
