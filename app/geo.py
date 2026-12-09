"""Geocoding with a built-in table for the region and a cached Nominatim fallback."""
import html
import math
import re
import threading
import time

import httpx

from . import config
from .db import GeoCache, SessionLocal, utcnow
from .textutil import norm

# Fast path / offline fallback. Coordinates are town centres.
KNOWN: dict[str, tuple[float, float]] = {
    "basel": (47.5596, 7.5886), "allschwil": (47.5507, 7.5360), "binningen": (47.5404, 7.5694),
    "bottmingen": (47.5226, 7.5726), "oberwil": (47.5146, 7.5578), "therwil": (47.4991, 7.5536),
    "reinach": (47.4935, 7.5911), "reinach bl": (47.4935, 7.5911), "aesch": (47.4706, 7.5926),
    "aesch bl": (47.4706, 7.5926), "arlesheim": (47.4940, 7.6197), "dornach": (47.4806, 7.6170),
    "munchenstein": (47.5184, 7.6177), "muttenz": (47.5229, 7.6450), "pratteln": (47.5214, 7.6936),
    "birsfelden": (47.5527, 7.6236), "riehen": (47.5788, 7.6468), "liestal": (47.4840, 7.7344),
    "frenkendorf": (47.5065, 7.7153), "bubendorf": (47.4459, 7.7376), "sissach": (47.4643, 7.8122),
    "gelterkinden": (47.4650, 7.8559), "laufen": (47.4219, 7.4994), "zwingen": (47.4380, 7.5300),
    "duggingen": (47.4527, 7.6050), "kaiseraugst": (47.5397, 7.7244), "augst": (47.5333, 7.7167),
    "rheinfelden": (47.5546, 7.7943), "mohlin": (47.5594, 7.8435), "stein": (47.5426, 7.9518),
    "stein ag": (47.5426, 7.9518), "sisslerfeld": (47.5530, 8.0020), "eiken": (47.5330, 7.9880),
    "frick": (47.5070, 8.0130), "arisdorf": (47.5131, 7.7660), "waldenburg": (47.3830, 7.7500),
    "tenniken": (47.4370, 7.8130), "dornach so": (47.4806, 7.6170),
    "lorrach": (47.6150, 7.6616), "weil am rhein": (47.5935, 7.6213), "grenzach-wyhlen": (47.5513, 7.6767),
    "rheinfelden (baden)": (47.5612, 7.7880), "bad bellingen": (47.7319, 7.5466),
    "mullheim": (47.8079, 7.6301), "freiburg": (47.9990, 7.8421), "freiburg im breisgau": (47.9990, 7.8421),
    "schopfheim": (47.6497, 7.8256), "bad sackingen": (47.5532, 7.9461), "waldshut-tiengen": (47.6230, 8.2146),
    "saint-louis": (47.5900, 7.5600), "mulhouse": (47.7508, 7.3359), "huningue": (47.5917, 7.5833),
    "olten": (47.3499, 7.9033), "aarau": (47.3925, 8.0444), "baden": (47.4733, 8.3059),
    "brugg": (47.4818, 8.2084), "solothurn": (47.2088, 7.5323), "zofingen": (47.2877, 7.9455),
    "oftringen": (47.3134, 7.9214), "lenzburg": (47.3880, 8.1800), "zurich": (47.3769, 8.5417),
    "zuerich": (47.3769, 8.5417), "schlieren": (47.3967, 8.4476), "dietikon": (47.4017, 8.4000),
    "glattbrugg": (47.4310, 8.5620), "opfikon": (47.4313, 8.5717), "winterthur": (47.5001, 8.7238),
    "bern": (46.9480, 7.4474), "biel": (47.1368, 7.2468), "luzern": (47.0502, 8.3093),
    "lucerne": (47.0502, 8.3093), "zug": (47.1662, 8.5155), "baar": (47.1963, 8.5295),
    "rotkreuz": (47.1416, 8.4302), "schaffhausen": (47.6970, 8.6340), "st. gallen": (47.4245, 9.3767),
    "st gallen": (47.4245, 9.3767), "lachen": (47.1919, 8.8545), "visp": (46.2934, 7.8815),
    "lausanne": (46.5197, 6.6323), "geneva": (46.2044, 6.1432), "geneve": (46.2044, 6.1432),
    "genf": (46.2044, 6.1432), "nyon": (46.3833, 6.2396), "neuchatel": (46.9920, 6.9310),
    "fribourg": (46.8065, 7.1620), "lugano": (46.0037, 8.9511), "magenwil": (47.4120, 8.2300),
}

ALIASES = {
    "basel (city)": "basel", "basel-stadt": "basel", "basel stadt": "basel", "bale": "basel",
    "basel-city": "basel", "basel tower": "basel", "basel stucki": "basel", "basel-land": "liestal",
    "basel-landschaft": "liestal", "zurich (city)": "zurich", "kaiseraugst ag": "kaiseraugst",
}

