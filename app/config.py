"""Runtime configuration, read from environment variables."""
import os
import secrets
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on", "ja")


DATA_DIR = Path(os.getenv("DATA_DIR", "/data"))
UPLOAD_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "jobradar.sqlite3"

SECRET_KEY = os.getenv("SECRET_KEY", "")
if not SECRET_KEY:
    # Development fallback. In production SECRET_KEY must be set, otherwise
    # sessions and stored API keys are lost on every restart.
    _f = DATA_DIR / ".secret_key"
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if _f.exists():
            SECRET_KEY = _f.read_text().strip()
        else:
            SECRET_KEY = secrets.token_urlsafe(48)
            _f.write_text(SECRET_KEY)
    except OSError:
        SECRET_KEY = secrets.token_urlsafe(48)

APP_NAME = os.getenv("APP_NAME", "JobRadar")
BASE_URL = os.getenv("BASE_URL", "").rstrip("/")
ALLOW_REGISTRATION = _bool("ALLOW_REGISTRATION", True)
INVITE_CODE = os.getenv("INVITE_CODE", "").strip()
COOKIE_SECURE = _bool("COOKIE_SECURE", True)
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "admin@example.com")

# Scheduler: how often to look for users whose automatic search is due
SCHEDULER_ENABLED = _bool("SCHEDULER_ENABLED", True)
SCHEDULER_CHECK_MINUTES = int(os.getenv("SCHEDULER_CHECK_MINUTES", "30"))

# Optional job sources that need server-wide keys
ADZUNA_APP_ID = os.getenv("ADZUNA_APP_ID", "").strip()
ADZUNA_APP_KEY = os.getenv("ADZUNA_APP_KEY", "").strip()

# Crawl limits per run and user (protects the portals and your IP)
MAX_DETAILS_PER_RUN = int(os.getenv("MAX_DETAILS_PER_RUN", "120"))
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "10"))

# Sign-in with OpenID Connect (PocketID, Authentik, Keycloak …) – also editable under Admin
OIDC_ISSUER = os.getenv("OIDC_ISSUER", "").strip().rstrip("/")
OIDC_CLIENT_ID = os.getenv("OIDC_CLIENT_ID", "").strip()
OIDC_CLIENT_SECRET = os.getenv("OIDC_CLIENT_SECRET", "").strip()
OIDC_BUTTON_LABEL = os.getenv("OIDC_BUTTON_LABEL", "Mit PocketID anmelden")
OIDC_AUTO_CREATE = _bool("OIDC_AUTO_CREATE", True)
OIDC_TRUST_EMAIL = _bool("OIDC_TRUST_EMAIL", True)
OIDC_ALLOWED_GROUP = os.getenv("OIDC_ALLOWED_GROUP", "").strip()
OIDC_ADMIN_GROUP = os.getenv("OIDC_ADMIN_GROUP", "").strip()
OIDC_ONLY = _bool("OIDC_ONLY", False)

BROWSER_UA = os.getenv(
    "BROWSER_UA",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
)


# ---- settings an admin can change in the app (stored in the data volume, override the environment) ----
EDITABLE = {
    # name: (type, label, help, needs_restart, secret)
    "ALLOW_REGISTRATION": (bool, "Registrierung offen", "Neue Nutzer können sich selbst ein Konto anlegen.", False, False),
    "INVITE_CODE": (str, "Einladungscode", "Leer = Registrierung ohne Code (falls offen).", False, False),
    "CONTACT_EMAIL": (str, "Kontakt-E-Mail", "Wird beim Geocoding (OpenStreetMap) als Kontakt mitgeschickt.", False, False),
    "MAX_DETAILS_PER_RUN": (int, "Detailseiten pro Suche", "Wie viele Stellenseiten eine Suche höchstens öffnet.", False, False),
    "MAX_UPLOAD_MB": (int, "Maximale Upload-Grösse (MB)", "Für Lebensläufe, Zeugnisse und Zertifikate.", False, False),
    "ADZUNA_APP_ID": (str, "Adzuna App-ID", "Optional, für die Quelle Adzuna.", False, False),
    "ADZUNA_APP_KEY": (str, "Adzuna App-Key", "Optional, für die Quelle Adzuna.", False, True),
    "OIDC_ISSUER": (str, "OIDC: Issuer-URL", "Adresse deines Anmeldedienstes, z. B. https://login.weise.uk", False, False),
    "OIDC_CLIENT_ID": (str, "OIDC: Client-ID", "Aus dem OIDC-Client, den du im Anmeldedienst für JobRadar anlegst.", False, False),
    "OIDC_CLIENT_SECRET": (str, "OIDC: Client-Secret", "Aus demselben OIDC-Client.", False, True),
    "OIDC_BUTTON_LABEL": (str, "OIDC: Beschriftung des Anmeldeknopfs", "Text auf der Anmeldeseite.", False, False),
    "OIDC_AUTO_CREATE": (bool, "OIDC: Konten automatisch anlegen",
                         "Wer sich über den Anmeldedienst anmeldet und noch kein Konto hat, bekommt eines.", False, False),
    "OIDC_TRUST_EMAIL": (bool, "OIDC: E-Mail-Adressen vertrauen",
                         "Bestehende Konten mit gleicher E-Mail werden beim ersten Anmelden verknüpft. Nur an, wenn Nutzer "
                         "ihre E-Mail im Anmeldedienst nicht selbst ändern können oder sie bestätigt wird.", False, False),
    "OIDC_ALLOWED_GROUP": (str, "OIDC: Nur diese Gruppe darf rein", "Leer = alle Nutzer des Anmeldedienstes.", False, False),
    "OIDC_ADMIN_GROUP": (str, "OIDC: Admin-Gruppe", "Mitglieder dieser Gruppe werden Admin. Leer = Rollen nur hier verwalten.",
                         False, False),
    "OIDC_ONLY": (bool, "OIDC: Nur noch über den Anmeldedienst anmelden",
                  "Blendet Passwort-Anmeldung und Registrierung aus. Notzugang für Admins: /login?lokal=1", False, False),
    "SCHEDULER_CHECK_MINUTES": (int, "Automatische Suche: Prüfintervall (Minuten)", "Wie oft geprüft wird, ob eine automatische Suche fällig ist.", True, False),
}
ENV_DEFAULTS = {k: globals()[k] for k in EDITABLE}
_OVERRIDES = DATA_DIR / "app_settings.json"


def overrides() -> dict:
    import json
    try:
        return json.loads(_OVERRIDES.read_text())
    except (OSError, ValueError):
        return {}


def apply_overrides() -> None:
    """Set module attributes from the saved overrides, so all code sees the current values."""
    from . import security
    ov = overrides()
    for k, (typ, *_rest) in EDITABLE.items():
        if k not in ov:
            globals()[k] = ENV_DEFAULTS[k]
            continue
        v = ov[k]
        if EDITABLE[k][4] and v:
            v = security.decrypt(v)
        try:
            globals()[k] = typ(v) if typ is not bool else bool(v)
        except (TypeError, ValueError):
            globals()[k] = ENV_DEFAULTS[k]


def save_overrides(changes: dict, reset: list[str]) -> None:
    import json
    from . import security
    ov = overrides()
    for k in reset:
        ov.pop(k, None)
    for k, v in changes.items():
        if k in EDITABLE:
            ov[k] = security.encrypt(v) if (EDITABLE[k][4] and v) else v
    _OVERRIDES.write_text(json.dumps(ov, indent=1))
    apply_overrides()
