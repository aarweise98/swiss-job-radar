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

BROWSER_UA = os.getenv(
    "BROWSER_UA",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
)
