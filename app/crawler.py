"""Crawl orchestration, scoring and background tasks."""
import logging
import re
import threading
import traceback
from datetime import datetime, timedelta

from sqlalchemy import select

from . import ai, config, security
from .db import Document, Job, SessionLocal, TaskRun, User, UserJob, utcnow
from .geo import geocode, nearest_distance
from .scoring import compute_fit, priority, profile_skills, title_relevant
from .sources import SOURCE_LABELS, SOURCES
from .sources.adzuna import AdzunaSource
from .sources.base import JobStub, SourceBlocked
from .textutil import detect_language, norm, required_languages

_ABROAD = re.compile(r"\b(germany|deutschland|france|frankreich|austria|osterreich|italy|italien|"
                     r"liechtenstein|baden-wurttemberg|bayern|alsace|elsass|grand est)\b")


def outside_switzerland(job) -> bool:
    if job.source == "arbeitsagentur":
        return True
    return bool(_ABROAD.search(norm(job.location_text or "")))

log = logging.getLogger("jobradar")


# ---------------------------------------------------------------- profile ---

def user_profile(db, user: User) -> tuple[str, str]:
    docs = db.scalars(select(Document).where(Document.user_id == user.id, Document.is_active.is_(True))).all()
    cv = "\n\n".join(d.text for d in docs if d.kind == "cv")
    li = "\n\n".join(d.text for d in docs if d.kind == "linkedin")
    return cv, li


def supporting_docs(db, user: User, limit: int = 12000) -> str:
    """Active references, certificates and diplomas as one text block for the AI."""
    names = {"zeugnis": "Arbeitszeugnis", "zertifikat": "Zertifikat", "diplom": "Diplom"}
    docs = db.scalars(select(Document).where(Document.user_id == user.id, Document.is_active.is_(True),
                                             Document.kind.in_(list(names)))).all()
    parts, used = [], 0
    for d in docs:
        t = (d.text or "").strip()
        if len(t) < 40:
            continue
        chunk = f"[{names[d.kind]}: {d.label}]\n{t[:4000]}"
        if used + len(chunk) > limit:
            break
        parts.append(chunk)
        used += len(chunk)
    return "\n\n".join(parts)


def home_coords(user: User) -> tuple[float, float] | None:
    cfg = user.cfg()
    if cfg.get("home_lat") is not None and cfg.get("home_lon") is not None:
        return float(cfg["home_lat"]), float(cfg["home_lon"])
    from .geo import HOME_COUNTRIES
    return geocode(cfg.get("home_location", ""), countries=HOME_COUNTRIES)


# ---------------------------------------------------------------- scoring ---

def score_user_job(uj: UserJob, job: Job, cfg: dict, profile: str, pskills: set, home,
                   sim: float | None = None, calib: list[float] | None = None) -> None:
    fit, details = compute_fit(job.title, job.description or "", profile, cfg, pskills, sim=sim, calib=calib)
    coords = (job.lat, job.lon) if job.lat is not None and job.lon is not None else None
    dist, near = nearest_distance(job.location_text, home, coords)
    if coords is None and near:          # remember the place, e.g. for the map
        job.lat, job.lon = near
    langs = set(cfg.get("languages", ["de", "en"]))
    lang = job.language or ""
    extra = required_languages(f"{job.title}\n{job.description}") - langs
    uj.language_ok = (not lang or lang in langs) and not extra
    uj.fit = fit
    uj.fit_details = details
    uj.distance_km = round(dist, 1) if dist is not None else None
    uj.priority = priority(fit, uj.ai_fit, uj.distance_km, cfg)
    if not uj.language_ok:
        uj.priority = round(uj.priority * 0.3, 1)


SCORING_VERSION = 2


def rescore_outdated_users() -> None:
    """After an update of the scoring: recompute everyone's matches once, in the background."""
    import threading

    def run():
        with SessionLocal() as db:
            ids = [u.id for u in db.scalars(select(User)).all()
                   if (u.settings or {}).get("scoring_version") != SCORING_VERSION]
        for uid in ids:
            try:
                rescore_user(uid)
                with SessionLocal() as db:
                    u = db.get(User, uid)
                    s = dict(u.settings or {})
                    s["scoring_version"] = SCORING_VERSION
                    u.settings = s
                    db.commit()
            except Exception:  # noqa: BLE001
                log.warning("rescore after update failed for user %s: %s", uid, traceback.format_exc())
    threading.Thread(target=run, daemon=True).start()


