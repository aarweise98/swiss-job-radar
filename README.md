# JobRadar

Selbst gehostete Jobsuche für mehrere Personen: durchsucht Schweizer und grenznahe deutsche Jobportale,
bewertet jede Stelle gegen den eigenen Lebenslauf (Fit in %), gewichtet nach Entfernung zum Wohnort
und schreibt auf Wunsch das Anschreiben – mit dem eigenen Claude- oder OpenAI-API-Key jedes Nutzers.

## Funktionen

- **Mehrere Nutzer** mit Login. Jede Person hat eigenen CV-Bereich, eigene Einstellungen, eigene Stellenliste,
  eigenen KI-Key. Niemand sieht die Daten der anderen.
- **CV & LinkedIn:** Lebensläufe (PDF, DOCX, TXT) hochladen, mehrere Versionen, eine aktiv. LinkedIn-Profil als
  Link hinterlegen und den LinkedIn-PDF-Export („Mehr → Als PDF speichern“) hochladen; beides fliesst in
  Bewertung und Anschreiben ein. Erkannter Text ist einsehbar und korrigierbar.
- **Quellen:**
  | Quelle | Wie | Bemerkung |
  |---|---|---|
  | jobs.ch | Suchseiten + strukturierte Inseratsdaten | inkl. Direktlink zum Arbeitgeber, wo vorhanden |
  | LinkedIn | öffentliche Jobsuche ohne Login | stark gedrosselt; Bewerbungslink zum Arbeitgeber wird ausgelesen |
  | Arbeitgeber (Workday) | Karriereseiten direkt beim Arbeitgeber (Novartis u. a.) | URL pro Firma in den Einstellungen |
  | Bundesagentur für Arbeit | offizielle Jobsuche-API | Stellen auf deutscher Seite rund um den Wohnort |
  | Adzuna (optional) | offizielle API | braucht kostenlose Keys vom Admin |
- **Fit in %:** Heuristik ohne KI-Kosten (Kompetenzen aus dem CV vs. Stelle, Titel, Branche, Karrierestufe,
  verlangte Jahre, Pflichtsprachen). Optional zusätzlich **KI-Bewertung** mit Stärken, Lücken, fehlenden Muss-Kriterien.
- **Entfernung:** Luftlinie vom Wohnort. Bis zum Wunsch-Umkreis volle Priorität, danach abnehmend bis zum
  maximalen Umkreis; weiter weg wird ausgeblendet.
- **Sprachfilter:** nur Stellen in den gewählten Arbeitssprachen (Standard: Deutsch, Englisch). Stellen, die
  Französisch oder Italienisch *verlangen*, werden markiert und nach unten sortiert („von Vorteil“ zählt nicht).
- **Anschreiben** auf Deutsch (Schweizer oder deutsche Schreibweise) oder Englisch, editierbar, als Word-Datei.
- Duplikate (gleiche Stelle auf mehreren Portalen) werden zusammengefasst.
- Status pro Stelle (neu, interessant, beworben, interview, abgesagt, ausgeblendet) und Notizen.
- Stellen per Link oder Text manuell hinzufügen.
- Automatische Suche im Hintergrund (Standard alle 12 h) und „Jetzt suchen“.
- Seite **Quellen** zum Testen, ob jede Quelle vom Server aus erreichbar ist.

## Deployment auf Hostinger (Docker Manager + Traefik)

### 1. Code nach GitHub

```bash
git init && git add . && git commit -m "JobRadar"
git branch -M main
git remote add origin https://github.com/aarweise98/swiss-job-radar.git
git push -u origin main
```

Der Workflow `.github/workflows/docker-publish.yml` führt die Tests aus und baut das Image
`ghcr.io/<dein-user>/jobradar:latest`.

Das Image ist zunächst privat. Zwei Möglichkeiten:
- **Öffentlich machen:** GitHub → Profil → Packages → `jobradar` → Package settings → Change visibility → Public.
  (Im Image sind keine Geheimnisse; die liegen nur in `.env` auf dem Server.)
- **Privat lassen:** auf dem VPS einmal `docker login ghcr.io -u <dein-user>` mit einem Personal Access Token
  (Scope `read:packages`), oder im Hostinger Docker Manager die Registry-Zugangsdaten hinterlegen.

### 2. VPS vorbereiten

1. Im Hostinger Docker Manager das **Traefik**-Projekt aus dem Katalog deployen (falls noch nicht geschehen).
   Es legt das Netzwerk `traefik-proxy` an und holt Let's-Encrypt-Zertifikate.
2. DNS: A-Record, z. B. `jobs.deinedomain.ch` → IP des VPS.

### 3. JobRadar starten

Per SSH:

```bash
mkdir -p /opt/jobradar && cd /opt/jobradar
# docker-compose.yml und .env.example aus dem Repo hierher kopieren
cp .env.example .env
nano .env        # IMAGE, DOMAIN, SECRET_KEY, CONTACT_EMAIL setzen
openssl rand -base64 48   # Wert für SECRET_KEY
docker compose pull && docker compose up -d
docker compose logs -f
```

