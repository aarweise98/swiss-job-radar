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
COLORS = {"coverage": "#257de0", "demand": "#f47230"}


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
    return {"n": n, "areas": areas, "strengths": strengths, "gaps": gaps}


def render_svg(areas: list[dict], size: int = 560) -> str:
    w, h = size + 330, size
    cx, cy, r = w / 2, h / 2, size / 2 - 64
    k = len(areas)

    def pt(i: int, v: float) -> tuple[float, float]:
        a = -math.pi / 2 + 2 * math.pi * i / k
        return cx + r * v / 100 * math.cos(a), cy + r * v / 100 * math.sin(a)

    out = [f'<svg class="spider" viewBox="0 0 {w} {h}" role="img" '
           f'aria-label="Netzdiagramm: Nachfrage in deinen Stellen und Abdeckung durch dein Profil je Kompetenzbereich">']
    for lvl in (25, 50, 75, 100):
        ring = " ".join(f"{x:.1f},{y:.1f}" for x, y in (pt(i, lvl) for i in range(k)))
        out.append(f'<polygon class="grid" points="{ring}"/>')
        x, y = pt(0, lvl)
        out.append(f'<text class="tick" x="{x - 7:.1f}" y="{y + 12:.1f}" text-anchor="end">{lvl} %</text>')
    for i, a in enumerate(areas):
        x, y = pt(i, 100)
        out.append(f'<line class="axis" x1="{cx:.1f}" y1="{cy:.1f}" x2="{x:.1f}" y2="{y:.1f}"/>')
        lx, ly = pt(i, 116)
        c = math.cos(-math.pi / 2 + 2 * math.pi * i / k)
        anchor = "middle" if abs(c) < 0.2 else ("start" if c > 0 else "end")
        dy = -4 if ly < cy - r * 0.9 else (12 if ly > cy + r * 0.9 else 4)
        out.append(f'<text class="area" x="{lx:.1f}" y="{ly + dy:.1f}" text-anchor="{anchor}">{escape(a["name"])}</text>')
    for key in ("demand", "coverage"):
        poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in (pt(i, a[key]) for i, a in enumerate(areas)))
        out.append(f'<polygon class="series {key}" points="{poly}" stroke="{COLORS[key]}" fill="{COLORS[key]}"/>')
    for key in ("demand", "coverage"):
        for i, a in enumerate(areas):
            x, y = pt(i, a[key])
            tip = (f'{a["name"]}: in {a["demand"]} % deiner Stellen gefragt, '
                   f'Abdeckung durch dein Profil {a["coverage"]} %')
            out.append(f'<g class="dot"><circle cx="{x:.1f}" cy="{y:.1f}" r="12" fill="transparent"/>'
                       f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.5" fill="{COLORS[key]}" class="mark"/>'
                       f'<title>{escape(tip)}</title></g>')
    out.append("</svg>")
    return "".join(out)
