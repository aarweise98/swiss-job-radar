"""Strengths and gaps of the profile, measured against the user's own job postings.

Per competence area two values (both 0–100 %):
  demand   – share of the relevant postings that ask for anything in this area
  coverage – share of the area's skills the profile has, each skill weighted by how often the postings
             ask for it (+1, so an area nobody asks for still shows the breadth of the profile)
High coverage = strength; high demand with low coverage = gap.
"""
import math
from collections import Counter
from html import escape

from sqlalchemy import select

from .db import Job, UserJob
from .scoring import SKILLS, skills_in

AREAS: list[tuple[str, list[str]]] = [
    ("Projekt- & Programmsteuerung", ["PMO", "Programmmanagement", "Portfoliomanagement", "Projektmanagement",
                                      "Governance", "Steering Committees", "Risikomanagement"]),
    ("Agile & Transformation", ["Agile/Scrum", "Change Management", "Transformation"]),
    ("BI & Reporting", ["Power BI", "Tableau/Qlik", "Business Intelligence", "KPI", "Datenmodellierung"]),
    ("Datenplattform & Cloud", ["Microsoft Fabric", "Databricks", "Azure", "Data Platform",
                                "Data Virtualization/Denodo", "ERP/CRM"]),
    ("Analyse & Programmierung", ["SQL", "Python", "Machine Learning/AI", "Szenario-Modellierung"]),
    ("Data Governance & Strategie", ["Data Governance", "Datenkatalog/Metadaten", "Data Strategy"]),
    ("Branche & Regulierung", ["Pharma", "Healthcare", "GxP/Regulatory", "Public Sector"]),
    ("Führung & Stakeholder", ["Leadership", "Stakeholder-Management", "Vendor Management",
                               "Budget/Finanzen", "Consulting"]),
]
assert {s for _, ss in AREAS for s in ss} <= set(SKILLS)

MARKET_SIZE = 150     # top postings by priority that define "your market"


def analyse(db, user_id: int, prof_skills: set[str]) -> dict | None:
    from .crawler import dedupe_key
    rows = db.scalars(select(UserJob).join(Job).where(
        UserJob.user_id == user_id, UserJob.language_ok.is_(True),
        UserJob.status.notin_(["ausgeblendet"])).order_by(UserJob.priority.desc())).all()
    seen, jobs = set(), []
    for uj in rows:
        if len(uj.job.description or "") < 200:
            continue
        k = dedupe_key(uj.job)
        if k in seen:
            continue
        seen.add(k)
        jobs.append(skills_in(f"{uj.job.title}\n{uj.job.description}"))
        if len(jobs) >= MARKET_SIZE:
            break
    if len(jobs) < 5:
        return None
    per_skill = Counter(s for js in jobs for s in js)
    n = len(jobs)
    areas = []
    for name, skills in AREAS:
        asked = sum(per_skill[s] + 1 for s in skills)
        have = sum(per_skill[s] + 1 for s in skills if s in prof_skills)
        demand = 100 * sum(1 for js in jobs if js & set(skills)) / n
        coverage = 100 * have / asked
        areas.append({"name": name, "demand": round(demand), "coverage": round(coverage),
                      "have": sorted(set(skills) & prof_skills), "missing": sorted(set(skills) - prof_skills)})
    pct = lambda c: round(100 * c / n)  # noqa: E731
    strengths = [(s, pct(c)) for s, c in per_skill.most_common() if s in prof_skills][:8]
    gaps = [(s, pct(c)) for s, c in per_skill.most_common() if s not in prof_skills and c >= 2][:8]
    titles = []
    for uj in rows:
        t = uj.job.title.strip()
        if t and t not in titles:
            titles.append(t)
        if len(titles) >= 30:
            break
    return {"n": n, "areas": areas, "strengths": strengths, "gaps": gaps, "titles": titles,
            "skills": [(s, pct(c)) for s, c in per_skill.most_common(25)]}


YOU, TARGET = "#1a9e78", "#d9701f"      # validated pair on white (OKLab ΔE 23.8, CVD 10.5)
RING_NAMES = {2: "Grundlagen", 4: "Praxis", 6: "Senior", 8: "Expertise", 10: "Spitze"}


def _fmt(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".").replace(".", ",")


SHORT = {"Projekt- & Programmsteuerung": "Projekte", "Agile & Transformation": "Agile", "BI & Reporting": "BI",
         "Datenplattform & Cloud": "Plattform", "Analyse & Programmierung": "Analyse",
         "Data Governance & Strategie": "Governance", "Branche & Regulierung": "Branche",
         "Führung & Stakeholder": "Führung"}


