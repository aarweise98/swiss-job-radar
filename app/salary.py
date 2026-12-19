"""Salary bands from the Swiss Earnings Structure Survey (LSE) of the Federal Statistical Office.

Table px-x-0304010000_205: monthly gross wage (full-time equivalent, incl. 1/12 of a 13th salary) by
major region, occupational group (ISCO-08, 2 digits), age group and percentile. Fetched once from the
official PxWeb API and cached in the data folder. Kununu and Glassdoor have no public API, so they are
not used.
"""
import json
import logging
import math
import re
import threading
import time

import httpx

from . import config
from .textutil import norm

log = logging.getLogger("jobradar.salary")

API = "https://www.pxweb.bfs.admin.ch/api/v1/de/px-x-0304010000_205/px-x-0304010000_205.px"
CACHE = config.DATA_DIR / "lse_salaries.json"
MAX_AGE = 60 * 60 * 24 * 60
SOURCE = "BFS, Schweizerische Lohnstrukturerhebung"

REGIONS = {"-1": "Schweiz", "1": "Genferseeregion", "2": "Espace Mittelland", "3": "Nordwestschweiz",
           "4": "Zürich", "5": "Ostschweiz", "6": "Zentralschweiz", "7": "Tessin"}
AGES = {"-1": "alle Altersgruppen", "1": "bis 29 Jahre", "2": "30 bis 49 Jahre", "3": "ab 50 Jahren"}
GROUPS = {
    "11": "Geschäftsführung", "12": "Führungskräfte kaufmännischer Bereich",
    "13": "Führungskräfte Produktion und spezialisierte Dienstleistungen (inkl. IT, Daten)",
    "21": "Naturwissenschaft und Ingenieurwesen", "22": "Gesundheitsberufe (akademisch)",
    "23": "Lehrkräfte", "24": "Betriebswirtschaftliche Spezialisten (Beratung, PMO, Analyse, Controlling)",
    "25": "IT-Spezialisten (Entwicklung, Daten, Architektur)", "26": "Recht, Sozialwissenschaft, Kultur",
    "31": "Technische Fachkräfte", "32": "Assistenzberufe Gesundheit",
    "33": "Kaufmännische Fachkräfte und Verwaltung", "34": "Juristische und soziale Fachkräfte",
    "35": "IT-Techniker und Support", "41": "Büro und Sekretariat", "43": "Rechnungswesen und Statistik",
}

# reference towns → major region (approximate assignment of a job's place)
_TOWNS = [
    (46.204, 6.143, "1"), (46.520, 6.632, "1"), (46.233, 7.360, "1"), (46.462, 6.843, "1"), (46.293, 7.882, "1"),
    (46.948, 7.447, "2"), (46.806, 7.162, "2"), (46.992, 6.931, "2"), (47.209, 7.532, "2"), (47.137, 7.247, "2"),
    (47.350, 7.903, "2"), (46.758, 7.628, "2"), (47.365, 7.345, "2"),
    (47.560, 7.589, "3"), (47.484, 7.734, "3"), (47.392, 8.044, "3"), (47.473, 8.306, "3"), (47.482, 8.208, "3"),
    (47.538, 7.724, "3"), (47.555, 7.794, "3"), (47.288, 7.946, "3"),
    (47.377, 8.542, "4"), (47.500, 8.724, "4"), (47.347, 8.721, "4"), (47.452, 8.585, "4"), (47.260, 8.598, "4"),
    (47.424, 9.377, "5"), (47.697, 8.634, "5"), (47.557, 8.898, "5"), (46.850, 9.532, "5"), (47.227, 8.818, "5"),
    (47.050, 8.309, "6"), (47.166, 8.516, "6"), (47.020, 8.653, "6"), (47.196, 8.530, "6"), (47.142, 8.430, "6"),
    (46.004, 8.951, "7"), (46.193, 9.024, "7"), (46.170, 8.799, "7"),
]

