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

## Deployment auf Hostinger – nur über die Weboberfläche

Kein Terminal nötig. Die Compose-Datei braucht keine `.env`-Datei; alle Werte werden im Docker Manager gesetzt.

### 1. Image für den Server freigeben

Jeder Push auf `main` testet den Code und baut `ghcr.io/aarweise98/jobradar:latest` (GitHub → Actions).
Neue Pakete sind privat. Eine der beiden Varianten wählen:

- **Öffentlich (am einfachsten):** github.com → Profil → *Packages* → `jobradar` → *Package settings* →
  *Change visibility* → *Public*. Im Image stecken weder Code-Geheimnisse noch Daten.
- **Privat lassen:** github.com → Settings → Developer settings → Personal access tokens → *Tokens (classic)* →
  neues Token nur mit `read:packages`. Dann in hPanel: VPS → *Docker Manager* → *Credentials* → *+ Credential* →
  Registry *GitHub*, Benutzer `aarweise98`, Token als Passwort.
  Hinweis von Hostinger: Ein gespeicherter GitHub-Credential wird für alle Downloads von ghcr.io benutzt; läuft das
  Token ab, schlagen auch Apps aus dem Hostinger-Katalog fehl. Token dann erneuern oder den Credential löschen.

### 2. Traefik und Domain

1. hPanel → VPS → *Docker Manager*: Ist noch kein **Traefik**-Projekt vorhanden, es aus dem Katalog deployen.
2. Domain: ohne DNS-Arbeit funktioniert `<projektname>.srvNNNNNNN.hstgr.cloud` (Hostname des VPS).
   Für eine eigene Domain in hPanel → *Domains* → DNS-Zone einen A-Record auf die IP des VPS setzen.

### 3. JobRadar anlegen

hPanel → VPS → *Docker Manager* → *Compose* → **Compose manually**:

- Projektname: `jobradar`
- Inhalt: die Datei [`docker-compose.yml`](docker-compose.yml) aus diesem Repo komplett einfügen
- Umgebungsvariablen:

  | Variable | Wert | Pflicht |
  |---|---|---|
  | `DOMAIN` | z. B. `jobs.deinedomain.ch` (ohne https://) | ja |
  | `CONTACT_EMAIL` | deine E-Mail (für den Kartendienst OpenStreetMap) | empfohlen |
  | `INVITE_CODE` | frei wählbares Wort, das neue Nutzer beim Registrieren angeben müssen | empfohlen |
  | `ALLOW_REGISTRATION` | `false`, sobald alle Konten angelegt sind | optional |
  | `SECRET_KEY` | leer lassen – die App erzeugt ihn einmalig und speichert ihn im Daten-Volume | optional |
  | `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | nur für die Zusatzquelle Adzuna | optional |

- *Deploy* klicken. Nach 1–2 Minuten ist die Seite unter `https://<DOMAIN>` erreichbar (Zertifikat holt Traefik).

(„Compose from URL“ funktioniert nur mit öffentlichem Repo oder Deploy-Key; „Compose manually“ ist einfacher.)

### 4. Erste Anmeldung

- `https://<DOMAIN>/register` öffnen. **Das erste Konto wird Admin** (der Einladungscode gilt erst ab dem zweiten).
- Profil & CV → Lebenslauf hochladen. Einstellungen → Wohnort, Umkreis, Suchbegriffe, Quellen, KI-Key.
- Quellen → bei jeder Quelle „Testen“, dann Stellen → „Jetzt suchen“.

### Updates

Nach einem Push wartet man, bis GitHub Actions grün ist, und klickt dann im Docker Manager beim Projekt `jobradar`
auf neu deployen bzw. Image aktualisieren. Die Daten (Datenbank, Uploads) liegen im Volume `jobradar-data` und bleiben erhalten.
Das Volume nicht löschen – darin liegt auch der automatisch erzeugte `SECRET_KEY`, der die API-Keys verschlüsselt.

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
