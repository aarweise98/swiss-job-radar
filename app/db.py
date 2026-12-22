"""Database models (SQLite via SQLAlchemy)."""
from datetime import datetime, timezone

from sqlalchemy import (
    JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text,
    UniqueConstraint, create_engine, event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from . import config


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


DEFAULT_SETTINGS: dict = {
    # where you live – used for distances
    "home_location": "Basel",
    "home_lat": None,
    "home_lon": None,
    # where the portals should search
    "search_locations": ["Basel"],
    "ideal_radius_km": 25,
    "salary_age": "-1",      # age group for the BFS salary bands: -1 all, 1 ≤29, 2 30–49, 3 ≥50
    "max_radius_km": 120,
    "languages": ["de", "en"],
    "search_terms": [
        "PMO", "Program Manager", "Portfolio Manager", "Power BI",
        "Business Intelligence", "Data Governance", "Analytics",
    ],
    "target_roles": [
        "PMO Lead", "Program Manager", "Portfolio Manager", "Business Intelligence",
        "Analytics Lead", "Data Governance", "Data Product Owner", "Data & AI Consultant",
    ],
    "extra_skills": [],
    "domains": ["pharma", "healthcare", "public sector"],
    "exclude_keywords": ["Praktikum", "Internship", "Lehrstelle", "Werkstudent"],
    "years_experience": 5,
    "seniority": "senior",  # junior | mid | senior | lead | director
    "sources": {"jobsch": True, "linkedin": True, "workday": True,
                "arbeitsagentur": False, "adzuna": True},
    "only_switzerland": True,
    "workday_urls": ["https://novartis.wd3.myworkdayjobs.com/Novartis_Careers"],
    "max_age_days": 30,
    "auto_crawl": True,
    "crawl_interval_hours": 12,
    "ai_provider": "anthropic",  # anthropic | openai
    "ai_model": "claude-sonnet-5-5",   # job assessments
    "ai_effort": "",                   # "" = model default
    "letter_model": "claude-opus-5-5", # cover letters
    "letter_effort": "high",
    "openai_base_url": "",
    "base_url": "",
    "auto_ai_top_n": 0,
    # letter header
    "full_name": "",
    "address": "",
    "phone": "",
    "email": "",
    "linkedin_url": "",
    "profile_notes": "",
    "letter_style": "",
    "letter_color": "#1F5C99",
}


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    oidc_sub: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    ai_key_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_crawl_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    documents = relationship("Document", back_populates="user", cascade="all, delete-orphan")

    def cfg(self) -> dict:
        merged = dict(DEFAULT_SETTINGS)
        merged["sources"] = dict(DEFAULT_SETTINGS["sources"])
        s = self.settings or {}
        for k, v in s.items():
            if k == "sources" and isinstance(v, dict):
                merged["sources"].update(v)
            else:
                merged[k] = v
        return merged


class Document(Base):
    """A CV or a LinkedIn profile export belonging to a user."""
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # cv | linkedin
    label: Mapped[str] = mapped_column(String(255), default="")
    filename: Mapped[str] = mapped_column(String(255), default="")
    path: Mapped[str] = mapped_column(String(500), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    user = relationship("User", back_populates="documents")


class Job(Base):
    """A posting as found on a source. Shared between users."""
    __tablename__ = "jobs"
    __table_args__ = (UniqueConstraint("source", "external_id", name="uq_source_ext"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(30), index=True)
    external_id: Mapped[str] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(String(1000), default="")
    apply_url: Mapped[str] = mapped_column(String(1000), default="")
    title: Mapped[str] = mapped_column(String(500), default="")
    company: Mapped[str] = mapped_column(String(300), default="")
    location_text: Mapped[str] = mapped_column(String(500), default="")
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lon: Mapped[float | None] = mapped_column(Float, nullable=True)
    description: Mapped[str] = mapped_column(Text, default="")
    language: Mapped[str] = mapped_column(String(5), default="")
    posted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    detail_loaded: Mapped[bool] = mapped_column(Boolean, default=False)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)


class UserJob(Base):
    """Per-user view on a job: scores, distance, status, letter."""
    __tablename__ = "user_jobs"
    __table_args__ = (UniqueConstraint("user_id", "job_id", name="uq_user_job"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    fit: Mapped[float] = mapped_column(Float, default=0)
    fit_details: Mapped[dict] = mapped_column(JSON, default=dict)
    distance_km: Mapped[float | None] = mapped_column(Float, nullable=True)
    priority: Mapped[float] = mapped_column(Float, default=0)
    language_ok: Mapped[bool] = mapped_column(Boolean, default=True)
    ai_fit: Mapped[float | None] = mapped_column(Float, nullable=True)
    ai_result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="neu")
    status_history: Mapped[list] = mapped_column(JSON, default=list)
    cv_tailored: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    letter_text: Mapped[str] = mapped_column(Text, default="")
    letter_lang: Mapped[str] = mapped_column(String(5), default="")
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    job = relationship("Job")


class GeoCache(Base):
    __tablename__ = "geocache"
    query: Mapped[str] = mapped_column(String(300), primary_key=True)
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lon: Mapped[float | None] = mapped_column(Float, nullable=True)
    label: Mapped[str] = mapped_column(String(500), default="")
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TaskRun(Base):
    """Background runs (crawl, AI batch) with a readable log."""
    __tablename__ = "task_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="crawl")
    status: Mapped[str] = mapped_column(String(20), default="running")  # running|done|error
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    log: Mapped[str] = mapped_column(Text, default="")
    stats: Mapped[dict] = mapped_column(JSON, default=dict)


config.DATA_DIR.mkdir(parents=True, exist_ok=True)
config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

engine = create_engine(
    f"sqlite:///{config.DB_PATH}",
    connect_args={"check_same_thread": False, "timeout": 30},
)


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_conn, _):
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA busy_timeout=30000")
    cur.close()


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db() -> None:
    Base.metadata.create_all(engine)
    # light-weight migrations for columns added after the first release
    with engine.begin() as con:
        cols = {r[1] for r in con.exec_driver_sql("PRAGMA table_info(user_jobs)")}
        if "status_history" not in cols:
            con.exec_driver_sql("ALTER TABLE user_jobs ADD COLUMN status_history JSON DEFAULT '[]'")
        ucols = {r[1] for r in con.exec_driver_sql("PRAGMA table_info(users)")}
        if "oidc_sub" not in ucols:
            con.exec_driver_sql("ALTER TABLE users ADD COLUMN oidc_sub VARCHAR(255)")
        if "cv_tailored" not in cols:
            con.exec_driver_sql("ALTER TABLE user_jobs ADD COLUMN cv_tailored JSON")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
