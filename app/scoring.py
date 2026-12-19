"""Heuristic fit score (0–100) and distance-weighted priority.

The heuristic runs on every job without any AI cost. With an API key the
user can additionally ask the AI for an assessment, which is shown next to it.
"""
import re

from .textutil import norm, required_languages

# canonical skill -> regex alternatives (on normalised text)
SKILLS: dict[str, list[str]] = {
    "PMO": [r"\bpmo\b", r"project management office", r"programme? management office"],
    "Programmmanagement": [r"\bprogramm?e?s? (manag|lead|governance|delivery)", r"\bprogrammleit",
                           r"\bprogram (&|and) (pmo|portfolio|analytics)", r"transformation programm?e?s?"],
    "Portfoliomanagement": [r"portfolio (management|manager|governance|steuerung)", r"projektportfolio", r"\bppm\b"],
    "Projektmanagement": [r"project manag", r"projektleit", r"projektmanag", r"\bprince2\b", r"\bpmp\b"],
    "Governance": [r"\bgovernance\b"],
    "Steering Committees": [r"steering ?committee", r"steerco", r"lenkungsausschuss"],
    "Risikomanagement": [r"risk regist", r"risk manag", r"risikomanag", r"raid\b"],
    "Stakeholder-Management": [r"stakeholder"],
    "Agile/Scrum": [r"\bscrum\b", r"\bagile\b", r"\bagil", r"\bsafe\b", r"product owner", r"\bpspo\b", r"\bpsm\b"],
    "Change Management": [r"change management", r"veranderungsmanag"],
    "Transformation": [r"transformation"],
    "Power BI": [r"power ?bi"],
    "Microsoft Fabric": [r"microsoft fabric", r"\bfabric\b"],
    "Databricks": [r"databricks", r"unity catalog", r"delta lake", r"lakehouse"],
    "Azure": [r"\bazure\b"],
    "SQL": [r"\bsql\b"],
    "Python": [r"\bpython\b"],
    "Tableau/Qlik": [r"tableau", r"qlik"],
    "Datenmodellierung": [r"data model", r"datenmodell", r"semantic model", r"\bdax\b", r"star schema", r"sternschema",
                          r"dimensional model", r"single source of truth"],
    "Business Intelligence": [r"business intelligence", r"\bbi\b", r"reporting", r"dashboard"],
    "KPI": [r"\bkpis?\b", r"scorecard", r"kennzahl"],
    "Data Governance": [r"data governance", r"datengovernance", r"data ownership", r"data steward", r"data quality", r"datenqualit"],
    "Datenkatalog/Metadaten": [r"data catalog", r"datenkatalog", r"metadat", r"unity catalog", r"purview", r"collibra",
                               r"alation", r"data lineage", r"datenherkunft"],
    "Data Strategy": [r"data strateg", r"datenstrateg", r"data & ai strateg", r"ai strateg"],
    "Data Platform": [r"data platform", r"datenplattform", r"lakehouse", r"data warehouse", r"\bdwh\b",
                      r"databricks", r"microsoft fabric", r"snowflake", r"unity catalog", r"synapse"],
    "Data Virtualization/Denodo": [r"denodo", r"data virtuali"],
    "Machine Learning/AI": [r"machine learning", r"\bml\b", r"artificial intelligence", r"\bki\b", r"\bai\b", r"genai"],
    "Szenario-Modellierung": [r"scenario", r"szenari", r"forecast", r"sensitivit"],
    "ERP/CRM": [r"\berp\b", r"\bcrm\b", r"dynamics 365", r"\bsap\b"],
    "Pharma": [r"pharma", r"biotech", r"life science", r"drug ", r"clinical"],
    "Healthcare": [r"healthcare", r"health care", r"gesundheit", r"hospital", r"spital", r"medtech", r"medical device"],
    "GxP/Regulatory": [r"\bgxp\b", r"\bgmp\b", r"regulat", r"compliance", r"csv\b", r"validation"],
    "Public Sector": [r"public sector", r"offentliche verwaltung", r"verwaltung", r"\bkanton", r"behorde", r"government",
                      r"tax office", r"steuerverwaltung", r"finanzamt", r"landesamt", r"public administration"],
    "Consulting": [r"consult", r"beratung", r"berater"],
    "Vendor Management": [r"vendor", r"lieferant", r"external partner", r"outsourc"],
    "Budget/Finanzen": [r"budget", r"business case", r"cost", r"capex"],
    "Leadership": [r"\blead\b", r"leadership", r"fuhrung", r"people manag"],
}

DOMAIN_WORDS = {
    "pharma": [r"pharma", r"biotech", r"life science", r"drug", r"clinical", r"medicine"],
    "healthcare": [r"healthcare", r"health care", r"gesundheit", r"hospital", r"spital", r"medtech", r"patient"],
    "public sector": [r"public sector", r"verwaltung", r"\bkanton", r"behorde", r"government", r"bund\b", r"stadt "],
    "finance": [r"bank", r"insurance", r"versicherung", r"financial services"],
    "consulting": [r"consult", r"beratung"],
}