_lock = threading.Lock()
_last_call = [0.0]


def haversine(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    d = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(d))


def split_locations(text: str) -> list[str]:
    """'Basel, Geneva, Zurich' / 'Switzerland > Allschwil : H-127' / 'Bern + 4 other locations'."""
    if not text:
        return []
    t = html.unescape(text)
    if ">" in t:
        t = t.split(">")[-1]
    t = t.split(":")[0]
    t = re.sub(r"\+\s*\d+\s*(other|weitere)?\s*(locations|orte|standorte)?", "", t, flags=re.I)
    t = re.sub(r"\b(CH|DE|FR)-[A-Z]{2}\b", "", t)
    t = re.sub(r"\b(Switzerland|Schweiz|Suisse|Germany|Deutschland|CHE|CH|Remote Location|Hybrid)\b", ",", t, flags=re.I)
    parts = re.split(r"[,/;|]|\boder\b|\bor\b|\bund\b|\band\b", t)
    out = []
    for p in parts:
        p = re.sub(r"\b\d{4,5}\b", "", p)          # postal codes
        p = re.sub(r"\(.*?\)", lambda m: m.group(0) if "city" in m.group(0).lower() else "", p)
        p = p.strip(" -–·.\t")
        if len(p) >= 2 and not re.fullmatch(r"\d+\s*locations?", p, flags=re.I):
            out.append(p)
    return out[:6]


def _lookup_known(place: str) -> tuple[float, float] | None:
    n = re.sub(r"\b\d{4,5}\b", " ", norm(place))
    n = re.sub(r"\s+", " ", n).strip(" ,")
    n = ALIASES.get(n, n)
    if n in KNOWN:
        return KNOWN[n]
    n2 = re.sub(r"\s*\(.*\)$", "", n).strip()
    n2 = ALIASES.get(n2, n2)
    if n2 in KNOWN:
        return KNOWN[n2]
    first = n2.split(" ")[0]
    if first in KNOWN and len(first) > 3:
        return KNOWN[first]
    return None


def _nominatim(q: str, countries: str) -> tuple[float, float, str] | None:
    with _lock:
        wait = 1.1 - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        try:
            r = httpx.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": q, "format": "json", "limit": 1, "countrycodes": countries,
                        "featureType": "settlement"},   # towns only, no streets named "Sofia"
                headers={"User-Agent": f"{config.APP_NAME}/1.0 ({config.CONTACT_EMAIL})"},
                timeout=15,
            )
            r.raise_for_status()
            data = r.json()
        except Exception:
            return None
    if not data:
        return None
    return float(data[0]["lat"]), float(data[0]["lon"]), data[0].get("display_name", "")


_mem: dict[str, tuple[float, float] | None] = {}


def _cache_write(key: str, res) -> None:
    """Best effort: a busy database must never stop a search run."""
    import sqlite3
    try:
        con = sqlite3.connect(str(config.DB_PATH), timeout=2)
        con.execute("INSERT OR REPLACE INTO geocache (query, lat, lon, label, fetched_at) VALUES (?, ?, ?, ?, ?)",
                    (key, res[0] if res else None, res[1] if res else None, res[2] if res else "",
                     utcnow().isoformat(sep=" ")))
        con.commit()
        con.close()
    except Exception:  # noqa: BLE001
        pass


HOME_COUNTRIES = "ch,de,fr,at,li"   # where people may live
JOB_COUNTRIES = "ch,li"             # where the jobs are


def geocode(place: str, allow_remote: bool = True, countries: str = JOB_COUNTRIES) -> tuple[float, float] | None:
    place = html.unescape(place or "").strip()
    if len(re.sub(r"[^A-Za-zÀ-ÿ]", "", place)) < 2:   # fragments like "&gt" or "H-127"
        return None
    hit = _lookup_known(place)
    if hit:
        return hit
    key = (countries + "|" + norm(place).strip())[:300]   # new key scheme: ignores older, looser lookups
    if key in _mem:
        return _mem[key]
    try:
        with SessionLocal() as db:
            c = db.get(GeoCache, key)
            if c:
                _mem[key] = (c.lat, c.lon) if c.lat is not None else None
                return _mem[key]
    except Exception:  # noqa: BLE001 – cache read problems are not fatal
        pass
    if not allow_remote:
        return None
    res = _nominatim(place, countries)
    _mem[key] = (res[0], res[1]) if res else None
    _cache_write(key, res)
    return _mem[key]


def nearest_distance(location_text: str, home: tuple[float, float] | None,
                     coords: tuple[float, float] | None = None) -> tuple[float | None, tuple[float, float] | None]:
    """Distance from home to the nearest of the listed locations."""
    if home is None:
        return None, coords
    if coords:
        return haversine(home, coords), coords
    best, best_c = None, None
    for place in split_locations(location_text):
        c = geocode(place)
        if c:
            d = haversine(home, c)
            if best is None or d < best:
                best, best_c = d, c
    return best, best_c
