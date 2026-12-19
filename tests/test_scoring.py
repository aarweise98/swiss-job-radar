from app.db import DEFAULT_SETTINGS
from app.scoring import compute_fit, distance_factor, priority, title_level, title_relevant

CV = """Strategic Program & Analytics Leader with 8+ years establishing PMO governance frameworks, portfolio
reporting and executive decision support in pharmaceutical, healthcare and public sector organizations.
Steering committees, risk registers, stakeholder management. Power BI, Microsoft Fabric (DP-600), Databricks,
Azure, SQL, Python, data governance, KPI scorecards, scenario modeling, Dynamics 365, Denodo. PSPO, PSM, Scrum."""

GOOD = ("Associate Director PMO & Analytics", """You establish PMO governance, steering committees and portfolio
reporting for our European pharma distribution. Build KPI dashboards in Power BI, manage risk registers and
align stakeholders across commercial, supply and IT. 7+ years of experience in pharma program management.""")

BAD = ("Senior Chemist Process Development", """Develop synthetic routes for small molecules in the lab.
PhD in organic chemistry, 10+ years of experience in process chemistry, HPLC, NMR. Fluent French required.""")


def cfg(**kw):
    c = dict(DEFAULT_SETTINGS)
    c.update(kw)
    return c


def test_good_beats_bad():
    g, gd = compute_fit(*GOOD, CV, cfg(years_experience=8))
    b, bd = compute_fit(*BAD, CV, cfg(years_experience=8))
    assert g >= 70, gd
    assert b < 35, bd
    assert "Power BI" in gd["matched"] and "PMO" in gd["matched"]
    assert bd["extra_languages"] == ["fr"]


def test_title_level_and_relevance():
    assert title_level("Associate Director, PMO") == 4
    assert title_level("Senior Director Head of Data") == 6
    assert title_level("Praktikum Data Analytics") == 0
    c = cfg()
    assert title_relevant("Lead PMO 100% (f/m/d)", c)
    assert title_relevant("Senior Product Owner Advanced Analytics", c)
    assert not title_relevant("Elektroinstallateur EFZ", c)
    assert not title_relevant("Internship Data Analytics", c)


def test_distance():
    c = cfg(ideal_radius_km=25, max_radius_km=120)
    assert distance_factor(10, c) == 1.0
    assert 0.39 < distance_factor(119.9, c) < 0.41
    assert distance_factor(None, c) == 0.7
    assert priority(80, None, 10, c) > priority(80, None, 90, c)
    assert priority(60, 90, 10, c) == 90.0


def test_outside_switzerland():
    from types import SimpleNamespace as J
    from app.crawler import outside_switzerland
    assert outside_switzerland(J(source="linkedin", location_text="Lörrach, Baden-Württemberg, Germany"))
    assert outside_switzerland(J(source="arbeitsagentur", location_text="79539 Lörrach"))
    assert not outside_switzerland(J(source="linkedin", location_text="Basel, Basel, Switzerland"))
    assert not outside_switzerland(J(source="jobsch", location_text="4123 Allschwil"))


def test_similarity_separates_and_calibration_learns():
    import random
    from app import calibrate
    tf = calibrate.TfIdf([GOOD[1], BAD[1], "EPCM front end proposals, estimating, procurement for engineering projects"])
    pv = tf.vec(CV)
    assert calibrate.cosine(pv, tf.vec(GOOD[1])) > 2 * calibrate.cosine(pv, tf.vec(BAD[1]))

    # synthetic: the AI cares about similarity and title, the default formula overrates keyword coverage
    rnd = random.Random(3)
    samples = []
    for _ in range(40):
        f = {"cov": rnd.uniform(.7, 1), "title": rnd.uniform(0, 1), "domain": rnd.choice([.35, .5, 1]),
             "sim": rnd.uniform(0, 1), "sen": rnd.choice([.6, 1])}
        default = 100 * (0.5 * f["cov"] + 0.3 * f["title"] + 0.2 * f["domain"])
        ai = 100 * max(0, min(1, 0.1 + 0.45 * f["sim"] + 0.35 * f["title"] * f["sim"] + rnd.uniform(-.05, .05)))
        samples.append((f, default, ai))
    cal = calibrate.fit_calibration(samples)
    assert cal["active"] and cal["mae_cal"] < cal["mae_default"] / 2
    g, gd = compute_fit(*GOOD, CV, cfg(years_experience=8), sim=0.9, calib=cal["w"])
    assert gd["calibrated"] and 0 <= g <= 100
    assert calibrate.fit_calibration(samples[:5]) is None
