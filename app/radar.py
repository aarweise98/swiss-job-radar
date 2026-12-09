"""The radar picture on the sign-in page, centred on the user's home.

Positions are projected from real coordinates, so the picture works for
Basel, Zürich, Bern … alike. The browser remembers the last user's home in a
signed cookie, because nobody is signed in on the sign-in page.
"""
import math

from itsdangerous import BadSignature, URLSafeSerializer

from . import config

COOKIE = "jr_radar"
_ser = URLSafeSerializer(config.SECRET_KEY, salt="radar")

# name, lat, lon, weight (1 small – 3 large), country
PLACES = [
    ("Basel", 47.5596, 7.5886, 3, "CH"), ("Allschwil", 47.5507, 7.5360, 1, "CH"),
    ("Muttenz", 47.5229, 7.6450, 1, "CH"), ("Pratteln", 47.5214, 7.6936, 1, "CH"),
    ("Liestal", 47.4840, 7.7344, 2, "CH"), ("Reinach", 47.4935, 7.5911, 1, "CH"),
    ("Kaiseraugst", 47.5397, 7.7244, 1, "CH"), ("Bubendorf", 47.4459, 7.7376, 1, "CH"),
    ("Laufen", 47.4219, 7.4994, 1, "CH"), ("Rheinfelden", 47.5546, 7.7943, 2, "CH"),
    ("Lörrach", 47.6150, 7.6616, 2, "DE"), ("Weil am Rhein", 47.5935, 7.6213, 1, "DE"),
    ("Bad Säckingen", 47.5532, 7.9461, 1, "DE"), ("Waldshut", 47.6230, 8.2146, 1, "DE"),
    ("Müllheim", 47.8079, 7.6301, 1, "DE"), ("Freiburg", 47.9990, 7.8421, 3, "DE"),
    ("Konstanz", 47.6633, 9.1753, 2, "DE"), ("Mulhouse", 47.7508, 7.3359, 3, "FR"),
    ("Saint-Louis", 47.5900, 7.5600, 1, "FR"), ("Colmar", 48.0794, 7.3585, 2, "FR"),
    ("Aarau", 47.3925, 8.0444, 2, "CH"), ("Olten", 47.3499, 7.9033, 2, "CH"),
    ("Solothurn", 47.2088, 7.5323, 2, "CH"), ("Zofingen", 47.2877, 7.9455, 1, "CH"),
    ("Lenzburg", 47.3880, 8.1800, 1, "CH"), ("Brugg", 47.4818, 8.2084, 1, "CH"),
    ("Baden", 47.4733, 8.3059, 2, "CH"), ("Zürich", 47.3769, 8.5417, 3, "CH"),
    ("Schlieren", 47.3967, 8.4476, 1, "CH"), ("Dietikon", 47.4017, 8.4000, 1, "CH"),
    ("Kloten", 47.4515, 8.5849, 1, "CH"), ("Winterthur", 47.5001, 8.7238, 3, "CH"),
    ("Uster", 47.3471, 8.7209, 1, "CH"), ("Horgen", 47.2596, 8.5980, 1, "CH"),
    ("Wädenswil", 47.2290, 8.6720, 1, "CH"), ("Rapperswil", 47.2266, 8.8184, 1, "CH"),
    ("Zug", 47.1662, 8.5155, 2, "CH"), ("Baar", 47.1963, 8.5295, 1, "CH"),
    ("Rotkreuz", 47.1416, 8.4302, 1, "CH"), ("Luzern", 47.0502, 8.3093, 3, "CH"),
    ("Schaffhausen", 47.6970, 8.6340, 2, "CH"), ("Frauenfeld", 47.5570, 8.8980, 1, "CH"),
    ("St. Gallen", 47.4245, 9.3767, 3, "CH"), ("Bern", 46.9480, 7.4474, 3, "CH"),
    ("Biel", 47.1368, 7.2468, 2, "CH"), ("Thun", 46.7580, 7.6280, 2, "CH"),
    ("Fribourg", 46.8065, 7.1620, 2, "CH"), ("Neuchâtel", 46.9920, 6.9310, 2, "CH"),
    ("Lausanne", 46.5197, 6.6323, 3, "CH"), ("Visp", 46.2934, 7.8815, 1, "CH"),
    ("Bad Bellingen", 47.7319, 7.5466, 1, "DE"),
]

