"""AI calls with the user's own key (Anthropic Claude or OpenAI / OpenAI-compatible)."""
import json
import re
from datetime import date

import httpx

ANTHROPIC_URL = "https://api.anthropic.com/v1"
OPENAI_URL = "https://api.openai.com/v1"


class AIError(Exception):
    pass


def _base(cfg: dict) -> str:
    """Own base URL if set (e.g. Azure AI Foundry: https://<resource>.services.ai.azure.com/anthropic/v1)."""
    own = (cfg.get("base_url") or cfg.get("openai_base_url") or "").strip().rstrip("/")
    if own:
        return own
    return ANTHROPIC_URL if cfg.get("ai_provider", "anthropic") == "anthropic" else OPENAI_URL


EFFORTS = ["low", "medium", "high", "xhigh", "max"]


def task_model(cfg: dict, task: str) -> tuple[str, str]:
    """(model, effort) for a task: 'eval' (job assessment) or 'letter' (cover letter)."""
    model = (cfg.get("ai_model") or "").strip()
    effort = (cfg.get("ai_effort") or "").strip()
    if task == "letter":
        lm = (cfg.get("letter_model") or "").strip()
        # a Claude model name makes no sense for OpenAI – fall back to the main model
        if lm and not (cfg.get("ai_provider") == "openai" and lm.startswith("claude")):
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
    try:
        if cfg.get("ai_provider", "anthropic") == "anthropic":
            r = httpx.get(f"{_base(cfg)}/models", params={"limit": 100}, timeout=30,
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
    ids = [m.get("id") for m in r.json().get("data", []) if m.get("id")]
    if cfg.get("ai_provider") == "openai" and _base(cfg) == OPENAI_URL:
        ids = [i for i in ids if re.match(r"(gpt|o\d|chatgpt)", i) and not re.search(
            r"(audio|realtime|tts|transcribe|image|embedding|search|instruct)", i)]
    return sorted(ids, reverse=True)


def _truncate(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n] + "\n[…gekürzt]"


def _profile_block(cv_text: str, linkedin_text: str, cfg: dict) -> str:
    parts = [f"<lebenslauf>\n{_truncate(cv_text, 14000)}\n</lebenslauf>"]
    if linkedin_text.strip():
        parts.append(f"<linkedin_profil>\n{_truncate(linkedin_text, 8000)}\n</linkedin_profil>")
    if (cfg.get("profile_notes") or "").strip():
        parts.append(f"<zusatzinfos_der_person>\n{cfg['profile_notes']}\n</zusatzinfos_der_person>")
    parts.append(CV_READING)
    return "\n\n".join(parts)


CV_READING = """So liest du den Werdegang:
- Mehrere aufeinanderfolgende Positionen beim selben Arbeitgeber sind EINE durchgehende Anstellung mit
  Beförderung oder Rollenwechsel, kein Stellenwechsel. Rechne die Dauer pro Arbeitgeber zusammen.
- Projekte oder Kundeneinsätze, die jemand als Berater für seinen Arbeitgeber macht, sind keine eigenen Stellen.
- Werkstudenten-, Praktikums- oder Nebenjobs während des Studiums zählen nicht als Jobwechsel.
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


def evaluate(cfg: dict, api_key: str, job, cv_text: str, linkedin_text: str) -> dict:
    langs = ", ".join(cfg.get("languages", ["de", "en"]))
    prompt = f"""{_profile_block(cv_text, linkedin_text, cfg)}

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
