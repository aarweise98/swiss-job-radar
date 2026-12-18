"""Map of the filtered jobs in the style of the sign-in scope: home in the centre, rings for the radius,
the Rhine and a few towns for orientation, one marker per place sized by the number of jobs."""
import math
import re
from html import escape

from .radar import PLACES, RHINE

R = 380            # px of the outer ring in the 1000×1000 view box (centre at 0,0)
FIT_COLORS = [(70, "#22b88d"), (50, "#7fcfb2"), (0, "#5d7f96")]   # strong · medium · weak fit


def _km(lat0, lon0, lat, lon):
    return ((lon - lon0) * 111.32 * math.cos(math.radians(lat0)), -(lat - lat0) * 111.2)


def _cached_place(location_text: str, home) -> tuple[float, float] | None:
    """Nearest listed place from the geocode cache only (no network calls while rendering)."""
    from .geo import geocode, haversine, split_locations
    best = None
    for place in split_locations(location_text or ""):
        c = geocode(place, allow_remote=False)
        if c and (best is None or haversine(home, c) < haversine(home, best)):
            best = c
    return best


def _fit(uj) -> float:
    return uj.ai_fit if uj.ai_fit is not None else uj.fit


def _nice(km: float) -> int:
    for step in (10, 20, 25, 50, 100):
        if km <= step * 5:
            return int(math.ceil(km / step) * step)
    return int(math.ceil(km / 100) * 100)


def build(home: tuple[float, float] | None, home_name: str, swiss_home: bool, ideal: float, max_km: float | None,
          items: list) -> dict | None:
    if not home:
        return None
    lat0, lon0 = home
    pts = []
    no_place = 0
    for rep, others in items:
        j = rep.job
        c = (j.lat, j.lon) if j.lat is not None and j.lon is not None else _cached_place(j.location_text, home)
        if not c:
            no_place += 1
            continue
        dx, dy = _km(lat0, lon0, *c)
        pts.append((rep, dx, dy, math.hypot(dx, dy)))
    far = max((p[3] for p in pts), default=ideal)
    mx = max_km if max_km else min(250.0, far)
    mx = _nice(max(mx, ideal * 1.2, 10))
    s = R / mx

    # group by place (≈1.5 km)
    clusters: dict[tuple[int, int], dict] = {}
    for rep, dx, dy, d in pts:
        if d > mx * 1.05:
            continue
        key = (round(dx / 2), round(dy / 2))
        c = clusters.setdefault(key, {"jobs": [], "x": 0.0, "y": 0.0, "d": d,
                                      "place": re.sub(r"^\d{4,5}\s+", "", (rep.job.location_text or "").split(",")[0].strip())})
        c["jobs"].append(rep)
        c["x"] += dx
        c["y"] += dy
    out = []
    for c in clusters.values():
        n = len(c["jobs"])
        c["jobs"].sort(key=lambda u: -u.priority)
        best = max(_fit(u) for u in c["jobs"])
        color = next(col for lim, col in FIT_COLORS if best >= lim)
        out.append({"x": round(c["x"] / n * s, 1), "y": round(c["y"] / n * s, 1), "n": n, "best": round(best),
                    "r": round(12 + 4.5 * math.sqrt(n - 1), 1), "color": color, "place": c["place"],
                    "km": round(c["d"]), "jobs": c["jobs"], "top": c["jobs"][0].priority})
    out.sort(key=lambda c: -c["top"])
    for i, c in enumerate(out):
        c["k"] = i

    towns = []
    for name, la, lo, w, _ in PLACES:
        dx, dy = _km(lat0, lon0, la, lo)
        d = math.hypot(dx, dy)
        if 3 < d <= mx * 1.02:
            near_home = math.hypot(dx * s, dy * s) <= 60
            towns.append({"name": name, "x": round(dx * s, 1), "y": round(dy * s, 1), "minor": w < 2 or near_home})
    rhine = "M " + " L ".join(f"{round(dx * s, 1)} {round(dy * s, 1)}"
                              for dx, dy in (_km(lat0, lon0, la, lo) for la, lo in RHINE))
    rings = sorted({round(ideal), int(round(mx / 2 / 10) * 10) or round(mx / 2), mx})
    return {"svg": _svg(out, towns, rhine, rings, s, home_name, swiss_home), "clusters": out,
            "max_km": mx, "no_place": no_place, "shown": sum(c["n"] for c in out)}


