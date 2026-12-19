"""AI calls with the user's own key (Anthropic Claude or OpenAI / OpenAI-compatible)."""
import json
import re
from datetime import date

import httpx

ANTHROPIC_URL = "https://api.anthropic.com/v1"
OPENAI_URL = "https://api.openai.com/v1"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"   # Gemini's OpenAI-compatible endpoint

PROVIDERS = {"anthropic": "Anthropic (Claude)", "openai": "OpenAI", "gemini": "Google Gemini",
             "other": "Andere (OpenAI-kompatibel)"}
# common models per provider, newest first; "Andere" in the form allows any other name or version
MODELS = {
    "anthropic": [("claude-sonnet-5-5", "Claude Sonnet 5.5"), ("claude-opus-5-5", "Claude Opus 5.5"),
                  ("claude-fable-5-2", "Claude Fable 5.2"), ("claude-haiku-5-5", "Claude Haiku 5.5")],
    "openai": [("gpt-6.2-astra", "GPT-6.2 Astra"), ("gpt-6.2-sol", "GPT-6.2 Sol")],
    "gemini": [("gemini-4-argon", "Gemini 4 Argon"), ("gemini-3.8-flash", "Gemini 3.8 Flash"),
               ("gemini-3.1-pro-preview", "Gemini 3.1 Pro (Preview)")],
    "other": [],
}


class AIError(Exception):
    pass


def _base(cfg: dict) -> str:
    """Own base URL if set (e.g. Azure AI Foundry: https://<resource>.services.ai.azure.com/anthropic/v1)."""
    own = (cfg.get("base_url") or cfg.get("openai_base_url") or "").strip().rstrip("/")
    if own:
        return own
    p = cfg.get("ai_provider", "anthropic")
    if p == "other":
        raise AIError("Für „Andere“ brauchst du eine Basis-URL (Einstellungen → KI).")
    return {"anthropic": ANTHROPIC_URL, "gemini": GEMINI_URL}.get(p, OPENAI_URL)


EFFORTS = ["low", "medium", "high", "xhigh", "max"]


def task_model(cfg: dict, task: str) -> tuple[str, str]:
    """(model, effort) for a task: 'eval' (job assessment) or 'letter' (cover letter)."""
    model = (cfg.get("ai_model") or "").strip()
    effort = (cfg.get("ai_effort") or "").strip()
    if task == "letter":
        lm = (cfg.get("letter_model") or "").strip()
        # a Claude model name makes no sense for OpenAI – fall back to the main model
        if lm and not (cfg.get("ai_provider", "anthropic") != "anthropic" and lm.startswith("claude")):
            model = lm
        effort = (cfg.get("letter_effort") or "").strip()
    return model, effort if effort in EFFORTS else ""


def complete(cfg: dict, api_key: str, system: str, prompt: str, max_tokens: int = 16000,
             model: str | None = None, effort: str | None = None) -> str:
    if not api_key:
        raise AIError("Kein API-Key hinterlegt (Einstellungen → KI).")
    provider = cfg.get("ai_provider", "anthropic")
    model = (model or cfg.get("ai_model") or "").strip()
    if not model:
        raise AIError("Kein Modell gewählt (Einstellungen → KI → Modelle laden).")
    try:
        if provider == "anthropic":
            body = {"model": model, "max_tokens": max_tokens, "system": system,
                    "messages": [{"role": "user", "content": prompt}]}
            if effort:
                body["output_config"] = {"effort": effort}
            r = httpx.post(f"{_base(cfg)}/messages", timeout=300, headers={
                "x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json",
            }, json=body)
            if r.status_code != 200:
                raise AIError(_err(r))
            data = r.json()
            text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
            if not text.strip() and data.get("stop_reason") == "max_tokens":
                raise AIError("Die Antwort wurde abgeschnitten (Token-Limit). Wähle eine niedrigere Denkstufe.")
            return text
        body = {"model": model, "messages": [{"role": "system", "content": system},
                                             {"role": "user", "content": prompt}]}
        if effort:  # OpenAI reasoning models know low/medium/high
            body["reasoning_effort"] = {"xhigh": "high", "max": "high"}.get(effort, effort)
        r = httpx.post(f"{_base(cfg)}/chat/completions", timeout=300, headers={
            "Authorization": f"Bearer {api_key}", "content-type": "application/json",
        }, json=body)
        if r.status_code != 200:
            raise AIError(_err(r))
        return r.json()["choices"][0]["message"]["content"] or ""
    except httpx.HTTPError as e:
        raise AIError(f"Verbindung fehlgeschlagen: {e}") from e