_RULES = [
    ("11", r"\b(ceo|coo|cfo|cio|cto|cdo|chief|geschaftsfuhr|managing director|general manager)\b"),
    ("13", r"\b(head|director|leiter|leiterin|leitung|vp)\b.*\b(it|data|daten|digital|technology|technik|engineering|"
           r"pmo|program|programm|project|projekt|portfolio|analytics|bi|business intelligence|research|operations|"
           r"supply|quality|qualitat|produktion|production|logistik|platform|ai|ki|transformation)\b"),
    ("13", r"\b(it|data|daten|digital|technology|engineering|pmo|analytics|bi|research|operations|platform)\b.*"
           r"\b(head|director|leiter|leiterin|leitung)\b"),
    ("12", r"\b(head|director|leiter|leiterin|leitung|vp)\b"),
    ("25", r"\b(developer|entwickler|software|data engineer|data scientist|ml engineer|machine learning|devops|"
           r"cloud|architect|architekt|platform engineer|bi developer|power bi developer|programmer)\b"),
    ("35", r"\b(support|helpdesk|service desk|system administrator|systemadministrator|techniker|technician)\b"),
    ("22", r"\b(arzt|arztin|physician|doctor|apotheker|pharmacist)\b"),
    ("23", r"\b(lehrer|lehrperson|teacher|dozent)\b"),
    ("26", r"\b(jurist|lawyer|legal counsel|rechtsanwalt)\b"),
    ("21", r"\b(scientist|wissenschaftler|chemist|chemiker|biolog|ingenieur|engineer)\b"),
    ("33", r"\b(sachbearbeit|assistant|assistenz|administrator|koordinator|coordinator)\b"),
]

_lock = threading.Lock()
_data: dict | None = None
_failed_at = 0.0


