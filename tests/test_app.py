"""End-to-end through the web app with a fake job source and a fake AI provider."""
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import ai, crawler, main
from app.sources.base import JobStub

H = {"origin": "http://testserver"}
CV_PDF = Path("/mnt/user-data/uploads/3dc4a351-CV_Revolution_Medicines_Associate_Director_PMO__Analytics_-_Aaron_Weise.pdf")


class FakeSource:
    key = "jobsch"

    def __init__(self, cfg):
        self.cfg = cfg

    def search(self, term, location, pages=2):
        return [
            JobStub("jobsch", "a1", "https://www.jobs.ch/en/vacancies/detail/a1/", title="Lead PMO 100% (f/m/d)",
                    company="Medartis", location_text="Basel"),
            JobStub("jobsch", "a2", "https://www.jobs.ch/en/vacancies/detail/a2/", title="Data Governance Lead",
                    company="Lonza", location_text="Visp"),
            JobStub("jobsch", "a3", "https://www.jobs.ch/en/vacancies/detail/a3/", title="Elektroinstallateur EFZ",
                    company="Elektro AG", location_text="Basel"),
        ]

    def load_detail(self, s):
        s.description = ("We are looking for a Lead PMO to establish PMO governance, portfolio reporting and "
                         "steering committees in our medtech organisation. You build KPI dashboards in Power BI and "
                         "work with stakeholders across the company. 6+ years of experience. English and German.")
        s.apply_url = "https://medartis.example/careers/1"
        s.detail_loaded = True
        return s

    def close(self):
        pass


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app, base_url="http://testserver") as c:
        yield c


def wait_tasks(uid):
    for _ in range(200):
        if crawler.TASKS.running_task(uid) is None:
            return
        time.sleep(0.05)