Oder im Docker Manager ein neues Compose-Projekt anlegen, den Inhalt von `docker-compose.yml` einfügen
und die Variablen aus `.env.example` als Umgebungsvariablen setzen.

Prüfen: `docker network ls` muss `traefik-proxy` zeigen. Heisst das Netzwerk bei dir anders, in `.env`
`TRAEFIK_NETWORK` anpassen (ebenso `TRAEFIK_ENTRYPOINT` / `TRAEFIK_CERTRESOLVER`, falls dein Traefik andere Namen nutzt).

### 4. Erste Anmeldung

- `https://jobs.deinedomain.ch/register` öffnen. **Das erste Konto wird Admin.**
- Danach `ALLOW_REGISTRATION=false` setzen oder einen `INVITE_CODE` vergeben und `docker compose up -d`.
- Profil & CV → Lebenslauf hochladen. Einstellungen → Wohnort, Umkreis, Suchbegriffe, Quellen, KI-Key.
- Quellen → „Testen“ für jede Quelle, dann auf Stellen → „Jetzt suchen“.

### Updates und Backup

```bash
cd /opt/jobradar && docker compose pull && docker compose up -d
# Backup der Datenbank und Uploads:
docker run --rm -v jobradar_jobradar-data:/data -v "$PWD":/backup alpine tar czf /backup/jobradar-$(date +%F).tgz -C /data .
```

`SECRET_KEY` nie ändern: Er verschlüsselt die gespeicherten API-Keys und Sessions.

## KI-Keys

Jede Person trägt ihren eigenen Key ein (Einstellungen → KI). Ein Claude.ai- oder ChatGPT-Abo reicht **nicht**;
es braucht einen API-Key:
- Anthropic: console.anthropic.com → API Keys. Modell z. B. `claude-sonnet-5-5` (oder „Modelle laden“).
- OpenAI: platform.openai.com → API keys, dann „Modelle laden“ und ein Modell wählen.
- Andere OpenAI-kompatible Anbieter über „Basis-URL“.

Keys werden mit `SECRET_KEY` verschlüsselt in der Datenbank abgelegt und nur für Anfragen dieser Person genutzt.
Kosten entstehen nur bei „Mit KI bewerten“, „Top 10 bewerten“, Anschreiben und der optionalen Auto-Bewertung.

## Workday-Karriereseiten finden

Auf der Karriereseite eines Arbeitgebers auf „Stellen suchen“ klicken. Steht in der Adresszeile etwas wie
`https://firma.wd3.myworkdayjobs.com/de-DE/Firma_Careers`, diese URL in den Einstellungen eintragen.
Voreingestellt ist Novartis.

## Hinweise zu den Quellen

- Die Portale werden höflich abgefragt (Pausen zwischen Anfragen, maximal `MAX_DETAILS_PER_RUN` Detailseiten pro Lauf,
  nur eine Suche gleichzeitig auf dem Server). Bekannte Stellen werden nicht erneut geladen.
- LinkedIn begrenzt die öffentliche Jobsuche schnell (HTTP 429). JobRadar stoppt LinkedIn dann für den Lauf und macht
  beim nächsten Lauf weiter. Die automatisierte Abfrage widerspricht den Nutzungsbedingungen von LinkedIn; der
  LinkedIn-Login der Nutzer wird nie verwendet oder gespeichert. Wer das nicht möchte, schaltet die Quelle ab und
  fügt LinkedIn-Stellen per Link hinzu.
- Portale ändern ihren Seitenaufbau gelegentlich. Wenn eine Quelle unter „Quellen“ keine Treffer mehr liefert,
  ist meist der Parser in `app/sources/` anzupassen.

## Lokal testen

```bash
docker compose -f docker-compose.local.yml up --build   # → http://localhost:8000
# oder ohne Docker:
pip install -r requirements.txt pytest && pytest -q
DATA_DIR=./data COOKIE_SECURE=false uvicorn app.main:app --reload
```

## Aufbau

```
app/
  main.py          Web-App (FastAPI), Routen, Login
  db.py            Datenbank (SQLite in /data)
  crawler.py       Suchläufe, Bewertung, Hintergrundaufgaben, Zeitplan
  scoring.py       Fit-Heuristik und Entfernungsgewichtung
  ai.py            Claude-/OpenAI-Aufrufe, Prompts für Bewertung und Anschreiben
  geo.py           Orte → Koordinaten (Tabelle der Region + OpenStreetMap), Entfernungen
  textutil.py      PDF/DOCX-Text, Spracherkennung
  sources/         jobs.ch, LinkedIn, Workday, Arbeitsagentur, Adzuna
  templates/ static/
tests/             Parser-, Scoring- und End-to-End-Tests
```