def _svg(clusters, towns, rhine, rings, s, home_name, swiss_home) -> str:
    """Elements with class "fix" keep their on-screen size when the map is zoomed (see app.js)."""
    ns = 'vector-effect="non-scaling-stroke"'
    o = ['<svg xmlns="http://www.w3.org/2000/svg" class="jobmap" viewBox="-500 -500 1000 1000" role="img" '
         'font-family="Schibsted Grotesk, system-ui, sans-serif" aria-label="Karte der Stellen rund um deinen Wohnort">',
         '<defs><radialGradient id="mapBg" r=".75"><stop offset="0" stop-color="#163a54"/>'
         '<stop offset="1" stop-color="#0f2a3d"/></radialGradient></defs>',
         '<rect class="mapbg" x="-5000" y="-5000" width="10000" height="10000" fill="url(#mapBg)"/>',
         f'<path d="{rhine}" fill="none" stroke="#4f86ad" stroke-width="3.2" stroke-linecap="round" '
         f'stroke-linejoin="round" opacity=".7" {ns}/>',
         f'<line x1="-480" y1="0" x2="480" y2="0" stroke="#2d5573" stroke-width=".8" stroke-dasharray="1 7" {ns}/>',
         f'<line x1="0" y1="-480" x2="0" y2="480" stroke="#2d5573" stroke-width=".8" stroke-dasharray="1 7" {ns}/>']
    for km in rings:
        rr = km * s
        dash = "2 6" if km == rings[-1] else "none"
        o.append(f'<circle r="{rr:.1f}" fill="none" stroke="#2d5573" stroke-width="1.2" stroke-dasharray="{dash}" {ns}/>')
        x, y = -rr * .707, -rr * .707
        o.append(f'<g class="fix" data-x="{x:.1f}" data-y="{y:.1f}" transform="translate({x:.1f} {y:.1f})">'
                 f'<text x="-6" y="-6" text-anchor="end" fill="#7fa3bb" font-size="13">{km} km</text></g>')
    for t in towns:
        o.append(f'<g class="fix town{" minor" if t["minor"] else ""}" data-x="{t["x"]}" data-y="{t["y"]}" transform="translate({t["x"]} {t["y"]})">'
                 f'<circle r="2.4" fill="#6f93ab"/><text x="6" y="-6" fill="#9fbccd" font-size="14">{escape(t["name"])}</text></g>')
    home = ('<rect x="-11" y="-11" width="22" height="22" rx="3" fill="#da291c"/>'
            '<path d="M -2.5 -7 h 5 v 4.5 h 4.5 v 5 h -4.5 v 4.5 h -5 v -4.5 h -4.5 v -5 h 4.5 z" fill="#fff"/>'
            if swiss_home else '<circle r="12" fill="none" stroke="#fff" stroke-width="2.5"/><circle r="5" fill="#fff"/>')
    o.append(f'<g class="fix" data-x="0" data-y="0">{home}'
             f'<text x="18" y="32" fill="#fff" font-size="16" font-weight="650">{escape(home_name)}</text></g>')
    for c in sorted(clusters, key=lambda c: c["n"]):      # big markers below small ones
        tip = f'{c["place"]}: {c["n"]} Stelle{"n" if c["n"] > 1 else ""}, bester Fit {c["best"]} %, {c["km"]} km'
        o.append(f'<g class="fix mk" data-k="{c["k"]}" data-x="{c["x"]}" data-y="{c["y"]}" '
                 f'transform="translate({c["x"]} {c["y"]})" tabindex="0" role="button" aria-label="{escape(tip)}">'
                 f'<title>{escape(tip)}</title>'
                 f'<circle r="{c["r"] + 10}" fill="transparent"/>'
                 f'<circle class="dot" r="{c["r"]}" fill="{c["color"]}" stroke="#0f2a3d" stroke-width="2"/>'
                 + (f'<text y="5.5" text-anchor="middle" fill="#0f2a3d" font-size="15" font-weight="700">{c["n"]}</text>'
                    if c["n"] > 1 else "")
                 + '</g>')
    o.append("</svg>")
    return "".join(o)