def render_svg(areas: list[dict], compact: bool = False) -> str:
    """Radar chart: dotted rings, a solid trace for the profile and a dashed trace for what the target jobs
    expect. Scale 0–10. Self-styled, no CSS needed. compact=True: phone layout with short labels."""
    w, h = (720, 600) if compact else (1000, 700)
    cx, cy, r = w / 2, h / 2 + 6, (175 if compact else 240)
    k = len(areas)

    def ang(i: int) -> float:
        return -math.pi / 2 + 2 * math.pi * i / k

    def pt(i: int, v: float) -> tuple[float, float]:
        return cx + r * v / 10 * math.cos(ang(i)), cy + r * v / 10 * math.sin(ang(i))

    o = [f'<svg xmlns="http://www.w3.org/2000/svg" class="scope-chart" viewBox="0 0 {w} {h}" role="img" font-family="Schibsted Grotesk, system-ui, sans-serif" '
         f'aria-label="Netzdiagramm: dein Niveau und das Niveau, das deine Zielstellen erwarten, je Kompetenzbereich, Skala 0 bis 10">',
         '<defs><radialGradient id="scopeBg" cx="50%" cy="48%" r="65%"><stop offset="0" stop-color="#eef7f3"/>'
         '<stop offset="1" stop-color="#ffffff"/></radialGradient>'
         '<filter id="glow" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="5"/></filter></defs>',
         f'<rect width="{w}" height="{h}" rx="18" fill="url(#scopeBg)" stroke="#dbe2e6"/>']
    for lvl in (2, 4, 6, 8, 10):
        ring = " ".join(f"{x:.1f},{y:.1f}" for x, y in (pt(i, lvl) for i in range(k)))
        dash = "2 6" if lvl == 10 else "1 5" if lvl != 6 else "4 4"
        width = 1.3 if lvl == 6 else 1
        o.append(f'<polygon points="{ring}" fill="none" stroke="#b9c8d0" stroke-width="{width}" stroke-dasharray="{dash}"/>')
    for i in range(k):
        x, y = pt(i, 10)
        o.append(f'<line x1="{cx:.1f}" y1="{cy:.1f}" x2="{x:.1f}" y2="{y:.1f}" stroke="#c9d5db" stroke-width=".9" stroke-dasharray="1 6"/>')
    req = " ".join(f"{x:.1f},{y:.1f}" for x, y in (pt(i, a["required"]) for i, a in enumerate(areas)))
    you = " ".join(f"{x:.1f},{y:.1f}" for x, y in (pt(i, a["level"]) for i, a in enumerate(areas)))
    o.append(f'<polygon points="{req}" fill="none" stroke="{TARGET}" stroke-width="2" stroke-dasharray="7 5" stroke-linejoin="round"/>')
    o.append(f'<polygon points="{you}" fill="none" stroke="{YOU}" stroke-width="8" opacity=".16" filter="url(#glow)"/>')
    o.append(f'<polygon points="{you}" fill="none" stroke="{YOU}" stroke-width="2.6" stroke-linejoin="round"/>')

    # ring names along the first gap between axes
    a_mid = ang(0) - math.pi / k
    for lvl, name in RING_NAMES.items():
        x = cx + r * lvl / 10 * math.cos(a_mid) * math.cos(math.pi / k)
        y = cy + r * lvl / 10 * math.sin(a_mid) * math.cos(math.pi / k)
        if compact and lvl not in (6, 10):
            continue
        o.append(f'<text x="{x + 4:.1f}" y="{y - 3:.1f}" fill="#6b7f8c" font-size="{20 if compact else 13}" letter-spacing=".02em" '
                 f'stroke="#ffffff" stroke-width="4" paint-order="stroke" stroke-linejoin="round">{lvl} {name}</text>')

    for i, a in enumerate(areas):
        tip = escape(f'{a["name"]}: du {_fmt(a["level"])} von 10, deine Zielstellen erwarten {_fmt(a["required"])}. '
                     f'{a.get("evidence", "")}')
        rx, ry = pt(i, a["required"])
        yx, yy = pt(i, a["level"])
        o.append(f'<g><title>{tip}</title>'
                 f'<circle cx="{rx:.1f}" cy="{ry:.1f}" r="4" fill="#ffffff" stroke="{TARGET}" stroke-width="2"/>'
                 f'<circle cx="{yx:.1f}" cy="{yy:.1f}" r="5.5" fill="{YOU}" stroke="#ffffff" stroke-width="2"/>'
                 f'<circle cx="{yx:.1f}" cy="{yy:.1f}" r="16" fill="transparent"/></g>')
        lx, ly = pt(i, 11.9 if compact else 11.4)
        c = math.cos(ang(i))
        anchor = "middle" if abs(c) < 0.25 else ("start" if c > 0 else "end")
        top = math.sin(ang(i)) < -0.9
        bottom = math.sin(ang(i)) > 0.9
        y0 = ly - 26 if top else ly + 8 if bottom else ly - 8
        gap = a["required"] - a["level"]
        marker = (f'<tspan fill="{TARGET}">▲ </tspan>' if gap >= 1.5 else "")
        if compact:
            o.append(f'<text x="{lx:.1f}" y="{ly + 9:.1f}" text-anchor="{anchor}" fill="#10202c" font-size="25" '
                     f'font-weight="650">{marker}{escape(SHORT.get(a["name"], a["name"]))}</text>')
            continue
        o.append(f'<text x="{lx:.1f}" y="{y0:.1f}" text-anchor="{anchor}" fill="#10202c" font-size="19" font-weight="620">'
                 f'{marker}{escape(a["name"])}</text>')
        o.append(f'<text x="{lx:.1f}" y="{y0 + 23:.1f}" text-anchor="{anchor}" fill="#586a78" font-size="16">du <tspan fill="#10202c" font-weight="650">{_fmt(a["level"])}</tspan>'
                 f'  ·  Ziel <tspan fill="#10202c" font-weight="650">{_fmt(a["required"])}</tspan></text>')
    o.append("</svg>")
    return "".join(o)