SENIORITY_LEVEL = {"junior": 1, "mid": 2, "senior": 3, "lead": 4, "director": 5}
_TITLE_LEVEL = [
    (r"\b(intern|praktik|werkstudent|trainee|lernend|apprenti)", 0),
    (r"\bjunior\b", 1),
    (r"\bsenior\b|\bsr\.?\b|\bexpert\b|\bspezialist", 3),
    (r"\blead\b|\bleiter|\bleitung|\bhead\b|\bmanager\b|\bprincipal\b", 4),
    (r"associate director", 4),
    (r"\bdirector\b|\bdirektor", 5),
    (r"\bvp\b|vice president|\bchief\b|\bcxo\b|\bcio\b|\bcdo\b|senior director|global head", 6),
]

SYNONYMS = {
    "programme": "program", "programm": "program", "projekt": "project", "projektleiter": "project manager",
    "leiter": "lead", "leiterin": "lead", "leitung": "lead", "head": "lead", "verantwortlicher": "lead",
    "analyst": "analytics", "analytik": "analytics", "analysis": "analytics", "daten": "data",
    "berater": "consultant", "beraterin": "consultant", "beratung": "consultant", "bi": "business intelligence",
    "pmo": "pmo", "portfolio": "portfolio", "governance": "governance",
}
_STOPWORDS = {"m", "w", "d", "f", "a", "x", "all", "and", "und", "of", "the", "in", "for", "mit",
              "100", "80", "60", "die", "der", "das", "genders", "alle"}


def _tokens(text: str) -> list[str]:
    toks = re.findall(r"[a-z0-9&]+", norm(text))
    out = []
    for t in toks:
        if t in _STOPWORDS or t.isdigit():
            continue
        out.append(SYNONYMS.get(t, t))
    return out


def skills_in(text: str) -> set[str]:
    t = norm(text)
    return {name for name, pats in SKILLS.items() if any(re.search(p, t) for p in pats)}


def title_level(title: str) -> int | None:
    t = norm(title)
    if re.search(_TITLE_LEVEL[0][0], t):
        return 0
    t = t.replace("associate director", "assocdir").replace("senior director", "seniordirector")
    levels = [lvl for pat, lvl in _TITLE_LEVEL[1:] if re.search(pat, t)]
    if "assocdir" in t:
        levels.append(4)
    if "seniordirector" in t:
        levels.append(6)
    return max(levels) if levels else None


def required_years(text: str) -> int | None:
    t = norm(text)
    nums = [int(m.group(1)) for m in re.finditer(r"(\d{1,2})\s*\+?\s*(?:-\s*\d+\s*)?(?:years|yrs|jahre|jahren)", t)]
    nums = [n for n in nums if 0 < n <= 30]
    return max(nums) if nums else None


_GENERIC = {"lead", "manager", "senior", "director", "specialist", "consultant", "officer", "expert",
            "associate", "principal", "global", "junior", "team", "management", "owner", "business",
            "head", "development", "digital", "international", "regional"}


def _wsum(tokens) -> float:
    return sum(0.3 if t in _GENERIC else 1.0 for t in tokens)


def title_match(title: str, target_roles: list[str], search_terms: list[str]) -> float:
    """1.0 = a target role appears in the title. Generic words (lead, manager …) count little;
    plain search terms count at most 0.7."""
    tt = set(_tokens(title))
    if not tt:
        return 0.0
    best = 0.0
    for weight, roles in ((1.0, target_roles), (0.7, search_terms)):
        for role in roles:
            rt = set(_tokens(role))
            if not rt:
                continue
            if weight == 1.0 and norm(role) in norm(title):
                return 1.0
            overlap = _wsum(rt & tt) / _wsum(rt)
            best = max(best, overlap * weight)
    return round(best, 3)


def title_relevant(title: str, cfg: dict) -> bool:
    """Cheap pre-filter before loading details: does the title fit at all?"""
    t = norm(title)
    if any(norm(x) in t for x in cfg.get("exclude_keywords", []) if x.strip()):
        return False
    if title_level(title) == 0:
        return False
    if title_match(title, cfg.get("target_roles", []), cfg.get("search_terms", [])) >= 0.5:
        return True
    keywords = {"pmo", "program", "portfolio", "project", "data", "analytics", "business intelligence",
                "governance", "transformation", "product owner", "power", "reporting", "consultant",
                "digital", "insights", "strategy", "operations excellence", "performance"}
    toks = " ".join(_tokens(title))
    return any(k in toks for k in keywords)