def test_flow(client, monkeypatch):
    # CSRF / origin protection
    r = client.post("/register", data={"email": "x@y.ch", "password": "a" * 10, "password2": "a" * 10})
    assert r.status_code == 403

    r = client.post("/register", headers=H, follow_redirects=False,
                    data={"email": "aaron@example.ch", "password": "geheim12345", "password2": "geheim12345"})
    assert r.status_code == 303 and r.headers["location"] == "/profile"

    # second user (registration open by default) must not see the first user's data
    c2 = TestClient(main.app, base_url="http://testserver")
    c2.post("/register", headers=H, data={"email": "frida@example.ch", "password": "anderes1234", "password2": "anderes1234"})

    # settings: home Bad Bellingen, search Basel
    form = {"home_location": "Bad Bellingen", "search_locations": "Basel", "ideal_radius_km": "25", "max_radius_km": "120",
            "lang_de": "on", "lang_en": "on", "search_terms": "PMO\nData Governance", "target_roles": "PMO Lead\nData Governance Lead",
            "domains": "pharma\nhealthcare", "exclude_keywords": "Praktikum", "years_experience": "8", "seniority": "senior",
            "max_age_days": "30", "crawl_interval_hours": "12", "src_jobsch": "on", "workday_urls": "https://nope.example.com/x"}
    r = client.post("/settings", headers=H, data=form)
    assert r.status_code == 200 and "nicht erkannt" in r.text

    # upload CV
    data = CV_PDF.read_bytes() if CV_PDF.exists() else b"PMO governance Power BI pharma " * 50
    name = CV_PDF.name if CV_PDF.exists() else "cv.txt"
    r = client.post("/profile/upload", headers=H, data={"kind": "cv"}, files={"file": (name, data)})
    assert r.status_code == 200 and "Hochgeladen" in r.text
    assert "Power BI" in r.text  # skills recognised

    # crawl with fake source
    monkeypatch.setitem(crawler.SOURCES, "jobsch", FakeSource)
    uid = 1
    wait_tasks(uid)
    r = client.post("/crawl", headers=H)
    assert r.json()["ok"]
    wait_tasks(uid)
    log = client.get("/tasks/latest").json()["task"]
    assert log["status"] == "done", log["log"]
    assert log["stats"]["new"] == 2  # electrician filtered out

    r = client.get("/jobs")
    assert "Lead PMO" in r.text and "Elektroinstallateur" not in r.text
    assert "Data Governance Lead" not in r.text  # Visp is beyond 120 km → hidden by default
    r = client.get("/jobs?max_km=0")
    assert "Data Governance Lead" in r.text

    # other user sees nothing and cannot open the job
    assert "Lead PMO" not in c2.get("/jobs").text
    assert c2.get("/jobs/1").status_code == 404

    # status
    r = client.post("/jobs/1/status", headers=H, data={"status": "interessant", "notes": "anrufen"})
    assert r.json()["status"] == "interessant"

    # AI without key → clear error
    r = client.post("/jobs/1/ai", headers=H)
    assert r.status_code == 400 and "API-Key" in r.json()["error"]

    # store key, mock provider
    r = client.post("/settings/ai", headers=H, data={"ai_provider": "anthropic", "ai_model": "claude-sonnet-5-5",
                                                     "ai_effort": "", "letter_model": "claude-opus-5-5",
                                                     "letter_effort": "high", "api_key": "sk-ant-test-123456789"})
    assert "sk-ant-" in client.get("/settings").text and "123456789" not in client.get("/settings").text

    calls = []

    def fake_complete(cfg, key, system, prompt, max_tokens=2000, model=None, effort=None):
        calls.append((model, effort))
        assert key == "sk-ant-test-123456789"
        if "JSON" in prompt:
            return '{"fit": 82, "summary": "Gute Passung.", "strengths": ["PMO"], "gaps": [], "must_haves_missing": [], "pitch": "PMO"}'
        assert "Medartis" in prompt and "Lead PMO" in prompt
        return "Aaron Weise\n\nSehr geehrte Damen und Herren\n\nGroß ist die Freude …\n\nFreundliche Grüße"

    monkeypatch.setattr(ai, "complete", fake_complete)
    r = client.post("/jobs/1/ai", headers=H)
    assert r.json()["result"]["fit"] == 82
    r = client.post("/jobs/1/letter", headers=H, data={"lang": "de", "swiss": "1"})
    assert "Grüsse" in r.json()["text"] and "ß" not in r.json()["text"]
    assert calls == [("claude-sonnet-5-5", ""), ("claude-opus-5-5", "high")]  # eval vs. letter defaults
    r = client.get("/jobs/1/letter.docx")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    r = client.get("/jobs/1/letter.pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF"

    # status history → overview
    for st in ("beworben", "interview"):
        client.post("/jobs/1/status", headers=H, data={"status": st})
    r = client.get("/overview")
    assert r.status_code == 200 and "Verlauf deiner Bewerbungen" in r.text and "<svg" in r.text
    assert "Interview" in r.text
    # applications are hidden from the default list, but listed under "Meine Bewerbungen"
    assert "Lead PMO" not in client.get("/jobs").text
    assert "Lead PMO" in client.get("/jobs?status=bewerbungen").text
    r = client.get("/karte?status=alle&max_km=0")
    assert r.status_code == 200 and ("jobmap" in r.text or "Wohnort" in r.text)

    # references / certificates are stored and reach the AI
    zeugnis = ("Arbeitszeugnis ELCA Informatik AG. Herr Weise leitete den Stream stets zu unserer vollsten Zufriedenheit "
               "und führte ein Team von vier Personen. Wir bedauern seinen Weggang sehr.").encode()
    r = client.post("/profile/upload", headers=H, data={"kind": "zeugnis", "label": "Zeugnis ELCA"},
                    files={"file": ("zeugnis.txt", zeugnis)})
    assert "Arbeitszeugnis" in r.text and "Zeugnis ELCA" in r.text
    assert "Neu" in client.get("/jobs").text and client.get("/jobs?neu=1").status_code == 200

    # profile assessment (AI mocked) → radar on the profile page
    def fake_assess(cfg, key, system, prompt, max_tokens=2000, model=None, effort=None):
        assert "Skala 0–10" in prompt and "<zielstellen>" in prompt and "vollsten Zufriedenheit" in prompt
        return ('{"years_experience": 5, "seniority": "Mid-Level bis Senior", "summary": "Solide.", '
                '"areas": [{"name": "BI & Reporting", "level": 6, "required": 6, "evidence": "Power BI", "to_improve": "x"},'
                '{"name": "Führung & Stakeholder", "level": 4, "required": 7, "evidence": "wenig Führung", "to_improve": "y"}],'
                '"next_steps": ["Führung belegen"]}')
    monkeypatch.setattr(ai, "complete", fake_assess)
    r = client.post("/profile/assessment", headers=H)
    assert r.json()["ok"]
    r = client.get("/profile")
    assert "Einordnung deines Profils" in r.text and "scope-chart" in r.text and "Mid-Level bis Senior" in r.text
    assert "wenig Führung" in r.text
    monkeypatch.setattr(ai, "complete", fake_complete)

    # CV tailoring (AI mocked) → ATS card, Word and PDF export
    def fake_cv(cfg, key, system, prompt, max_tokens=2000, model=None, effort=None):
        assert "ATS" in system and "Lead PMO" in prompt
        return ('{"lang": "en", "headline": "Senior Consultant PMO & Analytics", "summary": "PMO governance and Power BI.",'
                '"experience": [{"title": "Senior Consultant", "company": "ELCA", "dates": "01/2026 – 07/2026",'
                '"bullets": ["Led steering committees", "Built Power BI dashboards"]}],'
                '"education": [{"degree": "B.Sc.", "school": "HsH", "dates": "2017 – 2021"}],'
                '"certifications": ["DP-600"], "skills": [{"group": "Tools", "items": ["Power BI", "Fabric"]}],'
                '"languages": ["German (native)"], "keywords_used": ["PMO"], "not_added": ["SAP"], "changes": ["x"]}')
    monkeypatch.setattr(ai, "complete", fake_cv)
    assert "Lebenslauf für diese Stelle" in client.get("/jobs/1").text
    assert client.post("/jobs/1/cv", headers=H, data={"lang": "en"}).json()["ok"]
    r = client.get("/jobs/1")
    assert "Bewusst nicht aufgenommen" in r.text and "SAP" in r.text
    r = client.get("/jobs/1/cv.docx")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    import docx as _docx, io as _io
    body = "\n".join(p.text for p in _docx.Document(_io.BytesIO(r.content)).paragraphs)
    assert "WORK EXPERIENCE" in body and "Led steering committees" in body
    assert "\nSenior Consultant\nELCA\n01/2026 - 07/2026\n" in body      # one field per line for Workday
    assert "Für Bewerbungsportale" in client.get("/jobs/1").text
    assert client.get("/jobs/1/cv.pdf").content[:4] == b"%PDF"
    monkeypatch.setattr(ai, "complete", fake_complete)

    # manual add by text
    r = client.post("/jobs/add", headers=H, data={"title": "Head of PMO", "company": "Roche", "location": "Kaiseraugst",
                                                  "text": "Lead the PMO and portfolio governance. Power BI reporting. Pharma."})
    assert r.status_code == 200 and "Head of PMO" in r.text

    # AI batch follows the current filter and skips rated jobs
    calls.clear()
    assert "1 Stelle mit KI bewerten" in client.get("/jobs").text   # Lead PMO already rated, Visp filtered out
    r = client.post("/ai-batch", headers=H, data={"n": 10, "status": "aktiv", "max_km": "120"})
    assert r.json()["count"] == 1
    wait_tasks(uid)
    assert len(calls) == 1 and "Alle bewertet" in client.get("/jobs").text
    r = client.post("/ai-batch", headers=H, data={"n": 10})
    assert not r.json()["ok"] and "bereits" in r.json()["msg"]
    r = client.post("/ai-batch", headers=H, data={"n": 10, "max_km": "0"})   # widen the radius → Visp
    assert r.json()["count"] == 1
    wait_tasks(uid)
    assert len(calls) == 2

    # admin page for first user only; sources live under admin
    assert client.get("/admin").status_code == 200
    assert c2.get("/admin").status_code == 403
    assert c2.get("/sources").status_code == 403 and client.get("/sources").status_code == 200

    # admin creates a user with a generated password, shown once
    r = client.post("/admin/user/new", headers=H, data={"email": "kollege@example.ch"})
    assert "kollege@example.ch" in r.text and 'class="pw"' in r.text
    assert 'class="pw"' not in client.get("/admin").text

    # admin overrides an environment setting at runtime
    from app import config as _cfg
    client.post("/admin/settings", headers=H, data={"MAX_DETAILS_PER_RUN": "33", "INVITE_CODE": "abc", "ALLOW_REGISTRATION": "1"})
    assert _cfg.MAX_DETAILS_PER_RUN == 33 and _cfg.INVITE_CODE == "abc"
    client.post("/admin/settings", headers=H, data={"reset_MAX_DETAILS_PER_RUN": "1", "reset_INVITE_CODE": "1",
                                                    "ALLOW_REGISTRATION": "1"})
    assert _cfg.MAX_DETAILS_PER_RUN == _cfg.ENV_DEFAULTS["MAX_DETAILS_PER_RUN"]

    # provider "Gemini" and a custom model name via "Andere…"
    client.post("/settings/ai", headers=H, data={"ai_provider": "gemini", "ai_model": "__other",
                                                 "ai_model_custom": "gemini-9-test", "letter_model": "", "ai_effort": "",
                                                 "letter_effort": ""})
    cfg_now = client.get("/settings").text
    assert "gemini-9-test" in cfg_now and "Google Gemini" in cfg_now