def rescore_user(user_id: int, log_fn=None) -> int:
    """Recompute the profile match for all of a user's jobs and recalibrate it against the AI ratings."""
    from . import calibrate
    with SessionLocal() as db:
        user = db.get(User, user_id)
        cfg = user.cfg()
        cv, li = user_profile(db, user)
        profile = "\n".join([cv, li, cfg.get("profile_notes", ""), " ".join(cfg.get("extra_skills", []))])
        pskills = profile_skills(profile, cfg)
        home = home_coords(user)
        rows = db.scalars(select(UserJob).where(UserJob.user_id == user_id)).all()

        # 1) text similarity profile ↔ posting, normalised so the best-matching tenth of the jobs ≈ 1
        texts = {uj.id: f"{uj.job.title}\n{uj.job.title}\n{uj.job.description or ''}" for uj in rows
                 if len(uj.job.description or "") > 200}
        sims: dict[int, float] = {}
        if texts and profile.strip():
            tf = calibrate.TfIdf(list(texts.values()) + [profile])
            pv = tf.vec(profile)
            sims = {i: calibrate.cosine(pv, tf.vec(t)) for i, t in texts.items()}
        top = calibrate.percentile(list(sims.values()), 0.9) or 1.0
        simn = {i: min(1.0, v / top) for i, v in sims.items()}

        # 2) default formula for everyone
        for i, uj in enumerate(rows):
            score_user_job(uj, uj.job, cfg, profile, pskills, home, sim=simn.get(uj.id))
            if i % 100 == 99:
                db.commit()
                if log_fn:
                    log_fn(f"{i + 1}/{len(rows)} Stellen neu bewertet")

        # 3) learn from the AI ratings, use the result only if it predicts the AI better
        samples = [(uj.fit_details["features"], uj.fit, uj.ai_fit) for uj in rows
                   if uj.ai_fit is not None and uj.id in simn and (uj.fit_details or {}).get("features")]
        cal = calibrate.fit_calibration(samples)
        log.info("fit calibration user %s: %s", user_id, {k: v for k, v in (cal or {"n": len(samples)}).items() if k != "w"})
        if cal and cal.get("active"):
            for uj in rows:
                if uj.id in simn:
                    score_user_job(uj, uj.job, cfg, profile, pskills, home, sim=simn[uj.id], calib=cal["w"])
            if log_fn:
                log_fn(f"Profilabgleich an {cal['n']} KI-Bewertungen kalibriert: Ø Abweichung "
                       f"{cal['mae_default']:.0f} → {cal['mae_cal']:.0f} Punkte.")
        s = dict(user.settings or {})
        s["fit_calibration"] = ({**cal, "at": utcnow().isoformat(timespec="seconds")} if cal
                                else {"active": False, "n": len(samples)})
        user.settings = s
        db.commit()
        return len(rows)


# ------------------------------------------------------------------ crawl ---

def _upsert_job(db, s: JobStub) -> Job:
    job = db.scalar(select(Job).where(Job.source == s.source, Job.external_id == s.external_id))
    if not job:
        job = Job(source=s.source, external_id=s.external_id)
        db.add(job)
    job.url = s.url or job.url
    job.apply_url = s.apply_url or job.apply_url or ""
    job.title = (s.title or job.title or "")[:500]
    job.company = (s.company or job.company or "")[:300]
    job.location_text = (s.location_text or job.location_text or "")[:500]
    if s.lat is not None and s.lon is not None:
        job.lat, job.lon = float(s.lat), float(s.lon)
    if s.description:
        job.description = s.description
        job.language = detect_language(s.description)
    job.posted_at = s.posted_at or job.posted_at
    job.detail_loaded = job.detail_loaded or s.detail_loaded
    job.meta = {**(job.meta or {}), **(s.meta or {})}
    job.fetched_at = utcnow()
    return job


