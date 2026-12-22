"""JobRadar – FastAPI application."""
import io
import logging
import re
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlparse

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from starlette.middleware.sessions import SessionMiddleware

from . import ai, oidc, config, radar, security
from .crawler import TASKS, ai_evaluate_one, dedupe_key, share_ai, supporting_docs, cleanup_stale_tasks, home_coords, scheduled_check, score_user_job, user_profile
from .db import DEFAULT_SETTINGS, Document, Job, TaskRun, User, UserJob, get_db, init_db, utcnow
from .geo import geocode
from .scoring import profile_skills
from .sources import SOURCE_LABELS, SOURCES
from .sources.adzuna import AdzunaSource
from .sources.base import JobStub, SourceBlocked
from .sources.workday import parse_workday_url
from .textutil import detect_language, extract_text, norm

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("jobradar")
BASE_DIR = Path(__file__).parent
STATUSES = ["neu", "interessant", "beworben", "interview", "angebot", "abgesagt", "ausgeblendet"]
DOC_KINDS = {"cv": "Lebenslauf", "linkedin": "LinkedIn", "zeugnis": "Arbeitszeugnis", "zertifikat": "Zertifikat",
             "diplom": "Diplom"}
APPLIED = ["beworben", "interview", "angebot"]
SOURCE_RANK = {"workday": 0, "jobsch": 1, "arbeitsagentur": 2, "adzuna": 3, "linkedin": 4, "manuell": 0}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    config.apply_overrides()
    cleanup_stale_tasks()
    from . import salary
    salary.warm_up()
    from .crawler import rescore_outdated_users
    rescore_outdated_users()
    sched = None
    if config.SCHEDULER_ENABLED:
        from apscheduler.schedulers.background import BackgroundScheduler
        sched = BackgroundScheduler(daemon=True)
        from datetime import timedelta
        sched.add_job(scheduled_check, "interval", minutes=config.SCHEDULER_CHECK_MINUTES,
                      next_run_time=datetime.now() + timedelta(minutes=2), id="auto-crawl",
                      max_instances=1, coalesce=True)
        sched.start()
    yield
    if sched:
        sched.shutdown(wait=False)


app = FastAPI(title=config.APP_NAME, lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(SessionMiddleware, secret_key=config.SECRET_KEY, session_cookie="jobradar_session",
                   max_age=60 * 60 * 24 * 30, same_site="lax", https_only=config.COOKIE_SECURE)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
def _asset_version() -> str:
    """Changes whenever a static file changes, so browsers never keep an old stylesheet after a deploy."""
    import hashlib
    h = hashlib.sha1()
    for p in sorted((BASE_DIR / "static").rglob("*")):
        if p.is_file() and p.suffix in {".css", ".js"}:
            h.update(p.read_bytes())
    return h.hexdigest()[:10]


templates = Jinja2Templates(directory=BASE_DIR / "templates")
templates.env.globals.update(app_name=config.APP_NAME, source_labels=SOURCE_LABELS, statuses=STATUSES, doc_kinds=DOC_KINDS,
                             asset_v=_asset_version())


def _fmt_date(d):
    if isinstance(d, str):
        try:
            d = datetime.fromisoformat(d)
        except ValueError:
            return d
    return d.strftime("%d.%m.%Y") if d else ""


templates.env.filters["date"] = _fmt_date


# ------------------------------------------------------------ middleware ---

@app.middleware("http")
async def same_origin_post(request: Request, call_next):
    """CSRF protection: state-changing requests must come from our own pages."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
        origin = request.headers.get("origin") or request.headers.get("referer") or ""
        if not origin or urlparse(origin).netloc != host:
            return JSONResponse({"error": "Ungültige Herkunft der Anfrage."}, status_code=403)
    return await call_next(request)


class LoginRequired(Exception):
    pass


@app.exception_handler(LoginRequired)
async def _login_required(request: Request, _exc):
    if request.headers.get("accept", "").startswith("application/json") or request.url.path.startswith("/api"):
        return JSONResponse({"error": "Nicht angemeldet."}, status_code=401)
    return RedirectResponse("/login", status_code=303)


def current_user(request: Request, db=Depends(get_db)) -> User:
    uid = request.session.get("uid")
    user = db.get(User, uid) if uid else None
    if not user:
        raise LoginRequired()
    return user


def admin_user(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "Nur für Admins.")
    return user


def flash(request: Request, msg: str, kind: str = "ok") -> None:
    request.session.setdefault("flash", []).append([kind, msg])


def render(request: Request, name: str, user: User | None = None, **ctx):
    msgs = request.session.pop("flash", [])
    running = TASKS.running_task(user.id) if user else None
    return templates.TemplateResponse(request, name, {"user": user, "flashes": msgs, "running": running, **ctx})


def remember_home(resp, user: User):
    """Let the sign-in page show this user's area next time (signed cookie, no personal data beyond the town)."""
    cfg = user.cfg()
    if cfg.get("home_lat") is None or cfg.get("home_lon") is None:
        return resp
    name = re.sub(r"^\d{4,5}\s+", "", cfg.get("home_location") or "").strip() or "Zuhause"
    resp.set_cookie(radar.COOKIE, radar.cookie_value(name, cfg["home_lat"], cfg["home_lon"],
                                                     cfg.get("ideal_radius_km", 25), cfg.get("max_radius_km", 120)),
                    max_age=60 * 60 * 24 * 365, httponly=True, samesite="lax", secure=config.COOKIE_SECURE)
    return resp


def _lines(text: str) -> list[str]:
    return [l.strip() for l in re.split(r"[\n;]", text or "") if l.strip()]


# ----------------------------------------------------------------- auth ---

@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/")
def index(request: Request):
    return RedirectResponse("/jobs" if request.session.get("uid") else "/login", status_code=303)


def _registration_open(db) -> bool:
    if config.OIDC_ONLY and oidc.enabled():
        return False
    return config.ALLOW_REGISTRATION or db.scalar(select(func.count(User.id))) == 0


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, lokal: int = 0, db=Depends(get_db)):
    return render(request, "login.html", can_register=_registration_open(db) and not config.OIDC_ONLY,
                  oidc_on=oidc.enabled(), oidc_label=config.OIDC_BUTTON_LABEL,
                  show_password=not (config.OIDC_ONLY and oidc.enabled()) or bool(lokal),
                  radar=radar.build(radar.from_cookie(request.cookies.get(radar.COOKIE))))


