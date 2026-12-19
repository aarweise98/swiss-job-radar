from types import SimpleNamespace

from app import salary


def _js():
    # 1 year × 2 regions × 2 groups × 2 ages × 1 sex × 5 percentiles
    ids = ["Jahr", "Grossregion", "Berufsgruppe", "Lebensalter", "Geschlecht", "Zentralwert und andere Perzentile"]
    cats = {
        "Jahr": {"index": {"2024": 0}, "label": {"2024": "2024"}},
        "Grossregion": {"index": {"-1": 0, "3": 1}, "label": {"-1": "Schweiz", "3": "Nordwestschweiz"}},
        "Berufsgruppe": {"index": {"24": 0, "25": 1}, "label": {"24": "> 24", "25": "> 25"}},
        "Lebensalter": {"index": {"-1": 0, "1": 1}, "label": {"-1": "Total", "1": "<=29"}},
        "Geschlecht": {"index": {"-1": 0}, "label": {"-1": "Total"}},
        "Zentralwert und andere Perzentile": {"index": {"1": 0, "2": 1, "3": 2, "4": 3, "5": 4},
                                              "label": {"1": "Zentralwert", "2": "P10", "3": "P25", "4": "P75", "5": "P90"}},
    }
    vals = []
    for r in (0, 1):
        for g in (0, 1):
            for a in (0, 1):
                base = 9000 + 1000 * r + 500 * g - 1500 * a
                vals += [base, base - 3000, base - 1500, base + 2000, base + 4000]   # median, P10, P25, P75, P90
    return {"id": ids, "size": [1, 2, 2, 2, 1, 5], "dimension": {d: {"category": c} for d, c in cats.items()},
            "value": vals}


def test_parse_and_band(monkeypatch):
    data = salary._parse(_js())
    assert data["year"] == "2024"
    assert data["v"]["3"]["24"]["-1"] == [7000, 8500, 10000, 12000, 14000]
    monkeypatch.setattr(salary, "_data", data)
    job = SimpleNamespace(title="Senior PMO Consultant", lat=47.56, lon=7.59)
    b = salary.band(job)
    assert b["region"] == "Nordwestschweiz" and b["group"] == "24" and b["p50"] == 10000
    assert salary.band(job, age="1")["p50"] == 8500
    assert salary.band(SimpleNamespace(title="Data Engineer", lat=None, lon=None))["region"] == "Schweiz"
    assert salary.short_year(b) == "CHF 102–144k"


def test_groups_and_posted():
    assert salary.group_for("Head of Data & Analytics") == "13"
    assert salary.group_for("Lead PMO 100%") == "24"
    assert salary.group_for("Head of Marketing") == "12"
    assert salary.group_for("Senior Data Engineer (Databricks)") == "25"
    assert salary.posted("Salär: CHF 120'000 – 140'000 plus Bonus") == "CHF 120'000 bis 140'000 pro Jahr"
    assert salary.posted("CHF 110k-130k") == "CHF 110'000 bis 130'000 pro Jahr"
    assert salary.posted("Spesen CHF 50.- bis 100.-") is None
    assert salary.posted("Expected Annual Base Salary Range for role: CHF 122,500 to CHF 227,500") == \
        "CHF 122'500 bis 227'500 pro Jahr"
    assert salary.posted("Salary 110'000 - 130'000 CHF plus bonus") == "CHF 110'000 bis 130'000 pro Jahr"
    assert salary.posted_range("CHF 9'500 – 11'000 pro Monat")["yearly"] is False
    assert salary.region_for(47.38, 8.54) == "4" and salary.region_for(46.0, 8.95) == "7"


def test_ats_check():
    from app import cvopt
    job = SimpleNamespace(title="PMO Lead", description="We need stakeholder management, Power BI and SAP experience. "
                                                       "Steering committees and risk management.")
    cv = ("Aaron Weise aaron@example.ch +41 79 000 00 00\nBerufserfahrung\n01/2026 – 07/2026 PMO\n"
          "Power BI dashboards, Lenkungsausschuss geleitet, risk register.\nAusbildung\nKompetenzen\n") * 3
    res = cvopt.ats_check(cv, job, ["SAP"])
    states = {r["skill"]: r["state"] for r in res["rows"]}
    assert states["Power BI"] == "exact" and states["Steering Committees"] == "other"
    assert states["ERP/CRM"] == "declared" and states["Stakeholder-Management"] == "missing"
    assert 0 < res["score"] < 100