def profile_skills(profile_text: str, cfg: dict) -> set[str]:
    s = skills_in(profile_text)
    for extra in cfg.get("extra_skills", []):
        s |= skills_in(extra) or ({extra.strip()} if extra.strip() else set())
    return s


def compute_fit(job_title: str, job_text: str, profile_text: str, cfg: dict,
                prof_skills: set[str] | None = None, sim: float | None = None,
                calib: list[float] | None = None) -> tuple[float, dict]:
    """sim: text similarity profile↔posting, 0–1 (normalised per user); calib: learned weights (calibrate.py)."""
    full = f"{job_title}\n{job_text}"
    p_sk = prof_skills if prof_skills is not None else profile_skills(profile_text, cfg)
    j_sk = skills_in(full)
    matched = sorted(j_sk & p_sk)
    missing = sorted(j_sk - p_sk)
    has_desc = len(job_text) > 200
    coverage = (len(matched) / max(len(j_sk), 5)) if j_sk else 0.3

    t_score = title_match(job_title, cfg.get("target_roles", []), cfg.get("search_terms", []))

    # domain
    jn = norm(full)
    user_domains = [d.lower() for d in cfg.get("domains", [])]
    job_domains = [d for d, pats in DOMAIN_WORDS.items() if any(re.search(p, jn) for p in pats)]
    if not job_domains:
        d_score = 0.5
    elif any(d in user_domains for d in job_domains):
        d_score = 1.0
    else:
        d_score = 0.35

    # seniority: title level vs. own level, required years vs. own years
    user_lvl = SENIORITY_LEVEL.get(cfg.get("seniority", "senior"), 3)
    lvl = title_level(job_title)
    s_score = 1.0
    if lvl is not None:
        gap = lvl - user_lvl
        if gap >= 3:
            s_score = 0.35
        elif gap == 2:
            s_score = 0.65
        elif gap <= -2:
            s_score = 0.6
    yrs = required_years(job_text)
    user_years = int(cfg.get("years_experience") or 0)
    if yrs and user_years:
        diff = yrs - user_years
        s_score *= 1.0 if diff <= 1 else 0.75 if diff <= 3 else 0.5
    # hard formal requirement the profile lacks
    pn = norm(profile_text)
    req_flags = []
    if re.search(r"\b(phd|ph\.d|doctorate|doktorat|promotion)\b", jn) and not re.search(r"\b(phd|ph\.d|doctor|dr\.|promotion)", pn):
        req_flags.append("PhD")
        s_score *= 0.75

    features = {"cov": round(coverage, 3), "title": round(t_score, 3), "domain": round(d_score, 3),
                "sim": round(sim, 3) if sim is not None else None, "sen": round(s_score, 3)}
    if has_desc and calib and sim is not None:
        from .calibrate import predict
        fit = 100 * predict(calib, features)
    else:
        if has_desc and sim is not None:
            # keywords alone are too generous: the posting's whole vocabulary has to fit the profile too
            base = 0.22 * coverage + 0.30 * t_score + 0.13 * d_score + 0.35 * sim
            if t_score < 0.35:
                base *= 0.6
        elif has_desc:
            base = 0.40 * coverage + 0.35 * t_score + 0.25 * d_score
            if t_score < 0.35:      # the role itself is something else (e.g. sales, engineering)
                base *= 0.7
        else:  # only a title is known (e.g. some list-only sources)
            base = 0.10 * 0.5 + 0.65 * t_score + 0.25 * d_score
        fit = 100 * base * (0.5 + 0.5 * s_score)

    langs = set(cfg.get("languages", ["de", "en"]))
    req = required_languages(full) - langs
    if req:
        fit *= 0.45

    details = {
        "matched": matched, "missing": missing,
        "coverage": round(coverage, 2), "title": round(t_score, 2),
        "domain": round(d_score, 2), "seniority": round(s_score, 2),
        "required_years": yrs, "domains": job_domains,
        "extra_languages": sorted(req), "title_only": not has_desc, "formal": req_flags,
        "features": features, "similarity": features["sim"], "calibrated": bool(has_desc and calib and sim is not None),
    }
    return round(max(0.0, min(100.0, fit)), 1), details


def distance_factor(distance_km: float | None, cfg: dict) -> float:
    if distance_km is None:
        return 0.7
    ideal = float(cfg.get("ideal_radius_km", 25) or 25)
    mx = float(cfg.get("max_radius_km", 120) or 120)
    if distance_km <= ideal:
        return 1.0
    if distance_km >= mx:
        return 0.2
    return 1.0 - 0.6 * (distance_km - ideal) / max(1.0, mx - ideal)


def priority(fit: float, ai_fit: float | None, distance_km: float | None, cfg: dict) -> float:
    base = ai_fit if ai_fit is not None else fit
    return round(base * distance_factor(distance_km, cfg), 1)