@app.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...), db=Depends(get_db)):
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if not user or not security.verify_password(password, user.password_hash):
        flash(request, "E-Mail oder Passwort falsch.", "error")
        return RedirectResponse("/login", status_code=303)
    if config.OIDC_ONLY and oidc.enabled() and not user.is_admin:
        flash(request, "Bitte melde dich über den Anmeldedienst an.", "error")
        return RedirectResponse("/login", status_code=303)
    request.session.clear()
    request.session["uid"] = user.id
    return remember_home(RedirectResponse("/jobs", status_code=303), user)


@app.post("/logout")
def logout(request: Request):
    id_token = request.session.get("oidc_id_token", "")
    request.session.clear()
    if id_token and oidc.enabled():
        url = oidc.logout_url(id_token, request)
        if url:
            return RedirectResponse(url, status_code=303)
    return RedirectResponse("/login", status_code=303)


@app.get("/auth/oidc/start")
def oidc_start(request: Request):
    if not oidc.enabled():
        flash(request, "Die Anmeldung über OIDC ist nicht eingerichtet.", "error")
        return RedirectResponse("/login", status_code=303)
    try:
        return RedirectResponse(oidc.start(request), status_code=303)
    except oidc.OIDCError as e:
        flash(request, str(e), "error")
        return RedirectResponse("/login", status_code=303)


@app.get("/auth/oidc/callback")
def oidc_callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = "",
                  db=Depends(get_db)):
    if error:
        flash(request, f"Anmeldung abgebrochen: {error_description or error}", "error")
        return RedirectResponse("/login", status_code=303)
    try:
        claims = oidc.finish(request, code, state)
    except oidc.OIDCError as e:
        flash(request, str(e), "error")
        return RedirectResponse("/login", status_code=303)
    grp = oidc.groups(claims)
    if config.OIDC_ALLOWED_GROUP and config.OIDC_ALLOWED_GROUP.lower() not in grp:
        flash(request, "Dein Konto im Anmeldedienst ist für JobRadar nicht freigeschaltet. Frag den Admin.", "error")
        return RedirectResponse("/login", status_code=303)
    sub = str(claims["sub"])
    email = str(claims.get("email") or "").strip().lower()
    user = db.scalar(select(User).where(User.oidc_sub == sub))
    if not user and email and (claims.get("email_verified") is True or config.OIDC_TRUST_EMAIL):
        user = db.scalar(select(User).where(User.email == email))
        if user and user.oidc_sub and user.oidc_sub != sub:
            user = None                                  # already linked to another identity
        if user:
            user.oidc_sub = sub
    if not user:
        if not config.OIDC_AUTO_CREATE:
            flash(request, "Für dieses Konto gibt es in JobRadar noch keinen Zugang. Frag den Admin.", "error")
            return RedirectResponse("/login", status_code=303)
        if not email:
            flash(request, "Der Anmeldedienst hat keine E-Mail-Adresse geliefert (Scope „email“ freigeben).", "error")
            return RedirectResponse("/login", status_code=303)
        if db.scalar(select(User).where(User.email == email)):
            flash(request, "Ein Konto mit dieser E-Mail gibt es schon. Ein Admin kann es verknüpfen, "
                           "oder „E-Mail-Adressen vertrauen“ unter Admin einschalten.", "error")
            return RedirectResponse("/login", status_code=303)
        first = db.scalar(select(func.count(User.id))) == 0
        s = dict(DEFAULT_SETTINGS)
        s["email"] = email
        if claims.get("name"):
            s["full_name"] = str(claims["name"])
        user = User(email=email, password_hash=security.hash_password(secrets.token_urlsafe(32)), is_admin=first,
                    settings=s, oidc_sub=sub)
        db.add(user)
        flash(request, "Willkommen! Lade als Erstes deinen Lebenslauf hoch und prüfe die Einstellungen.")
    if config.OIDC_ADMIN_GROUP:
        user.is_admin = config.OIDC_ADMIN_GROUP.lower() in grp
    db.commit()
    request.session.clear()
    request.session["uid"] = user.id
    request.session["oidc_id_token"] = claims.get("_id_token", "")[:4000]
    return remember_home(RedirectResponse("/jobs", status_code=303), user)


@app.get("/register", response_class=HTMLResponse)
def register_page(request: Request, db=Depends(get_db)):
    if not _registration_open(db):
        flash(request, "Registrierung ist deaktiviert.", "error")
        return RedirectResponse("/login", status_code=303)
    return render(request, "register.html", need_code=bool(config.INVITE_CODE) and db.scalar(select(func.count(User.id))) > 0,
                  radar=radar.build(radar.from_cookie(request.cookies.get(radar.COOKIE))))


@app.post("/register")
def register(request: Request, email: str = Form(...), password: str = Form(...), password2: str = Form(...),
             invite: str = Form(""), db=Depends(get_db)):
    if not _registration_open(db):
        return RedirectResponse("/login", status_code=303)
    first = db.scalar(select(func.count(User.id))) == 0
    email = email.strip().lower()
    err = None
    if config.INVITE_CODE and not first and invite.strip() != config.INVITE_CODE:
        err = "Einladungscode ist falsch."
    elif not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        err = "Bitte eine gültige E-Mail-Adresse angeben."
    elif len(password) < 10:
        err = "Das Passwort braucht mindestens 10 Zeichen."
    elif password != password2:
        err = "Die Passwörter stimmen nicht überein."
    elif db.scalar(select(User).where(User.email == email)):
        err = "Diese E-Mail ist bereits registriert."
    if err:
        flash(request, err, "error")
        return RedirectResponse("/register", status_code=303)
    s = dict(DEFAULT_SETTINGS)
    s["email"] = email
    user = User(email=email, password_hash=security.hash_password(password), is_admin=first, settings=s)
    db.add(user)
    db.commit()
    request.session.clear()
    request.session["uid"] = user.id
    flash(request, "Willkommen! Lade als Erstes deinen Lebenslauf hoch und prüfe die Einstellungen.")
    return RedirectResponse("/profile", status_code=303)


# ----------------------------------------------------------------- jobs ---

NEW_DAYS = 7