# the Rhine from Lake Constance to the Upper Rhine plain (approximate)
RHINE = [
    (47.660, 8.860), (47.690, 8.700), (47.697, 8.634), (47.640, 8.560), (47.577, 8.520),
    (47.568, 8.420), (47.587, 8.290), (47.610, 8.235), (47.620, 8.210), (47.560, 8.060),
    (47.553, 7.946), (47.555, 7.850), (47.555, 7.790), (47.538, 7.720), (47.553, 7.660),
    (47.562, 7.615), (47.565, 7.597), (47.585, 7.588), (47.610, 7.575), (47.660, 7.550),
    (47.720, 7.530), (47.800, 7.520), (47.950, 7.570), (48.100, 7.600),
]

DEFAULT = {"n": "Basel", "la": 47.5596, "lo": 7.5886, "i": 25, "m": 60}
R_MAX = 360  # px of the outer ring in the 840×840 view box


def cookie_value(name: str, lat: float, lon: float, ideal: float, mx: float) -> str:
    return _ser.dumps({"n": name[:60], "la": round(lat, 4), "lo": round(lon, 4),
                       "i": int(ideal), "m": int(mx)})


def from_cookie(value: str | None) -> dict:
    if not value:
        return dict(DEFAULT)
    try:
        d = _ser.loads(value)
        return {"n": str(d["n"]), "la": float(d["la"]), "lo": float(d["lo"]),
                "i": max(1, int(d["i"])), "m": max(5, int(d["m"]))}
    except (BadSignature, KeyError, TypeError, ValueError):
        return dict(DEFAULT)


def _km(lat0, lon0, lat, lon):
    return ((lon - lon0) * 111.32 * math.cos(math.radians(lat0)), -(lat - lat0) * 111.2)


def build(home: dict) -> dict:
    lat0, lon0 = home["la"], home["lo"]
    mx = max(15, min(250, home["m"]))
    ideal = max(1, min(home["i"], mx))
    s = R_MAX / mx                                  # px per km
    pts = []
    for name, lat, lon, w, country in PLACES:
        dx, dy = _km(lat0, lon0, lat, lon)
        d = math.hypot(dx, dy)
        if d > mx * 1.17:
            continue
        pts.append({"name": name, "x": round(dx * s, 1), "y": round(dy * s, 1), "d": d,
                    "w": w, "country": country})
    centre = min(pts, key=lambda p: p["d"]) if pts else None
    swiss = bool(centre and centre["d"] < 4 and centre["country"] == "CH")
    dots, labels = [], []
    for p in sorted(pts, key=lambda p: (-p["w"], p["d"])):
        if p["d"] < 2.5:          # the home itself
            continue
        fade = 1.0 if p["d"] <= ideal else 0.6 if p["d"] <= mx else 0.25
        dots.append({"x": p["x"], "y": p["y"], "r": 3 + 1.5 * p["w"], "o": fade})
        far_enough = all(math.hypot(p["x"] - l["x"], p["y"] - l["y"]) > 78 for l in labels)
        clear_of_home = math.hypot(p["x"], p["y"]) > 70
        clear_of_text = p["y"] < 0.42 * R_MAX   # the headline covers the lower part of the scope
        if len(labels) < 7 and far_enough and clear_of_home and clear_of_text and p["d"] <= mx * 1.05 and p["w"] >= 2:
            labels.append({"x": p["x"], "y": p["y"], "name": p["name"]})
    rhine = " L ".join(f"{round(dx * s, 1)} {round(dy * s, 1)}"
                       for dx, dy in (_km(lat0, lon0, la, lo) for la, lo in RHINE))
    basel_d = math.hypot(*_km(lat0, lon0, 47.5596, 7.5886))
    return {
        "name": home["n"], "swiss": swiss, "dots": dots, "labels": labels,
        "rhine": "M " + rhine,
        "rings": [{"r": round(ideal * s, 1), "label": f"{ideal} km",
                   "lx": round(-ideal * s - 6, 1), "ly": -6, "anchor": "end"},
                  {"r": R_MAX, "label": f"{mx} km", "lx": 6, "ly": -R_MAX - 8, "anchor": "start"}],
        "headline": ("Stellen im Dreiländereck, sortiert nach Passung und Weg." if basel_d < 35
                     else f"Stellen rund um {home['n']}, sortiert nach Passung und Weg."),
    }
