import json

from app.geo import geocode, haversine, split_locations
from app.sources.arbeitsagentur import parse_item
from app.sources.base import JobStub, pick_apply_url
from app.sources.jobsch import parse_detail as jobsch_detail, parse_search as jobsch_search
from app.sources.linkedin import parse_detail as li_detail, parse_search as li_search
from app.sources.workday import parse_detail as wd_detail, parse_workday_url
from app.textutil import detect_language, required_languages

JOBSCH_SEARCH = """<html><body><main>
<a href="/en/vacancies/detail/72e8e481-2377-4b8c-abd3-f6336477e222/" data-cy="job-link">
 <span>Last quarter</span><span>Director, Portfolio Analytics</span>
 <p>Place of work:</p><p>Basel (City)</p><p>Workload:</p><p>100%</p><p>Contract type:</p><p>Permanent position</p>
 <p>Novartis AG</p></a>
<a href="/en/vacancies/detail/240535d3-50e7-4668-a20d-966cb298a02d/">
 <span>2 weeks ago</span><span>Senior Programme/Project Manager (m/f/d)</span>
 <p>Place of work:</p><p>Basel</p><p>Workload:</p><p>80 – 100%</p><p>Sympany</p></a>
<a href="/en/vacancies/detail/240535d3-50e7-4668-a20d-966cb298a02d/">dup</a>
<a href="/en/companies/123/">company</a>
</main></body></html>"""

JOBSCH_DETAIL = """<html><head>
<script type="application/ld+json">[{"@context":"http://schema.org/","@type":"BreadcrumbList","itemListElement":[]}]</script>
<script type="application/ld+json">{"@context":"https://schema.org","@type":"JobPosting","title":"Director, Portfolio Analytics",
"description":"<div><p>Join Novartis as a Director, Portfolio Analytics.</p><h2>Tasks</h2><ul><li>Lead major portfolio analytics workstreams.</li></ul><p>MBA or advanced scientific degree, 10+ years of pharma experience required. Fluent English.</p></div>",
"datePosted":"2026-08-27T02:09:02+02:00","validThrough":"2026-12-31",
"hiringOrganization":{"@type":"Organization","name":"Novartis AG"},
"jobLocation":{"@type":"Place","address":{"@type":"PostalAddress","addressLocality":"Basel (City)","postalCode":"4001","addressCountry":"CH"}}}</script>
</head><body>
<a href="https://www.novartis.com/about/strategy/people-and-culture">culture</a>
<a href="https://www.novartis.com/careers/career-search/job/details/req-10086799-director-portfolio-analytics">Apply</a>
<a href="https://www.youtube.com/@jobspunktch">yt</a>
</body></html>"""

LI_SEARCH = """<li><div class="base-card base-search-card" data-entity-urn="urn:li:jobPosting:4321098765">
<a class="base-card__full-link" href="https://ch.linkedin.com/jobs/view/associate-director-pmo-at-revolution-medicines-4321098765?refId=x"></a>
<h3 class="base-search-card__title">Associate Director, Distribution PMO and Analytics, Europe</h3>
<h4 class="base-search-card__subtitle"><a>Revolution Medicines</a></h4>
<span class="job-search-card__location">Basel, Basel, Switzerland</span>
<time class="job-search-card__listdate" datetime="2026-11-20">1 week ago</time></div></li>
<li><div class="base-card" data-entity-urn="urn:li:jobPosting:4300000001">
<a class="base-card__full-link" href="https://ch.linkedin.com/jobs/view/pmo-drug-product-at-lonza-4300000001"></a>
<h3 class="base-search-card__title">PMO, Drug Product 80-100%</h3><h4 class="base-search-card__subtitle">Lonza</h4>
<span class="job-search-card__location">Stein, Aargau, Switzerland</span></div></li>"""

LI_DETAIL = """<section><div class="show-more-less-html__markup"><p>We are looking for an <strong>Associate Director PMO</strong>.</p>
<ul><li>Establish PMO governance and KPI dashboards in Power BI</li><li>8+ years experience</li></ul></div>
<code id="applyUrl" style="display: none"><!--"https://www.linkedin.com/jobs/view/externalApply/4321098765?url=https%3A%2F%2Fjob-boards.greenhouse.io%2Frevmed%2Fjobs%2F123&urlHash=abc"--></code>
<ul><li class="description__job-criteria-item"><h3>Seniority level</h3><span>Director</span></li></ul></section>"""

WD_DETAIL = {"jobPostingInfo": {"title": "Data Governance Lead", "jobDescription": "<p>Lead <b>data governance</b> across pharma R&amp;D.</p>",
                                "location": "Basel (City)", "additionalLocations": ["Dublin"], "startDate": "2026-11-20",
                                "externalUrl": "https://novartis.wd3.myworkdayjobs.com/Novartis_Careers/job/Basel-City/Data-Governance-Lead_REQ-1"},
             "hiringOrganization": {"name": "Novartis"}}

BA_ITEM = {"beruf": "Projektmanager/in", "titel": "PMO Manager (m/w/d)", "refnr": "10001-1001234567-S",
           "arbeitsort": {"plz": "79539", "ort": "Lörrach", "region": "Baden-Württemberg", "land": "Deutschland",
                          "koordinaten": {"lat": 47.615, "lon": 7.661}},
           "arbeitgeber": "Beispiel GmbH", "aktuelleVeroeffentlichungsdatum": "2026-11-30", "externeUrl": "https://example.de/jobs/1"}