def _filtered_items(db, user: User, q: str = "", min_fit: int = 0, max_km: int | None = None,
                    status: str = "aktiv", source: str = "", sort: str = "priority", lang: str = "ok", neu: int = 0):
    """The job list exactly as the user sees it: filtered, deduplicated, sorted. → (items, max_km)"""
    cfg = user.cfg()
    if max_km is None:
        max_km = int(cfg.get("max_radius_km", 120))
    stmt = select(UserJob).join(Job).where(UserJob.user_id == user.id)
    if status == "aktiv":       # still to look at or to apply for
        stmt = stmt.where(UserJob.status.notin_(["ausgeblendet", "abgesagt", *APPLIED]))
    elif status == "bewerbungen":
        stmt = stmt.where(UserJob.status.in_(APPLIED))
    elif status in STATUSES:
        stmt = stmt.where(UserJob.status == status)
    if source:
        stmt = stmt.where(Job.source == source)
    if neu:          # found in the last days and not looked at yet
        from datetime import timedelta
        stmt = stmt.where(UserJob.status == "neu", UserJob.first_seen >= utcnow() - timedelta(days=NEW_DAYS))
    if lang == "ok":
        stmt = stmt.where(UserJob.language_ok.is_(True))
    if min_fit:
        stmt = stmt.where(func.coalesce(UserJob.ai_fit, UserJob.fit) >= min_fit)
    if max_km:
        stmt = stmt.where((UserJob.distance_km.is_(None)) | (UserJob.distance_km <= max_km))
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where((Job.title.ilike(like)) | (Job.company.ilike(like)) | (Job.location_text.ilike(like)))
    order = {
        "priority": UserJob.priority.desc(),
        "fit": func.coalesce(UserJob.ai_fit, UserJob.fit).desc(),
        "date": func.coalesce(Job.posted_at, UserJob.first_seen).desc(),
        "distance": func.coalesce(UserJob.distance_km, 9999).asc(),
    }.get(sort, UserJob.priority.desc())
    rows = db.scalars(stmt.order_by(order)).all()
    if cfg.get("only_switzerland", True):
        from .crawler import outside_switzerland
        rows = [r for r in rows if not outside_switzerland(r.job)]

    groups: dict[str, list[UserJob]] = {}
    for uj in rows:
        groups.setdefault(dedupe_key(uj.job), []).append(uj)
    items = []
    for members in groups.values():
        rep = sorted(members, key=lambda x: (SOURCE_RANK.get(x.job.source, 9), -x.priority))[0]
        others = [m for m in members if m is not rep]
        items.append((rep, others))
    keyfn = {
        "priority": lambda it: -it[0].priority,
        "fit": lambda it: -(it[0].ai_fit if it[0].ai_fit is not None else it[0].fit),
        "date": lambda it: -(it[0].job.posted_at or it[0].first_seen).timestamp(),
        "distance": lambda it: it[0].distance_km if it[0].distance_km is not None else 9999,
    }.get(sort)
    if keyfn:
        items.sort(key=keyfn)
    return items, max_km


@app.get("/jobs", response_class=HTMLResponse)
def jobs_page(request: Request, user: User = Depends(current_user), db=Depends(get_db),
              q: str = "", min_fit: int = 0, max_km: int | None = None, status: str = "aktiv",
              source: str = "", sort: str = "priority", lang: str = "ok", page: int = 1, neu: int = 0):
    from datetime import timedelta
    cfg = user.cfg()
    items, max_km = _filtered_items(db, user, q, min_fit, max_km, status, source, sort, lang, neu)
    new_items, _ = (items, max_km) if neu else _filtered_items(db, user, q, min_fit, max_km, status, source, sort, lang, 1)
    new_count = len(new_items)
    new_since = utcnow() - timedelta(days=3)
    ai_open = sum(1 for rep, others in items if rep.ai_fit is None and all(o.ai_fit is None for o in others))
    per_page = 50
    total = len(items)
    pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(page, pages))
    items = items[(page - 1) * per_page: page * per_page]
    from . import salary
    pay = {}
    if True:
        for rep, _ in items:
            pr = salary.posted_range(rep.job.description or "")
            if pr and pr["yearly"]:
                pay[rep.id] = f"CHF {round(pr['lo'] / 1000)}–{round(pr['hi'] / 1000)}k laut Inserat"
                continue
            b = salary.band(rep.job, cfg.get("salary_age", "-1"))
            if b:
                pay[rep.id] = salary.short_year(b)

    has_cv = db.scalar(select(Document.id).where(Document.user_id == user.id, Document.kind == "cv")) is not None
    last = db.scalar(select(TaskRun).where(TaskRun.user_id == user.id).order_by(TaskRun.id.desc()).limit(1))
    params = {"q": q, "min_fit": min_fit, "max_km": max_km, "status": status, "source": source,
              "sort": sort, "lang": lang, "neu": neu}
    return render(request, "jobs.html", user, items=items, total=total, page=page, pages=pages,
                  params=params, qs=lambda **kw: urlencode({**params, **kw}), has_cv=has_cv,
                  has_key=bool(user.ai_key_enc), last_task=last, cfg=cfg, ai_open=ai_open, pay=pay, new_count=new_count, new_since=new_since)


@app.get("/karte", response_class=HTMLResponse)
def map_page(request: Request, user: User = Depends(current_user), db=Depends(get_db),
             q: str = "", min_fit: int = 0, max_km: int | None = None, status: str = "aktiv"):
    from . import jobmap
    cfg = user.cfg()
    items, max_km = _filtered_items(db, user, q, min_fit, max_km, status)
    home = home_coords(user)
    name = re.sub(r"^\d{4,5}\s+", "", cfg.get("home_location") or "").strip() or "Zuhause"
    swiss = bool(home) and radar.build({"n": name, "la": home[0], "lo": home[1], "i": 25, "m": 60})["swiss"]
    jmap = jobmap.build(home, name, swiss, float(cfg.get("ideal_radius_km", 25)), max_km, items)
    return render(request, "map.html", user, jmap=jmap, total=len(items),
                  params={"q": q, "min_fit": min_fit, "max_km": max_km, "status": status})


def _own_uj(db, user: User, uj_id: int) -> UserJob:
    uj = db.get(UserJob, uj_id)
    if not uj or uj.user_id != user.id:
        raise HTTPException(404, "Stelle nicht gefunden.")
    return uj


@app.get("/jobs/{uj_id}", response_class=HTMLResponse)
def job_detail(request: Request, uj_id: int, isco: str = "", user: User = Depends(current_user), db=Depends(get_db)):
    from . import salary
    uj = _own_uj(db, user, uj_id)
    job = uj.job
    swiss_default = not re.search(r"\b(deutschland|germany)\b", norm(job.location_text)) and job.source != "arbeitsagentur"
    lang_default = uj.letter_lang or ("de" if job.language == "de" else "en")
    cfg = user.cfg()
    band = salary.band(job, cfg.get("salary_age", "-1"), isco or None)
    from . import cvopt
    cv, _li = user_profile(db, user)
    ats = (cvopt.ats_check(cv, job, cfg.get("extra_skills", []) + [cfg.get("profile_notes", "")])
           if cv.strip() else None)
    return render(request, "job.html", user, uj=uj, job=job, has_key=bool(user.ai_key_enc),
                  swiss_default=swiss_default, lang_default=lang_default, band=band,
                  posted_pay=salary.posted_range(job.description or ""), isco_groups=salary.GROUPS, chf=salary.chf, ats=ats,
                  cv_positions=cvopt.positions(uj.cv_tailored) if uj.cv_tailored else [])