def crawl_user(user_id: int, logf) -> dict:
    stats = {"found": 0, "relevant": 0, "details": 0, "new": 0, "blocked": []}
    with SessionLocal() as db:
        user = db.get(User, user_id)
        cfg = user.cfg()
        home = home_coords(user)
        if home is None:
            logf("⚠ Wohnort konnte nicht gefunden werden – Entfernungen fehlen. Bitte in den Einstellungen prüfen.")
        else:
            cfg["home_lat"], cfg["home_lon"] = home
        terms = [t for t in cfg.get("search_terms", []) if t.strip()]
        locations = [l for l in cfg.get("search_locations", []) if l.strip()] or [cfg.get("home_location", "Basel")]
        if not terms:
            logf("Keine Suchbegriffe hinterlegt.")
            return stats

        enabled = [k for k, on in cfg.get("sources", {}).items() if on and k in SOURCES]
        enabled.sort(key=lambda k: k == "linkedin")
        if "adzuna" in enabled and not AdzunaSource.available():
            enabled.remove("adzuna")
        if cfg.get("only_switzerland", True) and "arbeitsagentur" in enabled:
            enabled.remove("arbeitsagentur")
        if "workday" in enabled and not cfg.get("workday_urls"):
            enabled.remove("workday")

        stubs: dict[tuple[str, str], JobStub] = {}
        sources = {}
        for key in enabled:
            src = SOURCES[key](cfg)
            sources[key] = src
            label = SOURCE_LABELS[key]
            try:
                for term in terms:
                    locs = locations if key in ("jobsch", "linkedin") else locations[:1]
                    for loc in locs:
                        found = src.search(term, loc)
                        for s in found:
                            stubs.setdefault((s.source, s.external_id), s)
                        logf(f"{label}: „{term}“{' in ' + loc if key in ('jobsch', 'linkedin') else ''} → {len(found)} Treffer")
            except SourceBlocked as e:
                stats["blocked"].append(key)
                logf(f"⚠ {label}: {e}. Quelle für diesen Lauf gestoppt.")
            except Exception as e:  # noqa: BLE001 – one broken source must not stop the run
                logf(f"⚠ {label}: Fehler bei der Suche ({type(e).__name__}: {e})")
                log.warning("search failed: %s", traceback.format_exc())

        stats["found"] = len(stubs)
        max_age = int(cfg.get("max_age_days", 30) or 30)
        cutoff = datetime.now() - timedelta(days=max_age + 1)

        cv, li = user_profile(db, user)
        profile = "\n".join([cv, li, cfg.get("profile_notes", "")])
        pskills = profile_skills(profile, cfg)
        detail_budget = config.MAX_DETAILS_PER_RUN
        blocked_detail: set[str] = set()
        new_count = 0

        for (skey, _), s in stubs.items():
            try:
                if s.title and not title_relevant(s.title, cfg):
                    continue
                if s.posted_at and s.posted_at < cutoff:
                    continue
                existing = db.scalar(select(Job).where(Job.source == s.source, Job.external_id == s.external_id))
                if not (existing and existing.detail_loaded) and not s.detail_loaded \
                        and skey not in blocked_detail and detail_budget > 0:
                    try:
                        sources[skey].load_detail(s)
                        stats["details"] += 1
                        detail_budget -= 1
                    except SourceBlocked as e:
                        blocked_detail.add(skey)
                        logf(f"⚠ {SOURCE_LABELS[skey]}: {e}. Details für diesen Lauf gestoppt.")
                    except Exception as e:  # noqa: BLE001
                        logf(f"⚠ {SOURCE_LABELS[skey]}: Detailseite nicht lesbar ({type(e).__name__})")
                job = _upsert_job(db, s)
                db.commit()                      # release the write lock before geocoding
                if not title_relevant(job.title, cfg):
                    continue
                if cfg.get("only_switzerland", True) and outside_switzerland(job):
                    continue
                uj = db.scalar(select(UserJob).where(UserJob.user_id == user_id, UserJob.job_id == job.id))
                is_new = uj is None
                if is_new:
                    uj = UserJob(user_id=user_id, job_id=job.id)
                uj.job = job
                score_user_job(uj, job, cfg, profile, pskills, home)
                # employer career sites list jobs worldwide – keep only what is within reach
                if job.source == "workday" and (uj.distance_km is None
                                                or uj.distance_km > float(cfg.get("max_radius_km", 120)) * 1.2):
                    if not is_new:
                        db.delete(uj)
                        db.commit()
                    continue
                if is_new:
                    db.add(uj)
                    new_count += 1
                stats["relevant"] += 1
                db.commit()
            except Exception as e:  # noqa: BLE001 – one bad posting must not end the run
                db.rollback()
                logf(f"⚠ Stelle übersprungen ({type(e).__name__}: {str(e)[:120]})")
                log.warning("posting failed: %s", traceback.format_exc())

        for src in sources.values():
            try:
                src.close()
            except Exception:  # noqa: BLE001
                pass
        stats["new"] = new_count
        user = db.get(User, user_id)
        user.last_crawl_at = utcnow()
        db.commit()
        rescore_user(user_id)   # bring older postings up to the current scoring too
        logf(f"Fertig: {stats['found']} Treffer, {stats['relevant']} relevant, "
             f"{stats['details']} Details geladen, {new_count} neu.")

    top_n = int(cfg.get("auto_ai_top_n") or 0)
    if top_n > 0:
        ai_batch(user_id, top_n, logf, only_new=True)
    return stats