def _parse(js: dict) -> dict:
    """json-stat2 → {"year", "v": {region: {group: {age: [p10, p25, p50, p75, p90]}}}}"""
    ids, sizes, values = js["id"], js["size"], js["value"]
    cats = {d: js["dimension"][d]["category"] for d in ids}
    order = {d: sorted(c["index"], key=lambda k: c["index"][k]) for d, c in cats.items()}
    pct_dim = next(d for d in ids if "Perzentil" in d or "Zentralwert" in d)
    labels = cats[pct_dim]["label"]
    want = {"P10": 0, "P25": 1, "Zentralwert": 2, "P75": 3, "P90": 4}
    out: dict = {}
    strides = [math.prod(sizes[i + 1:]) for i in range(len(sizes))]
    for flat, val in enumerate(values):
        pos = {d: order[d][(flat // strides[i]) % sizes[i]] for i, d in enumerate(ids)}
        slot = want.get(labels[pos[pct_dim]])
        if slot is None:
            continue
        cell = (out.setdefault(pos["Grossregion"], {}).setdefault(pos["Berufsgruppe"], {})
                .setdefault(pos["Lebensalter"], [None] * 5))
        cell[slot] = round(val) if isinstance(val, (int, float)) else None
    year = order["Jahr"][0]
    return {"year": year, "v": out}


def fetch() -> dict:
    with httpx.Client(timeout=40, headers={"User-Agent": f"{config.APP_NAME} (salary bands)"}) as c:
        meta = c.get(API).raise_for_status().json()
        years = next(v for v in meta["variables"] if v["code"] == "Jahr")["values"]
        latest = max(years)
        sex = next(v for v in meta["variables"] if v["code"] == "Geschlecht")["values"][0]   # total
        q = {"query": [{"code": "Jahr", "selection": {"filter": "item", "values": [latest]}},
                       {"code": "Geschlecht", "selection": {"filter": "item", "values": [sex]}}],
             "response": {"format": "json-stat2"}}
        return _parse(c.post(API, json=q).raise_for_status().json())


def load(refresh: bool = False) -> dict | None:
    """Cached table; fetches it when missing or older than two months (keeps the old copy on failure)."""
    global _data, _failed_at
    with _lock:
        if _data is not None and not refresh:
            return _data
        if not refresh and time.time() - _failed_at < 1800 and not CACHE.exists():
            return None                      # don't hammer the API after a failure
        cached = None
        if CACHE.exists():
            try:
                cached = json.loads(CACHE.read_text())
            except (OSError, ValueError):
                cached = None
        if cached and not refresh and time.time() - CACHE.stat().st_mtime < MAX_AGE:
            _data = cached
            return _data
        try:
            fresh = fetch()
            CACHE.write_text(json.dumps(fresh))
            _data = fresh
        except Exception as e:  # noqa: BLE001
            log.warning("LSE salary table not available: %s", e)
            _failed_at = time.time()
            _data = cached
        return _data


def warm_up() -> None:
    threading.Thread(target=load, daemon=True).start()


def region_for(lat: float | None, lon: float | None) -> str:
    if lat is None or lon is None:
        return "-1"
    best = min(_TOWNS, key=lambda t: (t[0] - lat) ** 2 + ((t[1] - lon) * 0.68) ** 2)
    return best[2] if (best[0] - lat) ** 2 + ((best[1] - lon) * 0.68) ** 2 < 0.5 ** 2 else "-1"


def group_for(title: str) -> str:
    t = norm(title or "")
    for code, rx in _RULES:
        if re.search(rx, t):
            return code
    return "24"


def band(job, age: str = "-1", group: str | None = None) -> dict | None:
    d = load()
    if not d:
        return None
    g = group if group in GROUPS else group_for(job.title)
    lat, lon = job.lat, job.lon
    if lat is None and getattr(job, "location_text", None):
        from .geo import geocode, split_locations
        for place in split_locations(job.location_text):
            c = geocode(place, allow_remote=False)
            if c:
                lat, lon = c
                break
    reg = region_for(lat, lon)
    v = d["v"]
    for r in (reg, "-1"):
        cell = v.get(r, {}).get(g, {}).get(age) or v.get(r, {}).get(g, {}).get("-1")
        if cell and cell[1] and cell[2] and cell[3]:
            return {"year": d["year"], "group": g, "group_name": GROUPS[g], "region": REGIONS[r],
                    "age": AGES.get(age, AGES["-1"]), "p10": cell[0], "p25": cell[1], "p50": cell[2],
                    "p75": cell[3], "p90": cell[4], "source": SOURCE}
    return None


_NUM = r"(\d{1,3}(?:['’.,\s]?\d{3})?)(?:\.\d{2})?"
_POSTED = [
    # CHF 120'000 – 140'000 · CHF 122,500 to CHF 227,500 · CHF 110k-130k
    re.compile(r"(?:CHF|Fr\.?|SFr\.?)\s*" + _NUM + r"\s*(k|'?000|\.-)?\s*(?:-|–|bis|to|and)\s*(?:CHF|Fr\.?)?\s*"
               + _NUM + r"\s*(k)?", re.I),
    # 120'000 – 140'000 CHF
    re.compile(_NUM + r"\s*(k)?\s*(?:-|–|bis|to)\s*" + _NUM + r"\s*(k)?\s*(?:CHF|Fr\.)", re.I),
]


def posted_range(text: str) -> dict | None:
    """A salary range stated in the posting itself → {"lo", "hi", "yearly", "text"}."""
    for rx in _POSTED:
        for m in rx.finditer(text or ""):
            g = m.groups()
            if rx is _POSTED[0]:
                a, ka, b_, kb = g[0], g[1], g[2], g[3]
            else:
                a, ka, b_, kb = g[0], g[1], g[2], g[3]
            if ka == ".-":
                continue

            def val(s, k):
                n = int(re.sub(r"\D", "", s))
                return n * 1000 if (k or "").lower().startswith("k") or n < 1000 else n
            lo, hi = val(a, ka or kb), val(b_, kb)
            if 3000 <= lo <= hi <= 600000:
                yearly = lo >= 30000
                return {"lo": lo, "hi": hi, "yearly": yearly,
                        "text": f"CHF {chf(lo)} bis {chf(hi)} {'pro Jahr' if yearly else 'pro Monat'}"}
    return None


def posted(text: str) -> str | None:
    r = posted_range(text)
    return r["text"] if r else None


def chf(n: float | None) -> str:
    return "–" if n is None else f"{round(n):,}".replace(",", "'")


def short_year(b: dict) -> str:
    """'≈ CHF 108–150k' (P25–P75 per year)."""
    return f"CHF {round(b['p25'] * 12 / 1000)}–{round(b['p75'] * 12 / 1000)}k"
