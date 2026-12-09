"""Application funnel as a Sankey diagram (server-rendered SVG).

Each posting's path is derived from its status history plus its current status:
found → reviewed (interesting / hidden / not yet looked at) → applied → interview → offer,
with rejections and open ends at each stage.
"""
from xml.sax.saxutils import escape

ORDER = ["neu", "interessant", "beworben", "interview", "angebot"]

# node: (label, column, colour role)
NODES = {
    "gefunden":    ("Gefunden", 0, "neutral"),
    "ungesichtet": ("Nicht gesichtet", 1, "muted"),
    "ausgeblendet": ("Ausgeblendet", 1, "muted"),
    "interessant": ("Interessant", 1, "active"),
    "merkliste":   ("Auf der Merkliste", 2, "muted"),
    "verworfen":   ("Verworfen", 2, "muted"),
    "beworben":    ("Beworben", 2, "active"),
    "wartet":      ("Warte auf Antwort", 3, "muted"),
    "interview":   ("Interview", 3, "positive"),
    "improzess":   ("Im Prozess", 4, "muted"),
    "angebot":     ("Angebot", 4, "positive"),
    "absage":      ("Absage", 4, "negative"),
}
COLORS = {"neutral": "#5b6b77", "muted": "#a9b4bc", "active": "#257de0",
          "positive": "#00b894", "negative": "#ec4647"}


def path_for(history: list, current: str) -> list[str]:
    reached = {h.get("s") for h in (history or []) if isinstance(h, dict)} | {current}
    p = ["gefunden"]
    applied = bool(reached & {"beworben", "interview", "angebot"})
    if "interessant" in reached:
        p.append("interessant")
    elif not applied:
        p.append({"ausgeblendet": "ausgeblendet", "abgesagt": "ausgeblendet"}.get(current, "ungesichtet"))
        return p
    if not applied:
        p.append({"ausgeblendet": "verworfen", "abgesagt": "verworfen"}.get(current, "merkliste"))
        return p
    p.append("beworben")
    if "interview" in reached or "angebot" in reached:
        p.append("interview")
        p.append({"angebot": "angebot", "abgesagt": "absage", "ausgeblendet": "absage"}.get(current, "improzess"))
    else:
        p.append("absage" if current in ("abgesagt", "ausgeblendet") else "wartet")
    return p


def flows(rows: list[tuple[list, str]], include_unseen: bool = False) -> tuple[dict, dict]:
    links: dict[tuple[str, str], int] = {}
    totals: dict[str, int] = {}
    for history, current in rows:
        p = path_for(history, current)
        if not include_unseen and p[-1] == "ungesichtet":
            continue
        for n in p:
            totals[n] = totals.get(n, 0) + 1
        for a, b in zip(p, p[1:]):
            links[(a, b)] = links.get((a, b), 0) + 1
    return links, totals


def render_svg(links: dict, totals: dict, width: int = 1000, height: int = 440) -> str:
    if not totals:
        return ""
    pad_x, node_w, gap = 140, 14, 18
    cols = {}
    for n in totals:
        cols.setdefault(NODES[n][1], []).append(n)
    ncol = max(cols) + 1
    order = list(NODES)
    for c in cols:
        cols[c].sort(key=order.index)
    max_col_total = max(sum(totals[n] for n in ns) + 0 for ns in cols.values())
    usable = height - 40 - gap * (max(len(ns) for ns in cols.values()) - 1)
    k = usable / max(1, max_col_total)                      # px per posting
    xstep = (width - 2 * pad_x - node_w) / max(1, ncol - 1)
    pos = {}
    for c, ns in cols.items():
        col_h = sum(totals[n] * k for n in ns) + gap * (len(ns) - 1)
        y = 20 + (height - 40 - col_h) / 2
        for n in ns:
            h = max(2.0, totals[n] * k)
            pos[n] = [pad_x + c * xstep, y, h, 0.0, 0.0]          # x, y, h, out-offset, in-offset
            y += h + gap
    parts = [f'<svg class="sankey" viewBox="0 0 {width} {height}" role="img" '
             f'aria-label="Sankey-Diagramm des Bewerbungsverlaufs">']
    # band offsets: leave each node in the order of the targets' height, enter in the order of the sources'
    out_off, in_off = {}, {}
    for n in pos:
        y = pos[n][1]
        for (a, b), v in sorted(((l, v) for l, v in links.items() if l[0] == n), key=lambda lv: pos[lv[0][1]][1]):
            out_off[(a, b)] = y
            y += v * k
    for n in pos:   # enter in the order the bands leave their sources → fewest crossings
        y = pos[n][1]
        for (a, b), v in sorted(((l, v) for l, v in links.items() if l[1] == n), key=lambda lv: out_off[lv[0]]):
            in_off[(a, b)] = y
            y += v * k
    for (a, b), v in sorted(links.items(), key=lambda kv: -kv[1]):
        t = v * k
        y0, y1 = out_off[(a, b)] + t / 2, in_off[(a, b)] + t / 2
        x0, x1 = pos[a][0] + node_w, pos[b][0]
        mx = (x0 + x1) / 2
        color = COLORS[NODES[b][2]]
        tip = f"{NODES[a][0]} → {NODES[b][0]}: {v}"
        parts.append(f'<path class="link" d="M{x0:.1f},{y0:.1f} C{mx:.1f},{y0:.1f} {mx:.1f},{y1:.1f} {x1:.1f},{y1:.1f}" '
                     f'stroke="{color}" stroke-width="{max(1.5, t):.1f}" fill="none"><title>{escape(tip)}</title></path>')
    for n, (x, y, h, _, _) in pos.items():
        label, col, role = NODES[n]
        color = COLORS[role]
        anchor, tx = ("end", x - 8) if col == 0 else ("start", x + node_w + 8)
        parts.append(f'<g class="node"><rect x="{x:.1f}" y="{y:.1f}" width="{node_w}" height="{h:.1f}" rx="3" fill="{color}">'
                     f'<title>{escape(label)}: {totals[n]}</title></rect>'
                     f'<text x="{tx:.1f}" y="{y + h / 2:.1f}" text-anchor="{anchor}" dominant-baseline="middle">'
                     f'<tspan class="lbl">{escape(label)}</tspan> <tspan class="val">{totals[n]}</tspan></text></g>')
    parts.append("</svg>")
    return "".join(parts)


def kpis(totals: dict) -> dict:
    applied = totals.get("beworben", 0)
    interviews = totals.get("interview", 0)
    return {
        "found": totals.get("gefunden", 0),
        "applied": applied,
        "interviews": interviews,
        "offers": totals.get("angebot", 0),
        "rejections": totals.get("absage", 0),
        "waiting": totals.get("wartet", 0) + totals.get("improzess", 0),
        "interview_rate": round(100 * interviews / applied) if applied else None,
    }