# --------------------------------------------------------------- AI batch ---

def dedupe_key(job: Job) -> str:
    t = norm(job.title)
    t = re.sub(r"\(.*?\)|\d+\s*-?\s*\d*\s*%|\b[mwfdx]\s*/\s*[mwfdx](\s*/\s*[mwfdx])?\b|\ball genders\b", " ", t)
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    c = re.sub(r"\b(ag|gmbh|sa|ltd|inc|group|holding|schweiz|switzerland|suisse)\b", " ", norm(job.company))
    c = re.sub(r"[^a-z0-9]+", " ", c).strip().split(" ")[0] if c.strip() else ""
    return f"{t}|{c}"



def ai_evaluate_one(db, user: User, uj: UserJob) -> dict:
    cfg = user.cfg()
    key = security.decrypt(user.ai_key_enc)
    cv, li = user_profile(db, user)
    if not cv.strip():
        raise ai.AIError("Bitte zuerst einen Lebenslauf hochladen.")
    res = ai.evaluate(cfg, key, uj.job, cv, li, docs=supporting_docs(db, user))
    uj.ai_result = res
    uj.ai_fit = res.get("fit")
    uj.priority = priority(uj.fit, uj.ai_fit, uj.distance_km, cfg)
    if not uj.language_ok:
        uj.priority = round(uj.priority * 0.3, 1)
    db.commit()
    return res


def share_ai(db, uj: UserJob) -> int:
    """Give the same AI result to the user's duplicates of this posting (other portals)."""
    key = dedupe_key(uj.job)
    cfg = db.get(User, uj.user_id).cfg()
    n = 0
    for o in db.scalars(select(UserJob).where(UserJob.user_id == uj.user_id, UserJob.id != uj.id,
                                              UserJob.ai_fit.is_(None))).all():
        if dedupe_key(o.job) == key:
            o.ai_result, o.ai_fit = uj.ai_result, uj.ai_fit
            o.priority = priority(o.fit, o.ai_fit, o.distance_km, cfg)
            if not o.language_ok:
                o.priority = round(o.priority * 0.3, 1)
            n += 1
    db.commit()
    return n