@app.post("/jobs/{uj_id}/cv")
def job_cv(uj_id: int, lang: str = Form("en"), swiss: str = Form("1"),
           user: User = Depends(current_user), db=Depends(get_db)):
    uj = _own_uj(db, user, uj_id)
    if not user.ai_key_enc:
        return JSONResponse({"error": "Kein API-Key hinterlegt."}, status_code=400)
    cv, li = user_profile(db, user)
    if not cv.strip():
        return JSONResponse({"error": "Bitte zuerst einen Lebenslauf hochladen."}, status_code=400)
    try:
        res = ai.tailor_cv(user.cfg(), security.decrypt(user.ai_key_enc), uj.job, cv, li,
                           docs=supporting_docs(db, user), lang="de" if lang == "de" else "en", swiss=swiss == "1")
    except ai.AIError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    res["at"] = utcnow().isoformat(timespec="seconds")
    uj.cv_tailored = res
    db.commit()
    return {"ok": True}


@app.get("/jobs/{uj_id}/cv.{ext}")
def job_cv_file(uj_id: int, ext: str, user: User = Depends(current_user), db=Depends(get_db)):
    from . import cvopt
    uj = _own_uj(db, user, uj_id)
    if not uj.cv_tailored or ext not in ("docx", "pdf"):
        raise HTTPException(404, "Noch kein zugeschnittener Lebenslauf.")
    cfg = user.cfg()
    data = cvopt.build_docx(uj.cv_tailored, cfg) if ext == "docx" else cvopt.build_pdf(uj.cv_tailored, cfg)
    media = ("application/vnd.openxmlformats-officedocument.wordprocessingml.document" if ext == "docx"
             else "application/pdf")
    return StreamingResponse(io.BytesIO(data), media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{cvopt.filename(cfg, uj.job.company, ext)}"'})


@app.post("/jobs/{uj_id}/status")
def job_status(uj_id: int, status: str = Form(...), notes: str | None = Form(None),
               user: User = Depends(current_user), db=Depends(get_db)):
    uj = _own_uj(db, user, uj_id)
    if status not in STATUSES:
        raise HTTPException(400, "Unbekannter Status")
    if status != uj.status:
        hist = list(uj.status_history or [])
        if not hist and uj.status != "neu":
            hist.append({"s": uj.status, "at": None})
        hist.append({"s": status, "at": utcnow().isoformat(timespec="seconds")})
        uj.status_history = hist
    uj.status = status
    if notes is not None:
        uj.notes = notes[:5000]
    db.commit()
    return {"ok": True, "status": uj.status}


@app.post("/jobs/{uj_id}/ai")
def job_ai(uj_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    uj = _own_uj(db, user, uj_id)
    try:
        res = ai_evaluate_one(db, user, uj)
    except ai.AIError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    share_ai(db, uj)
    return {"ok": True, "result": res, "priority": uj.priority}


@app.post("/jobs/{uj_id}/letter")
def job_letter(uj_id: int, lang: str = Form("de"), swiss: str = Form("1"), extra: str = Form(""),
               user: User = Depends(current_user), db=Depends(get_db)):
    uj = _own_uj(db, user, uj_id)
    cv, li = user_profile(db, user)
    if not cv.strip():
        return JSONResponse({"error": "Bitte zuerst einen Lebenslauf hochladen."}, status_code=400)
    try:
        text = ai.write_letter(user.cfg(), security.decrypt(user.ai_key_enc), uj.job, cv, li,
                               "de" if lang == "de" else "en", swiss == "1", extra)
    except ai.AIError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    uj.letter_text = text
    uj.letter_lang = lang
    db.commit()
    return {"ok": True, "text": text}


@app.post("/jobs/{uj_id}/letter/save")
def job_letter_save(uj_id: int, text: str = Form(""), user: User = Depends(current_user), db=Depends(get_db)):
    uj = _own_uj(db, user, uj_id)
    uj.letter_text = text[:30000]
    db.commit()
    return {"ok": True}


@app.get("/jobs/{uj_id}/letter.{ext}")
def job_letter_file(uj_id: int, ext: str, user: User = Depends(current_user), db=Depends(get_db)):
    from . import letter
    uj = _own_uj(db, user, uj_id)
    if not (uj.letter_text or "").strip():
        raise HTTPException(404, "Noch kein Anschreiben gespeichert.")
    cfg = user.cfg()
    if ext == "pdf":
        data, mime = letter.build_pdf(uj.letter_text, cfg), "application/pdf"
    elif ext == "docx":
        data = letter.build_docx(uj.letter_text, cfg)
        mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        raise HTTPException(404)
    name = letter.filename(cfg, uj.job.company, ext)
    return StreamingResponse(io.BytesIO(data), media_type=mime,
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/overview", response_class=HTMLResponse)
def overview(request: Request, alle: int = 0, user: User = Depends(current_user), db=Depends(get_db)):
    from . import funnel
    rows = db.execute(select(UserJob.status_history, UserJob.status, UserJob.id)
                      .where(UserJob.user_id == user.id)).all()
    links, totals = funnel.flows([(h, s) for h, s, _ in rows], include_unseen=bool(alle))
    _, all_totals = funnel.flows([(h, s) for h, s, _ in rows], include_unseen=True)
    applied = db.scalars(select(UserJob).where(UserJob.user_id == user.id,
                                               UserJob.status.in_(APPLIED))
                         .order_by(UserJob.updated_at.desc())).all()
    return render(request, "overview.html", user, svg=funnel.render_svg(links, totals),
                  k=funnel.kpis(all_totals), totals=totals, nodes=funnel.NODES, alle=bool(alle),
                  links=sorted(links.items(), key=lambda kv: -kv[1]), applied=applied)


@app.post("/jobs/add")
def job_add(request: Request, url: str = Form(""), title: str = Form(""), company: str = Form(""),
            location: str = Form(""), text: str = Form(""), user: User = Depends(current_user), db=Depends(get_db)):
    """Add a posting manually – by link (jobs.ch, LinkedIn, Workday) or by pasted text."""
    cfg = user.cfg()
    url = url.strip()
    stub = None
    try:
        if m := re.search(r"jobs\.ch/\w+/[\w-]+/detail/([0-9a-f-]{36})", url):
            src = SOURCES["jobsch"](cfg)
            stub = src.load_detail(JobStub("jobsch", m.group(1), f"https://www.jobs.ch/en/vacancies/detail/{m.group(1)}/"))
        elif m := re.search(r"linkedin\.com/jobs/view/(?:[^/?]*-)?(\d{8,})", url):
            src = SOURCES["linkedin"](cfg)
            stub = src.load_detail(JobStub("linkedin", m.group(1), f"https://www.linkedin.com/jobs/view/{m.group(1)}/"))
        elif parse_workday_url(url):
            host, tenant, site = parse_workday_url(url)
            path = urlparse(url).path
            path = path[path.find("/job/"):] if "/job/" in path else ""
            if path:
                src = SOURCES["workday"](cfg)
                stub = src.load_detail(JobStub("workday", f"{tenant}:{path}", url, apply_url=url,
                                               company=tenant.capitalize(),
                                               meta={"api": f"https://{host}/wday/cxs/{tenant}/{site}{path}"}))
    except SourceBlocked as e:
        flash(request, f"Konnte den Link nicht laden: {e}", "error")
    except Exception as e:  # noqa: BLE001
        flash(request, f"Konnte den Link nicht automatisch lesen ({type(e).__name__}). Text wird manuell übernommen.", "error")
    if stub is None or not stub.title:
        if not (title.strip() and (text.strip() or url)):
            flash(request, "Bitte Titel und Beschreibung (oder einen lesbaren Link) angeben.", "error")
            return RedirectResponse("/jobs", status_code=303)
        stub = JobStub("manuell", uuid.uuid4().hex, url, title=title.strip(), company=company.strip(),
                       location_text=location.strip(), description=text.strip(), apply_url=url,
                       detail_loaded=True, posted_at=datetime.now())
    else:
        stub.title = title.strip() or stub.title
        stub.company = company.strip() or stub.company
        stub.location_text = location.strip() or stub.location_text
        if text.strip() and not stub.description:
            stub.description = text.strip()
    from .crawler import _upsert_job
    job = _upsert_job(db, stub)
    db.flush()
    uj = db.scalar(select(UserJob).where(UserJob.user_id == user.id, UserJob.job_id == job.id))
    if not uj:
        uj = UserJob(user_id=user.id, job_id=job.id, status="interessant")
        db.add(uj)
    uj.job = job
    cv, li = user_profile(db, user)
    profile = "\n".join([cv, li, cfg.get("profile_notes", "")])
    score_user_job(uj, job, cfg, profile, profile_skills(profile, cfg), home_coords(user))
    db.commit()
    flash(request, "Stelle hinzugefügt.")
    return RedirectResponse(f"/jobs/{uj.id}", status_code=303)


# ---------------------------------------------------------------- tasks ---

@app.post("/crawl")
def crawl_start(user: User = Depends(current_user)):
    tid = TASKS.start(user.id, "crawl")
    return {"ok": tid is not None, "task": tid, "msg": None if tid else "Es läuft bereits eine Aufgabe."}


@app.post("/ai-batch")
def ai_batch_start(n: int = Form(10), q: str = Form(""), min_fit: str = Form("0"), max_km: str = Form(""),
                   status: str = Form("aktiv"), source: str = Form(""), sort: str = Form("priority"),
                   lang: str = Form("ok"), neu: str = Form("0"), user: User = Depends(current_user), db=Depends(get_db)):
    """Rate the first n not-yet-rated jobs of the list as currently filtered and sorted."""
    if not user.ai_key_enc:
        return JSONResponse({"error": "Kein API-Key hinterlegt."}, status_code=400)
    km = int(max_km) if max_km.strip().isdigit() else None
    mf = int(min_fit) if min_fit.strip().isdigit() else 0
    items, _ = _filtered_items(db, user, q, mf, km, status, source, sort, lang, 1 if neu == "1" else 0)
    n = max(1, min(50, n))
    ids = [rep.id for rep, others in items
           if rep.ai_fit is None and all(o.ai_fit is None for o in others)][:n]
    if not ids:
        return {"ok": False, "msg": "Alle Stellen in dieser Ansicht sind bereits mit KI bewertet."}
    tid = TASKS.start(user.id, "ai", len(ids), ids)
    return {"ok": tid is not None, "task": tid, "count": len(ids),
            "msg": None if tid else "Es läuft bereits eine Aufgabe."}


@app.get("/tasks/latest")
def task_latest(user: User = Depends(current_user), db=Depends(get_db)):
    tr = db.scalar(select(TaskRun).where(TaskRun.user_id == user.id).order_by(TaskRun.id.desc()).limit(1))
    if not tr:
        return {"task": None}
    return {"task": {"id": tr.id, "kind": tr.kind, "status": tr.status, "log": tr.log,
                     "started": tr.started_at.isoformat(), "stats": tr.stats}}


# -------------------------------------------------------------- profile ---

@app.get("/profile", response_class=HTMLResponse)
def profile_page(request: Request, user: User = Depends(current_user), db=Depends(get_db)):
    docs = db.scalars(select(Document).where(Document.user_id == user.id).order_by(Document.uploaded_at.desc())).all()
    cv, li = user_profile(db, user)
    cfg = user.cfg()
    prof = profile_skills("\n".join([cv, li, cfg.get("profile_notes", "")]), cfg)
    from . import skillmap
    market = skillmap.analyse(db, user.id, prof) if cv.strip() else None
    assess = cfg.get("skill_assessment")
    spider = skillmap.render_svg(assess["areas"]) if assess and assess.get("areas") else None
    spider_m = skillmap.render_svg(assess["areas"], compact=True) if spider else None
    stale = bool(assess) and assess.get("cv_hash") != _cv_hash(cv, li + supporting_docs(db, user), cfg)
    return render(request, "profile.html", user, docs=docs, cfg=cfg, skills=sorted(prof), market=market,
                  assess=assess, spider=spider, spider_m=spider_m, stale=stale, has_key=bool(user.ai_key_enc), has_cv=bool(cv.strip()))


def _cv_hash(cv: str, li: str, cfg: dict) -> str:
    import hashlib
    return hashlib.sha1("\n".join([cv, li, cfg.get("profile_notes", ""), *cfg.get("extra_skills", [])])
                        .encode()).hexdigest()[:12]


@app.post("/profile/assessment")
def profile_assessment(user: User = Depends(current_user), db=Depends(get_db)):
    """One AI call: realistic level per competence area next to what the user's target jobs expect."""
    from . import skillmap
    if not user.ai_key_enc:
        return JSONResponse({"error": "Für die Einordnung brauchst du einen API-Key unter Einstellungen."}, status_code=400)
    cv, li = user_profile(db, user)
    if not cv.strip():
        return JSONResponse({"error": "Bitte zuerst einen Lebenslauf hochladen."}, status_code=400)
    cfg = user.cfg()
    prof = profile_skills("\n".join([cv, li, cfg.get("profile_notes", "")]), cfg)
    market = skillmap.analyse(db, user.id, prof) or {"n": 0, "titles": cfg.get("target_roles", []), "skills": []}
    if not market.get("titles"):
        market["titles"] = cfg.get("target_roles", [])
    try:
        res = ai.assess_profile(cfg, security.decrypt(user.ai_key_enc), cv, li, skillmap.AREAS, market,
                                docs=supporting_docs(db, user))
    except ai.AIError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    res["at"] = utcnow().isoformat(timespec="seconds")
    res["cv_hash"] = _cv_hash(cv, li + supporting_docs(db, user), cfg)
    res["market_n"] = market.get("n", 0)
    s = dict(user.settings or {})
    s["skill_assessment"] = res
    user.settings = s
    db.commit()
    return {"ok": True}


@app.post("/profile/upload")
async def profile_upload(request: Request, kind: str = Form("cv"), label: str = Form(""),
                         file: UploadFile = File(...), user: User = Depends(current_user), db=Depends(get_db)):
    data = await file.read()
    if len(data) > config.MAX_UPLOAD_MB * 1024 * 1024:
        flash(request, f"Datei ist grösser als {config.MAX_UPLOAD_MB} MB.", "error")
        return RedirectResponse("/profile", status_code=303)
    fname = Path(file.filename or "upload").name
    try:
        text = extract_text(fname, data)
    except Exception as e:  # noqa: BLE001
        flash(request, f"Konnte die Datei nicht lesen: {e}", "error")
        return RedirectResponse("/profile", status_code=303)
    if len(text) < 100 and kind in ("cv", "linkedin"):
        flash(request, "Aus der Datei liess sich kaum Text lesen (eingescannt?). Bitte den Text unten manuell prüfen.", "error")
    kind = kind if kind in DOC_KINDS else "cv"
    udir = config.UPLOAD_DIR / str(user.id)
    udir.mkdir(parents=True, exist_ok=True)
    path = udir / f"{uuid.uuid4().hex}{Path(fname).suffix.lower()}"
    path.write_bytes(data)
    if kind == "cv":  # new CV becomes the active one
        for d in db.scalars(select(Document).where(Document.user_id == user.id, Document.kind == "cv")).all():
            d.is_active = False
    db.add(Document(user_id=user.id, kind=kind, label=label.strip() or fname, filename=fname,
                    path=str(path), text=text, is_active=True))
    db.commit()
    TASKS.start(user.id, "rescore")
    if kind in ("cv", "linkedin"):
        flash(request, "Hochgeladen. Bestehende Stellen werden im Hintergrund neu bewertet.")
    elif len(text) < 100:
        flash(request, "Gespeichert. Die Datei enthält kaum lesbaren Text (eingescannt?), die KI kann sie deshalb nicht auswerten. "
                       "Du kannst den Inhalt unter „Text“ selbst eintragen.")
    else:
        flash(request, "Gespeichert. Die KI berücksichtigt das Dokument bei Bewertungen und bei der Einordnung deines Profils.")
    return RedirectResponse("/profile", status_code=303)


def _own_doc(db, user, doc_id) -> Document:
    d = db.get(Document, doc_id)
    if not d or d.user_id != user.id:
        raise HTTPException(404)
    return d


@app.post("/profile/doc/{doc_id}/activate")
def doc_activate(request: Request, doc_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    d = _own_doc(db, user, doc_id)
    if d.kind == "cv":
        for o in db.scalars(select(Document).where(Document.user_id == user.id, Document.kind == "cv")).all():
            o.is_active = False
        d.is_active = True
    else:
        d.is_active = not d.is_active
    db.commit()
    TASKS.start(user.id, "rescore")
    return RedirectResponse("/profile", status_code=303)


@app.post("/profile/doc/{doc_id}/delete")
def doc_delete(request: Request, doc_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    d = _own_doc(db, user, doc_id)
    try:
        Path(d.path).unlink(missing_ok=True)
    except OSError:
        pass
    db.delete(d)
    db.commit()
    flash(request, "Dokument gelöscht.")
    return RedirectResponse("/profile", status_code=303)


@app.post("/profile/doc/{doc_id}/text")
def doc_text(request: Request, doc_id: int, text: str = Form(""), user: User = Depends(current_user), db=Depends(get_db)):
    d = _own_doc(db, user, doc_id)
    d.text = text[:100000]
    db.commit()
    TASKS.start(user.id, "rescore")
    flash(request, "Text gespeichert.")
    return RedirectResponse("/profile", status_code=303)


@app.get("/profile/doc/{doc_id}/download")
def doc_download(doc_id: int, user: User = Depends(current_user), db=Depends(get_db)):
    d = _own_doc(db, user, doc_id)
    if not d.path or not Path(d.path).exists():
        raise HTTPException(404)
    return FileResponse(d.path, filename=d.filename)


@app.post("/profile/personal")
def profile_personal(request: Request, full_name: str = Form(""), address: str = Form(""), phone: str = Form(""),
                     email: str = Form(""), linkedin_url: str = Form(""), profile_notes: str = Form(""),
                     letter_color: str = Form("#1F5C99"),
                     letter_style: str = Form(""), user: User = Depends(current_user), db=Depends(get_db)):
    s = dict(user.settings or {})
    li = linkedin_url.strip()
    if li and not re.match(r"https?://([a-z]{2,3}\.)?linkedin\.com/", li):
        flash(request, "Der LinkedIn-Link sollte mit https://www.linkedin.com/in/… beginnen.", "error")
        li = s.get("linkedin_url", "")
    s.update(full_name=full_name.strip(), address=address.strip(), phone=phone.strip(), email=email.strip(),
             linkedin_url=li, profile_notes=profile_notes.strip()[:5000], letter_style=letter_style.strip()[:2000],
             letter_color=letter_color if re.fullmatch(r"#[0-9a-fA-F]{6}", letter_color or "") else "#1F5C99")
    user.settings = s
    db.commit()
    flash(request, "Profil gespeichert.")
    return RedirectResponse("/profile", status_code=303)


# ------------------------------------------------------------- settings ---

@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, user: User = Depends(current_user)):
    cfg = user.cfg()
    return render(request, "settings.html", user, cfg=cfg, key_mask=security.mask_key(security.decrypt(user.ai_key_enc)),
                  adzuna=AdzunaSource.available(), providers=ai.PROVIDERS, models=ai.MODELS)


@app.post("/settings")
async def settings_save(request: Request, user: User = Depends(current_user), db=Depends(get_db)):
    form = await request.form()
    s = dict(user.settings or {})
    old_home = s.get("home_location")
    s["home_location"] = str(form.get("home_location", "")).strip()
    s["search_locations"] = _lines(str(form.get("search_locations", ""))) or [s["home_location"]]
    for k in ("ideal_radius_km", "max_radius_km", "years_experience", "max_age_days", "crawl_interval_hours"):
        try:
            s[k] = max(0, int(float(str(form.get(k, DEFAULT_SETTINGS[k])))))
        except ValueError:
            s[k] = DEFAULT_SETTINGS[k]
    s["crawl_interval_hours"] = max(3, s["crawl_interval_hours"])
    s["languages"] = [l for l in ("de", "en", "fr", "it") if form.get(f"lang_{l}")] or ["de", "en"]
    for k in ("search_terms", "target_roles", "extra_skills", "domains", "exclude_keywords", "workday_urls"):
        s[k] = _lines(str(form.get(k, "")))
    bad = [u for u in s["workday_urls"] if not parse_workday_url(u)]
    if bad:
        flash(request, "Diese Workday-Links wurden nicht erkannt und ignoriert: " + ", ".join(bad), "error")
        s["workday_urls"] = [u for u in s["workday_urls"] if parse_workday_url(u)]
    s["seniority"] = str(form.get("seniority", "senior"))
    s["salary_age"] = str(form.get("salary_age", "-1")) if str(form.get("salary_age", "-1")) in ("-1", "1", "2", "3") else "-1"
    s["sources"] = {k: bool(form.get(f"src_{k}")) for k in SOURCES}
    s["auto_crawl"] = bool(form.get("auto_crawl"))
    s["only_switzerland"] = bool(form.get("only_switzerland"))
    if s["home_location"] != old_home or s.get("home_lat") is None:
        from .geo import HOME_COUNTRIES
        c = geocode(s["home_location"], countries=HOME_COUNTRIES)
        s["home_lat"], s["home_lon"] = (c if c else (None, None))
        if not c:
            flash(request, f"Wohnort „{s['home_location']}“ wurde nicht gefunden – bitte genauer angeben (z. B. „79415 Bad Bellingen“).", "error")
    user.settings = s
    db.commit()
    TASKS.start(user.id, "rescore")
    flash(request, "Einstellungen gespeichert. Stellen werden neu bewertet.")
    return remember_home(RedirectResponse("/settings", status_code=303), user)


@app.post("/settings/ai")
def settings_ai(request: Request, ai_provider: str = Form("anthropic"), ai_model: str = Form(""),
                ai_model_custom: str = Form(""), letter_model_custom: str = Form(""),
                ai_effort: str = Form(""), letter_model: str = Form(""), letter_effort: str = Form(""),
                api_key: str = Form(""), base_url: str = Form(""), auto_ai_top_n: int = Form(0),
                remove_key: str = Form(""), user: User = Depends(current_user), db=Depends(get_db)):
    s = dict(user.settings or {})
    if ai_provider not in ai.PROVIDERS:
        ai_provider = "anthropic"
    if ai_model == "__other":
        ai_model = ai_model_custom
    if letter_model == "__other":
        letter_model = letter_model_custom
    if ai_provider != s.get("ai_provider", "anthropic") and not api_key.strip():
        flash(request, "Anbieter gewechselt – bitte den passenden API-Key eintragen.", "error")
    base_url = base_url.strip()
    if base_url and not base_url.startswith("https://"):
        flash(request, "Die Basis-URL muss mit https:// beginnen.", "error")
        base_url = ""
    if ai_provider == "other" and not base_url:
        flash(request, "Für „Andere“ brauchst du die Basis-URL des Anbieters (OpenAI-kompatibel, z. B. …/v1).", "error")
    s.update(ai_effort=ai_effort if ai_effort in ai.EFFORTS else "",
             letter_model=letter_model.strip(),
             letter_effort=letter_effort if letter_effort in ai.EFFORTS else "")
    s.update(ai_provider=ai_provider, ai_model=ai_model.strip(), base_url=base_url, openai_base_url="",
             auto_ai_top_n=max(0, min(30, auto_ai_top_n)))
    user.settings = s
    if remove_key:
        user.ai_key_enc = None
    elif api_key.strip():
        user.ai_key_enc = security.encrypt(api_key.strip())
    db.commit()
    flash(request, "KI-Einstellungen gespeichert.")
    return RedirectResponse("/settings#ki", status_code=303)


@app.post("/settings/ai/models")
def settings_ai_models(ai_provider: str = Form(""), base_url: str = Form(""), api_key: str = Form(""),
                       user: User = Depends(current_user)):
    """Models of the provider currently chosen in the form (even before saving)."""
    cfg = user.cfg()
    if ai_provider in ai.PROVIDERS:
        cfg = {**cfg, "ai_provider": ai_provider, "base_url": base_url.strip() if base_url.strip().startswith("https://") else ""}
    try:
        return {"models": ai.list_models(cfg, api_key.strip() or security.decrypt(user.ai_key_enc))}
    except ai.AIError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.post("/settings/ai/test")
def settings_ai_test(user: User = Depends(current_user)):
    try:
        cfg = user.cfg()
        answers = []
        for task, label in (("eval", "Bewertung"), ("letter", "Anschreiben")):
            model, effort = ai.task_model(cfg, task)
            out = ai.complete(cfg, security.decrypt(user.ai_key_enc), "Antworte sehr knapp.",
                              "Antworte nur mit: Verbindung ok", max_tokens=6000, model=model, effort=effort)
            answers.append(f"{label} ({model}): {out.strip()}")
        return {"ok": True, "answer": " · ".join(answers)}
    except ai.AIError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.post("/settings/password")
def settings_password(request: Request, old: str = Form(...), new: str = Form(...), new2: str = Form(...),
                      user: User = Depends(current_user), db=Depends(get_db)):
    if not security.verify_password(old, user.password_hash):
        flash(request, "Altes Passwort ist falsch.", "error")
    elif len(new) < 10 or new != new2:
        flash(request, "Neues Passwort: mind. 10 Zeichen, beide Eingaben gleich.", "error")
    else:
        user.password_hash = security.hash_password(new)
        db.commit()
        flash(request, "Passwort geändert.")
    return RedirectResponse("/settings#konto", status_code=303)


@app.post("/settings/delete-account")
def delete_account(request: Request, confirm: str = Form(""), user: User = Depends(current_user), db=Depends(get_db)):
    if confirm.strip().lower() != user.email:
        flash(request, "Zum Löschen bitte die eigene E-Mail-Adresse eintippen.", "error")
        return RedirectResponse("/settings#konto", status_code=303)
    _delete_user(db, user)
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


def _delete_user(db, user: User) -> None:
    import shutil
    shutil.rmtree(config.UPLOAD_DIR / str(user.id), ignore_errors=True)
    for m in (UserJob, Document, TaskRun):
        for row in db.scalars(select(m).where(m.user_id == user.id)).all():
            db.delete(row)
    db.delete(user)
    db.commit()


# -------------------------------------------------------------- sources ---

@app.get("/sources", response_class=HTMLResponse)
def sources_page(request: Request, user: User = Depends(admin_user), db=Depends(get_db)):
    counts = dict(db.execute(select(Job.source, func.count(Job.id)).group_by(Job.source)).all())
    return render(request, "sources.html", user, counts=counts, cfg=user.cfg(), adzuna=AdzunaSource.available())


@app.post("/sources/test/{key}")
def source_test(key: str, user: User = Depends(admin_user)):
    if key not in SOURCES:
        raise HTTPException(404)
    cfg = user.cfg()
    if key == "adzuna" and not AdzunaSource.available():
        return {"ok": False, "msg": "Nicht konfiguriert (ADZUNA_APP_ID/ADZUNA_APP_KEY fehlen)."}
    if key == "workday" and not cfg.get("workday_urls"):
        return {"ok": False, "msg": "Keine Workday-Links in den Einstellungen."}
    src = SOURCES[key](cfg)
    term = (cfg.get("search_terms") or ["PMO"])[0]
    loc = (cfg.get("search_locations") or [cfg.get("home_location", "Basel")])[0]
    try:
        found = src.search(term, loc, pages=1)
        sample = None
        if found:
            s = found[0]
            if not s.detail_loaded:
                src.load_detail(s)
            sample = {"title": s.title, "company": s.company, "location": s.location_text,
                      "description_chars": len(s.description or ""), "apply_url": s.apply_url, "url": s.url}
        return {"ok": bool(found), "msg": f"{len(found)} Treffer für „{term}“", "sample": sample}
    except SourceBlocked as e:
        return {"ok": False, "msg": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "msg": f"{type(e).__name__}: {e}"}
    finally:
        src.close()


# ---------------------------------------------------------------- admin ---

@app.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request, user: User = Depends(admin_user), db=Depends(get_db)):
    users = db.scalars(select(User).order_by(User.id)).all()
    counts = dict(db.execute(select(UserJob.user_id, func.count(UserJob.id)).group_by(UserJob.user_id)).all())
    ov = config.overrides()
    settings_rows = []
    for k, (typ, label, help_, restart, secret) in config.EDITABLE.items():
        val = getattr(config, k)
        settings_rows.append({"key": k, "type": typ.__name__, "label": label, "help": help_, "restart": restart,
                              "secret": secret, "value": ("" if secret else val), "set": bool(val) if secret else None,
                              "overridden": k in ov})
    new_pw = request.session.pop("new_user_pw", None)
    return render(request, "admin.html", user, users=users, counts=counts, settings_rows=settings_rows, new_pw=new_pw,
                  oidc_on=oidc.enabled(), oidc_only=config.OIDC_ONLY, oidc_redirect=oidc.redirect_uri(request))


@app.post("/admin/settings")
async def admin_settings(request: Request, user: User = Depends(admin_user)):
    form = await request.form()
    changes, reset = {}, []
    for k, (typ, _l, _h, _r, secret) in config.EDITABLE.items():
        if form.get(f"reset_{k}"):
            reset.append(k)
            continue
        raw = form.get(k)
        if typ is bool:
            new = bool(raw)
        elif raw is None:
            continue
        else:
            raw = str(raw).strip()
            if secret and not raw:
                continue            # empty = keep the stored secret
            if typ is int:
                try:
                    new = max(1, int(raw))
                except ValueError:
                    flash(request, f"{config.EDITABLE[k][1]}: bitte eine Zahl eingeben.", "error")
                    continue
            else:
                new = raw
        if new != getattr(config, k) or secret:
            changes[k] = new
    config.save_overrides(changes, reset)
    flash(request, "Einstellungen gespeichert." + (" Manche wirken erst nach einem Neustart des Containers."
                                                  if any(config.EDITABLE[k][3] for k in changes) else ""))
    return RedirectResponse("/admin#system", status_code=303)


@app.post("/admin/user/new")
def admin_new_user(request: Request, email: str = Form(...), password: str = Form(""), is_admin: str = Form(""),
                   user: User = Depends(admin_user), db=Depends(get_db)):
    import secrets as _secrets
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        flash(request, "Bitte eine gültige E-Mail-Adresse angeben.", "error")
        return RedirectResponse("/admin", status_code=303)
    if db.scalar(select(User).where(User.email == email)):
        flash(request, "Diese E-Mail hat bereits ein Konto.", "error")
        return RedirectResponse("/admin", status_code=303)
    generated = not password
    if generated:
        password = _secrets.token_urlsafe(9)
    elif len(password) < 10:
        flash(request, "Das Passwort braucht mindestens 10 Zeichen.", "error")
        return RedirectResponse("/admin", status_code=303)
    s = dict(DEFAULT_SETTINGS)
    s["email"] = email
    db.add(User(email=email, password_hash=security.hash_password(password), is_admin=bool(is_admin), settings=s))
    db.commit()
    if generated:
        request.session["new_user_pw"] = {"email": email, "password": password}
    flash(request, f"Konto für {email} angelegt.")
    return RedirectResponse("/admin", status_code=303)


@app.post("/admin/user/{uid}/toggle-admin")
def admin_toggle(request: Request, uid: int, user: User = Depends(admin_user), db=Depends(get_db)):
    u = db.get(User, uid)
    if u and u.id != user.id:
        u.is_admin = not u.is_admin
        db.commit()
    return RedirectResponse("/admin", status_code=303)


@app.post("/admin/user/{uid}/delete")
def admin_delete(request: Request, uid: int, user: User = Depends(admin_user), db=Depends(get_db)):
    u = db.get(User, uid)
    if u and u.id != user.id:
        _delete_user(db, u)
        flash(request, f"Konto {u.email} gelöscht.")
    return RedirectResponse("/admin", status_code=303)


@app.post("/admin/user/{uid}/reset-password")
def admin_reset(request: Request, uid: int, password: str = Form(...), user: User = Depends(admin_user), db=Depends(get_db)):
    u = db.get(User, uid)
    if u and len(password) >= 10:
        u.password_hash = security.hash_password(password)
        db.commit()
        flash(request, f"Passwort für {u.email} gesetzt.")
    else:
        flash(request, "Passwort braucht mindestens 10 Zeichen.", "error")
    return RedirectResponse("/admin", status_code=303)