def test_jobsch_search():
    stubs = jobsch_search(JOBSCH_SEARCH)
    assert [s.external_id[:8] for s in stubs] == ["72e8e481", "240535d3"]
    assert stubs[0].title == "Director, Portfolio Analytics"
    assert stubs[0].location_text.startswith("Basel")
    assert stubs[1].title.startswith("Senior Programme/Project Manager")


def test_jobsch_detail():
    s = jobsch_detail(JOBSCH_DETAIL, JobStub("jobsch", "x", "u"))
    assert s.company == "Novartis AG"
    assert "Basel" in s.location_text
    assert "Lead major portfolio analytics" in s.description and "<li>" not in s.description
    assert s.apply_url.startswith("https://www.novartis.com/careers/career-search/job/details/")
    assert s.posted_at.year == 2026 and s.detail_loaded


def test_linkedin():
    stubs = li_search(LI_SEARCH)
    assert [s.external_id for s in stubs] == ["4321098765", "4300000001"]
    assert stubs[0].company == "Revolution Medicines" and stubs[0].posted_at.month == 11
    s = li_detail(LI_DETAIL, stubs[0])
    assert s.apply_url == "https://job-boards.greenhouse.io/revmed/jobs/123"
    assert "Power BI" in s.description
    assert s.meta["criteria"]["Seniority level"] == "Director"


def test_workday():
    assert parse_workday_url("https://novartis.wd3.myworkdayjobs.com/en-US/Novartis_Careers") == (
        "novartis.wd3.myworkdayjobs.com", "novartis", "Novartis_Careers")
    assert parse_workday_url("https://example.com/careers") is None
    s = wd_detail(WD_DETAIL, JobStub("workday", "novartis:/job/x", "u"))
    assert s.company == "Novartis" and "Dublin" in s.location_text
    assert s.apply_url.endswith("REQ-1") and "data governance" in s.description


def test_arbeitsagentur():
    s = parse_item(BA_ITEM)
    assert s.lat == 47.615 and s.title.startswith("PMO") and s.url.endswith("10001-1001234567-S")


def test_apply_pick():
    links = ["https://www.jobs.ch/x", "https://www.linkedin.com/company/a", "https://firma.ch/",
             "https://firma.wd3.myworkdayjobs.com/ext/job/1"]
    assert "myworkday" in pick_apply_url(links)
    assert pick_apply_url(["https://www.jobs.ch/x"]) == ""


def test_locations_and_geo():
    assert split_locations("Basel, Geneva, Zurich")[:3] == ["Basel", "Geneva", "Zurich"]
    assert split_locations("Switzerland > Allschwil : H-127") == ["Allschwil"]
    assert split_locations("Bern + 4 other locations") == ["Bern"]
    assert geocode("Basel (City)", allow_remote=False) is not None
    assert geocode("4123 Allschwil", allow_remote=False) is not None
    home = geocode("Bad Bellingen", allow_remote=False)
    d = haversine(home, geocode("Basel", allow_remote=False))
    assert 15 < d < 25


def test_language():
    en = "We are looking for an experienced program manager. You will lead the team and the portfolio with our stakeholders and you are responsible for reporting."
    de = "Wir suchen eine erfahrene Projektleiterin. Sie führen das Team und sind für die Berichterstattung verantwortlich und bringen Erfahrung mit Kenntnisse in der Verwaltung."
    fr = "Nous recherchons un chef de projet pour notre équipe. Vous êtes responsable de la gestion des projets et vous avez une expérience dans le domaine avec nos clients pour le poste."
    assert detect_language(en) == "en"
    assert detect_language(de) == "de"
    assert detect_language(fr) == "fr"
    assert "fr" in required_languages("Fluent German and French is required.")
    assert "fr" in required_languages("Sehr gute Französischkenntnisse zwingend erforderlich")
    assert not required_languages("French is a plus.")
    assert not required_languages("Excellent communication. English, French is an asset.")
    assert not required_languages("Gute Französischkenntnisse sind von Vorteil.")


def test_arbeitsagentur_v6_shape():
    item = {"referenznummer": "10000-1209876543-S", "stellenangebotsTitel": "Projektmanager PMO (m/w/d)",
            "firma": "Muster AG", "stellenlokationen": [{"adresse": {"plz": "79539", "ort": "Lörrach"}}]}
    s = parse_item(item)
    assert s.external_id == "10000-1209876543-S" and s.company == "Muster AG"
    assert s.location_text == "79539 Lörrach" and s.title.startswith("Projektmanager")
    assert parse_item({"titel": "ohne Nummer"}) is None


def test_linkedin_retries_after_rate_limit(monkeypatch):
    from app.sources import linkedin
    from app.sources.base import SourceBlocked
    monkeypatch.setattr(linkedin, "WAITS", (0, 0))
    src = linkedin.LinkedInSource({"max_radius_km": 50})
    calls = []

    def flaky(url, **kw):
        calls.append(url)
        if len(calls) < 3:
            raise SourceBlocked("429")
        return type("R", (), {"status_code": 200, "text": LI_SEARCH})()

    monkeypatch.setattr(src.http, "get", flaky)
    assert len(src.search("PMO", "Basel", pages=1)) == 2 and len(calls) == 3


def test_entities_and_fragments_are_not_geocoded():
    assert split_locations("Switzerland &gt; Allschwil : H-127") == ["Allschwil"]
    assert geocode("&gt", allow_remote=False) is None
    assert geocode("H-127", allow_remote=False) is None