def ai_batch(user_id: int, n: int, logf, only_new: bool = False, ids: list[int] | None = None) -> dict:
    """Evaluate up to n jobs. With ids: exactly those (in that order, e.g. the user's filtered list)."""
    done = 0
    with SessionLocal() as db:
        user = db.get(User, user_id)
        if ids:
            got = {u.id: u for u in db.scalars(select(UserJob).where(UserJob.user_id == user_id,
                                                                      UserJob.id.in_(ids))).all()}
            rows = [got[i] for i in ids if i in got][:n]
        else:
            q = (select(UserJob).where(UserJob.user_id == user_id, UserJob.ai_fit.is_(None),
                                       UserJob.language_ok.is_(True),
                                       UserJob.status.notin_(["ausgeblendet", "abgesagt", "beworben", "interview", "angebot"]))
                 .order_by(UserJob.priority.desc()).limit(n * 3))
            rows = db.scalars(q).all()
        logf(f"KI-Bewertung für bis zu {min(n, len(rows))} Stellen …")
        for uj in rows:
            if done >= n:
                break
            db.refresh(uj)
            if uj.ai_fit is not None:   # already rated (directly or via a duplicate)
                continue
            try:
                res = ai_evaluate_one(db, user, uj)
                done += 1
                dup = share_ai(db, uj)
                logf(f"✓ {uj.job.title[:70]} – {uj.job.company}: {res.get('fit'):.0f} %"
                     + (f" (auch für {dup} Duplikat{'e' if dup > 1 else ''})" if dup else ""))
            except ai.AIError as e:
                logf(f"⚠ KI-Fehler: {e}")
                break
        logf(f"{done} Stellen mit KI bewertet.")
    if done:
        rescore_user(user_id, logf)        # learn from the new ratings
    return {"ai_done": done}


# ------------------------------------------------------------ task runner ---

class TaskManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._running: dict[int, int] = {}
        self._net = threading.Semaphore(1)  # one crawl at a time on the server

    def running_task(self, user_id: int) -> int | None:
        with self._lock:
            return self._running.get(user_id)

    def start(self, user_id: int, kind: str, *args) -> int | None:
        with self._lock:
            if user_id in self._running:
                return None
            with SessionLocal() as db:
                tr = TaskRun(user_id=user_id, kind=kind, status="running", log="")
                db.add(tr)
                db.commit()
                tid = tr.id
            self._running[user_id] = tid
        threading.Thread(target=self._run, args=(user_id, tid, kind, args), daemon=True).start()
        return tid

    def _run(self, user_id: int, tid: int, kind: str, args) -> None:
        lines: list[str] = []

        def logf(msg: str) -> None:
            lines.append(f"{datetime.now():%H:%M:%S} {msg}")
            with SessionLocal() as db:
                tr = db.get(TaskRun, tid)
                tr.log = "\n".join(lines[-400:])
                db.commit()

        status, stats = "done", {}
        try:
            if kind == "crawl":
                logf("Suche gestartet …")
                with self._net:
                    stats = crawl_user(user_id, logf)
            elif kind == "ai":
                stats = ai_batch(user_id, int(args[0]), logf, ids=args[1] if len(args) > 1 else None)
            elif kind == "rescore":
                n = rescore_user(user_id, logf)
                logf(f"{n} Stellen neu bewertet.")
        except Exception as e:  # noqa: BLE001
            status = "error"
            logf(f"Fehler: {type(e).__name__}: {e}")
            log.error(traceback.format_exc())
        finally:
            with SessionLocal() as db:
                tr = db.get(TaskRun, tid)
                tr.status = status
                tr.finished_at = utcnow()
                tr.stats = stats
                db.commit()
            with self._lock:
                self._running.pop(user_id, None)


TASKS = TaskManager()


def cleanup_stale_tasks() -> None:
    with SessionLocal() as db:
        for tr in db.scalars(select(TaskRun).where(TaskRun.status == "running")).all():
            tr.status = "error"
            tr.log = (tr.log or "") + "\nAbgebrochen (Neustart des Servers)."
            tr.finished_at = utcnow()
        db.commit()


def scheduled_check() -> None:
    """Start automatic searches that are due."""
    with SessionLocal() as db:
        users = db.scalars(select(User)).all()
        due = []
        for u in users:
            cfg = u.cfg()
            if not cfg.get("auto_crawl"):
                continue
            has_cv = db.scalar(select(Document.id).where(Document.user_id == u.id, Document.kind == "cv",
                                                         Document.is_active.is_(True)))
            if not has_cv:
                continue
            hours = float(cfg.get("crawl_interval_hours") or 12)
            if u.last_crawl_at is None or u.last_crawl_at < utcnow() - timedelta(hours=hours):
                due.append(u.id)
    for uid in due:
        TASKS.start(uid, "crawl")