def _err(r: httpx.Response) -> str:
    try:
        j = r.json()
        msg = (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else j.get("error")
        return f"API-Fehler {r.status_code}: {msg or r.text[:300]}"
    except ValueError:
        return f"API-Fehler {r.status_code}: {r.text[:300]}"


def list_models(cfg: dict, api_key: str) -> list[str]:
    if not api_key:
        raise AIError("Bitte zuerst einen API-Key speichern.")
    base = _base(cfg)
    try:
        if cfg.get("ai_provider", "anthropic") == "anthropic":
            r = httpx.get(f"{base}/models", params={"limit": 100}, timeout=30,
                          headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"})
        else:
            r = httpx.get(f"{_base(cfg)}/models", timeout=30,
                          headers={"Authorization": f"Bearer {api_key}"})
    except httpx.HTTPError as e:
        raise AIError(f"Verbindung fehlgeschlagen: {e}") from e
    if r.status_code == 404:
        raise AIError("Dieser Anbieter bietet keine Modellliste an. Trag den Modell- bzw. Deployment-Namen direkt ein.")
    if r.status_code != 200:
        raise AIError(_err(r))
    ids = [m.get("id").removeprefix("models/") for m in r.json().get("data", []) if m.get("id")]
    if cfg.get("ai_provider") == "gemini":
        ids = [i for i in ids if i.startswith("gemini") and not re.search(r"(tts|live|image|embedding|transcribe|audio)", i)]
    if cfg.get("ai_provider") == "openai" and _base(cfg) == OPENAI_URL:
        ids = [i for i in ids if re.match(r"(gpt|o\d|chatgpt)", i) and not re.search(
            r"(audio|realtime|tts|transcribe|image|embedding|search|instruct)", i)]
    return sorted(ids, reverse=True)


def _truncate(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n] + "\n[…gekürzt]"


def _profile_block(cv_text: str, linkedin_text: str, cfg: dict, docs: str = "") -> str:
    parts = [f"<lebenslauf>\n{_truncate(cv_text, 14000)}\n</lebenslauf>"]
    if linkedin_text.strip():
        parts.append(f"<linkedin_profil>\n{_truncate(linkedin_text, 8000)}\n</linkedin_profil>")
    if docs.strip():
        parts.append("<zeugnisse_zertifikate_diplome>\n" + _truncate(docs, 12000) +
                     "\n(Arbeitszeugnisse sind unabhängige Belege für Leistung und Verantwortung. In Schweizer und "
                     "deutschen Zeugnissen sind Formulierungen codiert: \"stets zu unserer vollsten Zufriedenheit\" "
                     "ist sehr gut, \"zu unserer Zufriedenheit\" nur genügend.)\n</zeugnisse_zertifikate_diplome>")
    if (cfg.get("profile_notes") or "").strip():
        parts.append(f"<zusatzinfos_der_person>\n{cfg['profile_notes']}\n</zusatzinfos_der_person>")
    extra = [x for x in cfg.get("extra_skills", []) if x.strip()]
    if extra:
        parts.append("<von_der_person_ergaenzte_kompetenzen>\n" + ", ".join(extra) +
                     "\n(Die Person gibt an, darin Praxiserfahrung zu haben, auch wenn der Lebenslauf sie nicht beschreibt.)"
                     "\n</von_der_person_ergaenzte_kompetenzen>")
    parts.append(CV_READING)
    return "\n\n".join(parts)


CV_READING = """So liest du den Werdegang:
- Mehrere aufeinanderfolgende Positionen beim selben Arbeitgeber sind EINE durchgehende Anstellung mit
  Beförderung oder Rollenwechsel, kein Stellenwechsel. Rechne die Dauer pro Arbeitgeber zusammen.
- Projekte oder Kundeneinsätze, die jemand als Berater für seinen Arbeitgeber macht, sind keine eigenen Stellen.
- Werkstudenten-, Praktikums- oder Nebenjobs während des Studiums zählen nicht als Jobwechsel.
- Ein duales Studium (Hochschule im Wechsel mit Praxisphasen beim Arbeitgeber) ist Berufserfahrung beim
  ausbildenden Arbeitgeber und zählt voll mit.
- Sprich von "häufigen Wechseln" nur, wenn tatsächlich mehrere verschiedene Arbeitgeber in kurzer Folge
  aufeinander folgen. Eine Beförderung ist eine Stärke, kein Risiko."""


def _job_block(job) -> str:
    return (f"<stelle>\nTitel: {job.title}\nArbeitgeber: {job.company}\nOrt: {job.location_text}\n"
            f"Quelle: {job.url}\n\n{_truncate(job.description or '(keine Beschreibung verfügbar)', 12000)}\n</stelle>")


EVAL_SYSTEM = (
    "Du bist ein erfahrener Recruiter im DACH-Raum (Schwerpunkt Schweiz). Du bewertest nüchtern und "
    "ehrlich, wie gut ein Profil auf eine Stelle passt. Du erfindest nichts, was nicht im Profil steht. "
    "Antworte ausschliesslich mit gültigem JSON."
)


def evaluate(cfg: dict, api_key: str, job, cv_text: str, linkedin_text: str, docs: str = "") -> dict:
    langs = ", ".join(cfg.get("languages", ["de", "en"]))
    prompt = f"""{_profile_block(cv_text, linkedin_text, cfg, docs)}

{_job_block(job)}

Die Person arbeitet nur auf diesen Sprachen: {langs}.
Bewerte die Passung von 0 bis 100 (100 = Profil deckt Muss-Kriterien, Seniorität und Branche voll ab;
50 = machbar mit klaren Lücken; unter 30 = unrealistisch). Berücksichtige Muss-Anforderungen streng,
z. B. geforderte Sprachen, Abschlüsse, Jahre Erfahrung, Fachgebiet.

Gib genau dieses JSON zurück (Texte auf Deutsch, knapp):
{{"fit": <Zahl 0-100>,
  "summary": "<2-3 Sätze Gesamturteil>",
  "strengths": ["<konkrete Übereinstimmung mit Beleg aus dem Profil>", "..."],
  "gaps": ["<konkrete Lücke oder Risiko>", "..."],
  "must_haves_missing": ["<nicht erfüllte Muss-Kriterien>"],
  "language_requirements": "<welche Sprachen die Stelle verlangt>",
  "seniority": "<passt / zu hoch / zu niedrig – kurz begründet>",
  "pitch": "<1 Satz: worauf das Anschreiben setzen sollte>"}}"""
    model, effort = task_model(cfg, "eval")
    raw = complete(cfg, api_key, EVAL_SYSTEM, prompt, max_tokens=12000, model=model, effort=effort)
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise AIError("Die KI-Antwort enthielt kein JSON.")
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError as e:
        raise AIError(f"Die KI-Antwort war kein gültiges JSON: {e}") from e
    try:
        data["fit"] = max(0, min(100, float(data.get("fit", 0))))
    except (TypeError, ValueError):
        data["fit"] = 0
    return data


LETTER_SYSTEM = (
    "Du schreibst Bewerbungsanschreiben, die nach einer klugen, erfahrenen Person klingen – konkret, "
    "belegt, ohne Floskeln. Du verwendest ausschliesslich Fakten aus dem Profil; nichts wird erfunden "
    "(keine Zahlen, Projekte, Arbeitgeber oder Zertifikate, die nicht im Profil stehen)."
)


def write_letter(cfg: dict, api_key: str, job, cv_text: str, linkedin_text: str,
                 lang: str, swiss: bool, extra: str = "") -> str:
    today = date.today()
    if lang == "de":
        lang_rules = ("Schreibe auf Deutsch. " + (
            "Schweizer Rechtschreibung: kein ß, immer ss (z. B. 'Freundliche Grüsse'). "
            "Datum im Format '7. Dezember 2026'." if swiss else
            "Deutsche Rechtschreibung (mit ß). Grussformel 'Mit freundlichen Grüßen'."))
        date_str = f"{today.day}. {['Januar','Februar','März','April','Mai','Juni','Juli','August','September','Oktober','November','Dezember'][today.month-1]} {today.year}"
    else:
        lang_rules = "Write in English (British spelling), professional business-letter register."
        date_str = today.strftime("%d %B %Y").lstrip("0")
    sender = "\n".join(x for x in [cfg.get("full_name"), cfg.get("address"), cfg.get("phone"),
                                    cfg.get("email"), cfg.get("linkedin_url")] if x)
    style = (cfg.get("letter_style") or "").strip()
    prompt = f"""{_profile_block(cv_text, linkedin_text, cfg)}

{_job_block(job)}

Absender (steht bereits im Briefkopf, NICHT im Text wiederholen):
{sender or '(keine Angaben)'}

Datum: {date_str}

Aufgabe: Schreibe ein vollständiges Anschreiben für diese Stelle.
- {lang_rules}
- Aufbau: Empfänger (Firma, Ort), Ort/Datum, Betreffzeile, Anrede, 3–4 Absätze, Grussformel, Name. Kein Absenderblock.
- Zwischen diesen Teilen jeweils eine Leerzeile.
- Anrede: Wenn in der Ausschreibung eine Kontaktperson genannt ist, diese namentlich; sonst neutrale Anrede.
- Erster Absatz: kein "hiermit bewerbe ich mich"; direkt einsteigen mit dem stärksten Bezug zur Stelle.
- Mittelteil: 2–3 Anforderungen der Stelle aufgreifen und je mit konkreter Erfahrung aus dem Profil belegen.
- Ehrlich mit Lücken: nichts behaupten, was das Profil nicht hergibt.
- Länge des Haupttexts: 250–380 Wörter.
- Keine Platzhalter in eckigen Klammern.
- Keine Gedankenstriche (– oder —) im Text; stattdessen Komma, Punkt oder Doppelpunkt.
{('- Stilvorgaben der Person: ' + style) if style else ''}
{('- Zusätzliche Hinweise für dieses Anschreiben: ' + extra) if extra.strip() else ''}

Gib nur den Brieftext zurück, ohne Kommentar davor oder danach."""
    model, effort = task_model(cfg, "letter")
    text = complete(cfg, api_key, LETTER_SYSTEM, prompt, max_tokens=24000, model=model, effort=effort).strip()
    if lang == "de" and swiss:
        text = text.replace("ß", "ss")
    text = re.sub(r"\s+[–—]\s+", ", ", text)    # dashes read as AI-written
    return text


ASSESS_SYSTEM = (
    "Du bist eine erfahrene Personalberaterin für Data-, IT- und Projektrollen in der Schweiz. Du ordnest "
    "Profile nüchtern und realistisch ein, so wie es ein strenger Hiring Manager täte. Du schmeichelst nicht. "
    "Antworte ausschliesslich mit gültigem JSON."
)


def assess_profile(cfg: dict, api_key: str, cv_text: str, linkedin_text: str,
                   areas: list[tuple[str, list[str]]], market: dict, docs: str = "") -> dict:
    """Rate the profile per competence area on a calibrated 0–10 scale, next to what the target postings need."""
    area_lines = "\n".join(f"- {name}: {', '.join(skills)}" for name, skills in areas)
    titles = "\n".join(f"- {t}" for t in market.get("titles", [])[:30])
    asked = ", ".join(f"{s} ({p} %)" for s, p in market.get("skills", [])[:25])
    prompt = f"""{_profile_block(cv_text, linkedin_text, cfg, docs)}

Heute ist der {date.today():%d.%m.%Y}.

<zielstellen>
Die Person sucht vor allem solche Stellen (Titel der {market.get('n', 0)} passendsten Treffer):
{titles}
Häufig verlangte Kompetenzen (Anteil der Stellen): {asked}
</zielstellen>

Bewerte jeden dieser Kompetenzbereiche:
{area_lines}

Skala 0–10 (gilt für "level" und "required"):
0 = keine Berührung
2 = Grundlagen: Ausbildung, Kurs oder Zertifikat ohne nennenswerte Praxis
4 = Praxis in Projekten, überwiegend unter Anleitung, bis etwa 2 Jahre
6 = eigenständig und belastbar über mehrere Jahre mit erkennbaren Ergebnissen (typisches Senior-Niveau)
8 = ausgewiesene Expertise: verantwortet das Thema in einer grösseren Organisation, leitet andere darin an, meist 8+ Jahre
10 = Spitzenniveau, im Markt als Referenz bekannt

Regeln:
- Ermittle zuerst die Berufsjahre. Ein duales Studium mit Praxisphasen beim Arbeitgeber zählt voll als Berufserfahrung.
  Ein reines Vollzeitstudium zählt nicht, Praktika und Werkstudentenjobs höchstens halb.
- Ermittle dann die Branchenerfahrung: Rechne für jede Branche alle Stationen bei Arbeitgebern dieser Branche zusammen,
  einschliesslich dualem Studium. Beispiel: "Dual Student 08/2017 – 02/2021, State Tax Office" und "Data Scientist
  03/2021 – 09/2024, State Tax Office" sind zusammen 7 Jahre öffentlicher Sektor. Kundenprojekte als Berater zählen
  für die Branche des Kunden. Nutze diese Summen für "Branche & Regulierung" und nenne sie dort.
- Werte über 6 setzen in der Regel mehr als 6 Berufsjahre im jeweiligen Thema voraus, Werte über 8 zusätzlich klare Belege für Verantwortung oder Führung.
- Nur was der Lebenslauf, die Zeugnisse oder Zertifikate konkret belegen, zählt. Schlagworte, Jobtitel und Selbstbeschreibungen ohne Beleg zählen wenig, Zertifikate allein höchstens 3.
- "required" ist das Niveau, das die typischen Zielstellen oben in diesem Bereich erwarten (nicht das Maximum einzelner Ausreisser).
- Ein realistisches Profil hat klare Schwerpunkte und deutliche Schwächen. Gib halbe Punkte nur, wenn nötig.
- Behaupte Unstimmigkeiten im Lebenslauf (Lücken, Überschneidungen, unplausible Daten) nur, wenn du sie an konkreten
  Datumsangaben zeigen kannst, und nenne diese Daten. Lies Monatsangaben genau: 07/2026 bis 08/2026 ist ein nahtloser Wechsel.

Gib genau dieses JSON zurück. Texte auf Deutsch, sprich die Person mit "du" an, keine Gedankenstriche, knapp:
{{"years_experience": <Zahl>,
  "seniority": "<höchstens 4 Wörter, z. B. Senior Consultant oder Mid-Level>",
  "seniority_note": "<1 kurzer Satz, warum>",
  "industry_years": [{{"industry": "<z. B. Öffentlicher Sektor, Pharma und Healthcare>", "years": <Zahl>}}],
  "summary": "<höchstens 3 kurze Sätze, zusammen unter 60 Wörtern: wo du im Markt stehst und für welche Rollen du realistisch passt>",
  "areas": [{{"name": "<Bereich exakt wie oben>", "level": <0-10>, "required": <0-10>,
              "evidence": "<1 Satz, höchstens 20 Wörter: worauf der Wert beruht>",
              "to_improve": "<1 Satz, höchstens 15 Wörter: was für den nächsten Punkt fehlt>"}}],
  "next_steps": ["<konkreter Schritt mit grösster Wirkung, höchstens 25 Wörter>", "<…>", "<…>"]}}"""
    model, effort = task_model(cfg, "eval")
    raw = complete(cfg, api_key, ASSESS_SYSTEM, prompt, max_tokens=16000, model=model, effort=effort)
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise AIError("Die KI-Antwort enthielt kein JSON.")
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError as e:
        raise AIError(f"Die KI-Antwort war kein gültiges JSON: {e}") from e
    by_name = {a.get("name"): a for a in data.get("areas", []) if isinstance(a, dict)}
    out = []
    for name, _ in areas:
        a = by_name.get(name, {})
        def num(v):
            try:
                return max(0.0, min(10.0, float(v)))
            except (TypeError, ValueError):
                return 0.0
        out.append({"name": name, "level": num(a.get("level")), "required": num(a.get("required")),
                    "evidence": str(a.get("evidence", "")).replace(" – ", ", "),
                    "to_improve": str(a.get("to_improve", "")).replace(" – ", ", ")})
    data["areas"] = out
    data["next_steps"] = [str(s).replace(" – ", ", ") for s in data.get("next_steps", [])][:3]
    iy = []
    for x in data.get("industry_years", []) or []:
        try:
            iy.append({"industry": str(x.get("industry", "")), "years": round(float(x.get("years", 0)), 1)})
        except (TypeError, ValueError, AttributeError):
            continue
    data["industry_years"] = [x for x in iy if x["industry"] and x["years"] > 0][:5]
    for k in ("seniority", "seniority_note", "summary"):
        data[k] = str(data.get(k, "")).replace(" – ", ", ")
    return data


CV_SYSTEM = (
    "Du bist eine erfahrene Karriereberaterin und kennst Applicant-Tracking-Systeme (Workday, SuccessFactors, "
    "Greenhouse, Lever) genau. Du schreibst Lebensläufe, die ATS sauber lesen und die Menschen überzeugen. "
    "Du erfindest nichts: keine Zahlen, Projekte, Arbeitgeber, Titel, Daten oder Kompetenzen, die nicht belegt sind. "
    "Antworte ausschliesslich mit gültigem JSON."
)


def tailor_cv(cfg: dict, api_key: str, job, cv_text: str, linkedin_text: str, docs: str = "",
              lang: str = "en", swiss: bool = True) -> dict:
    """The CV rewritten for one posting: same facts, the posting's wording, ATS-friendly structure."""
    lang_rule = ("Schreibe auf Deutsch" + (", Schweizer Rechtschreibung ohne ß." if swiss else ".")) if lang == "de" \
        else "Write in English (British spelling)."
    prompt = f"""{_profile_block(cv_text, linkedin_text, cfg, docs)}

{_job_block(job)}

Schreibe den Lebenslauf für genau diese Stelle neu. {lang_rule}

Regeln für ATS und Ehrlichkeit:
- Übernimm Arbeitgeber, Titel, Daten (MM/JJJJ), Abschlüsse und Zertifikate exakt aus dem Profil. Keine neuen Fakten,
  keine erfundenen Zahlen. Kennzahlen nur, wenn sie im Profil stehen.
- Verwende für Kompetenzen, die die Person belegt hat, die Formulierung der Ausschreibung (z. B. "stakeholder management"
  statt "Abstimmung mit Fachbereichen"), damit das ATS sie wörtlich findet. Ausgeschriebene Abkürzung beim ersten Mal,
  z. B. "Project Management Office (PMO)".
- Kompetenzen, die die Ausschreibung verlangt, die Person aber nicht belegt, nimmst du NICHT auf. Liste sie unter "not_added".
- Die wichtigsten Anforderungen der Stelle gehören in das Profil oben und in die ersten Punkte der jüngsten Stationen.
- 3 bis 6 Punkte pro Station, jüngere Stationen ausführlicher, ältere kürzer. Jeder Punkt beginnt mit einem Verb,
  höchstens 30 Wörter, Ergebnis vor Tätigkeit, wo das Profil ein Ergebnis belegt.
- Ein duales Studium mit Praxisphasen ist eine Station unter Berufserfahrung.
- Keine Gedankenstriche, keine Tabellen, keine Symbole ausser Aufzählungen.
- Höchstens zwei Seiten.

Gib genau dieses JSON zurück:
{{"lang": "{lang}",
  "headline": "<Berufsbezeichnung nah am Stellentitel, aber wahr, z. B. Senior Consultant Data & Analytics>",
  "summary": "<3 bis 4 Sätze Profil mit den wichtigsten Begriffen der Stelle>",
  "experience": [{{"title": "<nur der Stellentitel>", "company": "<nur der Firmenname>", "location": "<Ort, Land, falls bekannt>",
                   "dates": "MM/JJJJ - MM/JJJJ oder MM/JJJJ - heute",
                   "bullets": ["...", "..."]}}],
  "education": [{{"degree": "...", "school": "...", "dates": "...", "details": "<optional, kurz>"}}],
  "certifications": ["..."],
  "skills": [{{"group": "<z. B. Methoden, Tools, Branchen>", "items": ["..."]}}],
  "languages": ["Deutsch (Muttersprache)", "..."],
  "keywords_used": ["<Begriffe der Ausschreibung, die jetzt wörtlich im CV stehen>"],
  "not_added": ["<verlangte Begriffe, die das Profil nicht belegt>"],
  "changes": ["<1 Satz je wichtiger Änderung gegenüber dem bisherigen CV>"]}}"""
    model, effort = task_model(cfg, "letter")
    raw = complete(cfg, api_key, CV_SYSTEM, prompt, max_tokens=24000, model=model, effort=effort)
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise AIError("Die KI-Antwort enthielt kein JSON.")
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError as e:
        raise AIError(f"Die KI-Antwort war kein gültiges JSON: {e}") from e

    def clean(v):
        if isinstance(v, str):
            v = v.replace(" – ", ", ") if not re.fullmatch(r"[\d/ –-]+(heute|today|present)?", v.strip(), re.I) else v
            return v.replace("ß", "ss") if (lang == "de" and swiss) else v
        if isinstance(v, list):
            return [clean(x) for x in v]
        if isinstance(v, dict):
            return {k: (clean(x) if k != "dates" else x) for k, x in v.items()}
        return v
    return clean(data)
