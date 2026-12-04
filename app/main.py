"""FastAPI web app — dashboard, settings, and scheduled scraper."""
import json
import os
import re
import threading
from urllib.parse import quote
from datetime import datetime, timezone
from fastapi import FastAPI, Request, Form, Depends, HTTPException, UploadFile, File
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from apscheduler.schedulers.background import BackgroundScheduler

from .database import init_db, get_conn, get_setting, set_setting
from .auth import (require_login, require_login_api, verify_password, make_token,
                   SESSION_COOKIE, hash_password)
from .api import router as api_router
from .export import router as export_router
from .scraper_runner import run_scrape
from .recommendations import RECOMMENDED
from .ai_analyzer import ai_configured
from . import funnel

import logging
log = logging.getLogger("app")

app = FastAPI(title="Azimuth")
templates = Jinja2Templates(directory="app/templates")
app.mount("/static", StaticFiles(directory="app/static"), name="static")
# The dashboard JSON and the page bundle compress to about a fifth of their
# size, which matters on a slow link.
app.add_middleware(GZipMiddleware, minimum_size=1000)

# Scrape lock so we never run two at once
_scrape_lock = threading.Lock()
_scrape_cancel = threading.Event()  # set when user clicks Stop
_last_run_status = {
    "status": "idle",       # idle | running | error
    "started_at": None,
    "result": None,
    "progress": 0,          # 0-100
    "current_company": "",
    "companies_done": 0,
    "companies_total": 0,
    "cancelled": False,
}

# Standalone AI re-scoring (triggered by a resume/profile change or "Re-score all")
_rescore_lock = threading.Lock()
_analysis_status = {
    "status": "idle",       # idle | running | done | error
    "done": 0,
    "total": 0,
    "label": "",
}


def _run_rescore_bg():
    """Background: re-score every active job against the current resume.

    run_ai_analysis caps each batch (AI_MAX_PER_RUN), so loop until nothing is
    left unscored. Updates _analysis_status so the settings page shows a live
    progress bar. The 'after >= before' guard prevents an infinite loop if a
    batch scores nothing (e.g. no API key, or ai_scope='new_only' leaving
    non-new jobs)."""
    if not _rescore_lock.acquire(blocking=False):
        return  # one already running
    from .scraper_runner import run_ai_analysis
    try:
        with get_conn() as c:
            total = c.execute(
                "SELECT COUNT(*) FROM jobs WHERE status='active' AND ai_score IS NULL"
            ).fetchone()[0]
        _analysis_status.update({"status": "running", "done": 0,
                                 "total": total, "label": "Starting…"})
        base = {"n": 0}

        def cb(done, batch_total, label):
            _analysis_status["done"] = base["n"] + done
            _analysis_status["label"] = label

        while True:
            with get_conn() as c:
                before = c.execute(
                    "SELECT COUNT(*) FROM jobs WHERE status='active' AND ai_score IS NULL"
                ).fetchone()[0]
            if before == 0:
                break
            run_ai_analysis(progress_callback=cb)
            with get_conn() as c:
                after = c.execute(
                    "SELECT COUNT(*) FROM jobs WHERE status='active' AND ai_score IS NULL"
                ).fetchone()[0]
            base["n"] += max(0, before - after)
            if after >= before:   # batch scored nothing — stop to avoid a loop
                break
        _analysis_status.update({"status": "done",
                                 "done": _analysis_status["total"], "label": ""})
    except Exception as exc:
        _analysis_status.update({"status": "error", "label": str(exc)[:100]})
    finally:
        _rescore_lock.release()


def scheduled_scrape():
    if not _scrape_lock.acquire(blocking=False):
        log.warning("Scheduled scrape skipped — already running")
        return
    try:
        _scrape_cancel.clear()
        _last_run_status.update({
            "status": "running",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "progress": 0,
            "current_company": "Loading…",
            "companies_done": 0,
            "companies_total": 0,
            "cancelled": False,
        })

        def on_progress(done, total, name):
            _last_run_status["companies_done"] = done
            _last_run_status["companies_total"] = total
            _last_run_status["current_company"] = name
            _last_run_status["progress"] = int(done / total * 100) if total else 0

        result = run_scrape(
            progress_callback=on_progress,
            cancel_check=_scrape_cancel.is_set,
        )
        _last_run_status.update({
            "status": "idle",
            "result": result,
            "progress": 100,
            "cancelled": _scrape_cancel.is_set(),
        })
    except Exception as exc:
        _last_run_status["status"] = "error"
        _last_run_status["result"] = str(exc)
        log.warning(f"Scrape error: {exc}")
    finally:
        _scrape_lock.release()


# ── Startup ────────────────────────────────────────────────────────────

_scheduler = None  # populated on startup; mutated when the user changes the schedule


@app.on_event("startup")
def startup():
    global _scheduler
    init_db()
    hour = int(get_setting("schedule_hour", "7"))
    minute = int(get_setting("schedule_minute", "0"))
    _scheduler = BackgroundScheduler(timezone="America/Los_Angeles")
    _scheduler.add_job(scheduled_scrape, "cron", hour=hour, minute=minute, id="daily_scrape")
    _scheduler.start()
    log.info(f"Scheduled daily scrape at {hour:02d}:{minute:02d} PT")


def _reschedule_daily(hour: int, minute: int) -> None:
    """Update the running daily_scrape job without restarting the app."""
    if _scheduler is None:
        return
    _scheduler.reschedule_job("daily_scrape", trigger="cron", hour=hour, minute=minute)
    log.info(f"Rescheduled daily scrape to {hour:02d}:{minute:02d} PT")


# ── Application tracking ───────────────────────────────────────────────

_APP_STATUSES = [
    ("",            "— Track —"),
    ("interested",  "Interested"),
    ("applied",     "Applied"),
    ("screening",   "Recruiter screen"),
    ("interviewing","Interviewing"),
    ("offer",       "Offer"),
    ("passed",      "Passed"),
    ("rejected",    "Rejected"),
]

_APP_STATUS_STYLE = {
    "":            "text-slate-400 bg-white border-slate-200",
    "interested":  "text-slate-600 bg-slate-50 border-slate-300",
    "applied":     "text-blue-700 bg-blue-50 border-blue-300",
    "screening":   "text-indigo-700 bg-indigo-50 border-indigo-300",
    "interviewing":"text-purple-700 bg-purple-50 border-purple-300",
    "offer":       "text-emerald-700 bg-emerald-50 border-emerald-300",
    "passed":      "text-slate-500 bg-slate-50 border-slate-300",
    "rejected":    "text-rose-700 bg-rose-50 border-rose-300",
}

_ARCHIVE_REASONS = [
    ("",              "— Why? —"),
    ("location",      "Bad location"),
    ("comp",          "Low comp"),
    ("seniority",     "Wrong seniority"),
    ("mission",       "Mission misfit"),
    ("no_clearance",  "No clearance pathway"),
    ("culture",       "Culture concerns"),
    ("no_response",   "No response / ghosted"),
    ("gut",           "Gut feeling"),
    ("other",         "Other"),
]


_CHANNEL_STATUSES = {"applied", "screening", "interviewing", "offer", "rejected"}


def _status_widget_html(jid: str, current: str, reason: str = "", channel: str = "") -> str:
    """Return the HTMX-enabled status dropdown HTML for a single job.
    When status == 'passed', also renders a reason selector; once applied,
    a channel selector (referral / cold / SkillBridge) for the funnel view.
    Also registered as a Jinja global so the dashboard renders the same HTML."""
    current, reason, channel = current or "", reason or "", channel or ""
    channel_select = ""
    if current in _CHANNEL_STATUSES:
        channel_options = "".join(
            f'<option value="{v}"{" selected" if v == channel else ""}>{label}</option>'
            for v, label in funnel.CHANNELS
        )
        tone = ("text-slate-500 bg-slate-50 border-slate-300" if channel
                else "text-amber-700 bg-amber-50 border-amber-300")
        channel_select = (
            f'<select name="channel" aria-label="How you applied"'
            f' hx-post="/jobs/{jid}/channel"'
            f' hx-target="#appstatus-{jid}"'
            f' hx-swap="outerHTML"'
            f' hx-trigger="change"'
            f' class="text-xs border rounded px-1.5 py-0.5 cursor-pointer mt-1 w-full {tone}">'
            f'{channel_options}'
            f'</select>'
        )
    style = _APP_STATUS_STYLE.get(current, _APP_STATUS_STYLE[""])
    options = "".join(
        f'<option value="{v}"{" selected" if v == current else ""}>{label}</option>'
        for v, label in _APP_STATUSES
    )
    reason_select = ""
    if current == "passed":
        reason_options = "".join(
            f'<option value="{v}"{" selected" if v == reason else ""}>{label}</option>'
            for v, label in _ARCHIVE_REASONS
        )
        reason_select = (
            f'<select name="reason"'
            f' hx-post="/jobs/{jid}/archive-reason"'
            f' hx-target="#appstatus-{jid}"'
            f' hx-swap="outerHTML"'
            f' hx-trigger="change"'
            f' class="text-xs border rounded px-1.5 py-0.5 cursor-pointer mt-1'
            f' text-slate-500 bg-slate-50 border-slate-300 w-full">'
            f'{reason_options}'
            f'</select>'
        )
    return (
        f'<div id="appstatus-{jid}" class="flex flex-col items-end">'
        f'<select name="status"'
        f' hx-post="/jobs/{jid}/status"'
        f' hx-target="#appstatus-{jid}"'
        f' hx-swap="outerHTML"'
        f' hx-trigger="change"'
        f' class="text-xs border rounded px-1.5 py-0.5 cursor-pointer {style}">'
        f'{options}'
        f'</select>'
        f'{reason_select}'
        f'{channel_select}'
        f'</div>'
    )


templates.env.globals["status_widget_html"] = _status_widget_html


# ── Auth routes ────────────────────────────────────────────────────────

@app.get("/login", response_class=HTMLResponse)
def login_get(request: Request):
    return templates.TemplateResponse(request, "login.html", {"error": None, "hide_nav": True})


@app.post("/login")
def login_post(request: Request, password: str = Form(...)):
    pw_hash = get_setting("admin_password_hash")
    if not pw_hash or not verify_password(password, pw_hash):
        return templates.TemplateResponse(request, "login.html",
                                          {"error": "Wrong password", "hide_nav": True})
    token = make_token()
    resp = RedirectResponse("/next", status_code=303)
    # 180 days: installed home-screen apps have their own cookie jar — a short
    # session would demand the password on every phone launch.
    resp.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", max_age=86400 * 180)
    return resp


@app.get("/logout")
def logout():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp


# ── Dashboard ──────────────────────────────────────────────────────────

SORT_OPTIONS = {
    # key: (active-view ORDER BY, removed-view ORDER BY, label)
    "newest":  ("j.first_seen DESC", "j.last_seen DESC",   "Newest"),
    "oldest":  ("j.first_seen ASC",  "j.last_seen ASC",    "Oldest"),
    "company": ("co.name ASC, j.first_seen DESC",
                "co.name ASC, j.last_seen DESC",           "Company"),
    "title":   ("j.title ASC",       "j.title ASC",        "Title"),
    "match":   ("j.ai_score IS NULL, j.ai_score DESC",
                "j.ai_score IS NULL, j.ai_score DESC",     "Best match"),
    "salary":  ("j.salary_max IS NULL, j.salary_max DESC",
                "j.salary_max IS NULL, j.salary_max DESC", "Highest salary"),
    "growth":  ("j.growth_score DESC, j.ai_score DESC",
                "j.growth_score DESC, j.ai_score DESC",    "Growth potential"),
}


@app.get("/", dependencies=[Depends(require_login)])
def home():
    """The redesigned dashboard is the landing page; the classic one lives on."""
    return RedirectResponse("/next", status_code=303)


@app.get("/classic", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def dashboard(request: Request, filters: str = "", company: str = "",
              view: str = "active", q: str = "", sort: str = "newest",
              loc: str = "", track: str = "", exclude: str = "",
              category: str = "defense-tech"):
    # Which company category this view shows. 'defense-tech' is the default
    # startup dashboard; 'prime' is the separate Primes tab.
    category = category if category in ("defense-tech", "prime") else "defense-tech"
    # Parse comma-separated filters — all active filters are ANDed together
    active_filters = sorted({f.strip() for f in filters.split(",") if f.strip()})
    active_set = set(active_filters)
    view = "removed" if view == "removed" else "active"   # whitelist
    status_filter = view
    q = q.strip()
    loc = loc.strip()
    valid_tracks = {v for v, _ in _APP_STATUSES}
    track = track.strip() if track.strip() in valid_tracks else ""
    # Companies to exclude from the list — names joined by "~" (safe vs commas
    # in company names). Order-preserving, de-duped.
    excluded_companies = []
    for x in exclude.split("~"):
        x = x.strip()
        if x and x not in excluded_companies:
            excluded_companies.append(x)
    # Companies to focus on — multi-select, same "~" encoding as exclude.
    # (OR within companies; ANDed with every other filter.)
    company_names = []
    for x in company.split("~"):
        x = x.strip()
        if x and x not in company_names:
            company_names.append(x)
    if sort not in SORT_OPTIONS:
        sort = "newest"
    order_active, order_removed, _ = SORT_OPTIONS[sort]
    order_by = order_removed if view == "removed" else order_active

    with get_conn() as c:
        # Stats — scoped to the current category (startup vs primes)
        stats = c.execute("""
            SELECT
              SUM(CASE WHEN j.status = 'active' THEN 1 ELSE 0 END) AS active,
              SUM(CASE WHEN j.status = 'removed' THEN 1 ELSE 0 END) AS removed
            FROM jobs j JOIN companies co ON co.id = j.company_id
            WHERE co.category = ?
        """, (category,)).fetchone()
        new_count = c.execute("""
            SELECT COUNT(*) AS n FROM jobs j JOIN companies co ON co.id = j.company_id
            WHERE j.status = 'active' AND j.is_new = 1 AND co.category = ?
        """, (category,)).fetchone()["n"]

        # Build query — every active filter adds an AND clause
        where = ["j.status = ?", "j.hidden = 0", "co.category = ?"]
        params = [status_filter, category]
        # "New" only makes sense for active jobs
        if view == "active" and "new" in active_set:
            where.append("j.is_new = 1")
        if "clearance" in active_set:
            where.append("j.is_cleared = 1")
        if "open_degree" in active_set:
            where.append("j.degree = 'non-engineering'")
        if "eng_degree" in active_set:
            where.append("j.degree = 'engineering'")
        if "starred" in active_set:
            where.append("j.starred = 1")
        if "growth" in active_set:
            where.append("j.growth_score >= 60")
        if "hide_series_a" in active_set:
            where.append("co.funding_stage NOT IN ('series-a', 'seed')")
        if "mature_only" in active_set:
            where.append("co.funding_stage IN ('public', 'series-c-plus', 'pe-backed', 'corporate-owned')")
        if "hide_pre_revenue" in active_set:
            # Hide companies whose revenue is known to be pre-revenue or < $5M.
            # Leaves unknown/unset revenue alone — only filters explicit risk signal.
            where.append("co.revenue_band NOT IN ('pre-revenue', 'under-5m')")

        if company_names:
            placeholders = ",".join("?" * len(company_names))
            where.append(f"co.name IN ({placeholders})")
            params.extend(company_names)

        if excluded_companies:
            placeholders = ",".join("?" * len(excluded_companies))
            where.append(f"co.name NOT IN ({placeholders})")
            params.extend(excluded_companies)

        if q:
            where.append("LOWER(j.title) LIKE ?")
            params.append(f"%{q.lower()}%")

        if loc:
            where.append("LOWER(j.location) LIKE ?")
            params.append(f"%{loc.lower()}%")

        if track:
            where.append("j.app_status = ?")
            params.append(track)

        where_sql = " AND ".join(where)
        jobs = c.execute(f"""
            SELECT j.*, co.name AS company_name, co.funding_stage AS funding_stage,
                   CAST(julianday('now') - julianday(j.first_seen) AS INTEGER) AS days_posted
            FROM jobs j
            JOIN companies co ON co.id = j.company_id
            WHERE {where_sql}
            ORDER BY {order_by}, co.name, j.title
        """, params).fetchall()

        # Company chips reflect the current view (and category)
        companies = c.execute(f"""
            SELECT co.name, COUNT(j.id) AS n
            FROM companies co
            LEFT JOIN jobs j ON j.company_id = co.id AND j.status = '{status_filter}'
            WHERE co.enabled = 1 AND co.category = ?
            GROUP BY co.id
            ORDER BY n DESC, co.name
        """, (category,)).fetchall()

        last_run = c.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()

        # Location options for the dashboard filter — the configured location
        # terms, same substrings the scraper itself matches against.
        location_options = [r["term"] for r in c.execute(
            "SELECT term FROM locations WHERE enabled = 1 ORDER BY term"
        ).fetchall()]

        presets = c.execute(
            "SELECT id, name, query_string FROM filter_presets ORDER BY name"
        ).fetchall()

        # Pipeline counts — active, non-hidden jobs with a tracking status set
        pipeline_counts = {
            r["app_status"]: r["n"]
            for r in c.execute("""
                SELECT app_status, COUNT(*) AS n FROM jobs
                WHERE status = 'active' AND hidden = 0 AND app_status != ''
                GROUP BY app_status
            """).fetchall()
        }

        # ── Daily Standup data ─────────────────────────────────────────
        # Applications in the last 7 days
        week_apps = c.execute("""
            SELECT COUNT(*) AS n FROM jobs
            WHERE applied_at IS NOT NULL
              AND applied_at >= date('now', '-7 days')
        """).fetchone()["n"] or 0
        # Stale follow-ups: applied >14d ago, still in 'applied' status
        stale_followups = [dict(r) for r in c.execute("""
            SELECT j.id, j.title, co.name AS company_name,
                   CAST(julianday('now') - julianday(j.applied_at) AS INTEGER) AS days_since
            FROM jobs j JOIN companies co ON co.id = j.company_id
            WHERE j.app_status = 'applied'
              AND j.applied_at IS NOT NULL
              AND j.applied_at <= date('now', '-14 days')
            ORDER BY j.applied_at ASC
            LIMIT 3
        """).fetchall()]
        # Top 3 high-score NEW jobs not yet acted on
        top_new_jobs = [dict(r) for r in c.execute("""
            SELECT j.id, j.title, j.ai_score, co.name AS company_name
            FROM jobs j JOIN companies co ON co.id = j.company_id
            WHERE j.status = 'active' AND j.hidden = 0 AND j.is_new = 1
              AND j.app_status = ''
              AND j.ai_score IS NOT NULL AND j.ai_score >= 75
            ORDER BY j.ai_score DESC
            LIMIT 3
        """).fetchall()]
        # Active interviews
        interviewing = [dict(r) for r in c.execute("""
            SELECT j.id, j.title, co.name AS company_name
            FROM jobs j JOIN companies co ON co.id = j.company_id
            WHERE j.app_status = 'interviewing'
            ORDER BY co.name
            LIMIT 5
        """).fetchall()]

    # EAS countdown + milestone messaging
    weekly_goal = int(get_setting("weekly_app_goal", "10") or 10)
    eas_setting = (get_setting("eas_date", "") or "").strip()
    eas_days = None
    eas_milestone = ""
    if eas_setting:
        try:
            eas_dt = datetime.strptime(eas_setting, "%Y-%m-%d").date()
            from datetime import date as _date
            eas_days = (eas_dt - _date.today()).days
            if eas_days < 0:
                eas_milestone = f"{-eas_days}d past EAS — recalibrate target"
            elif eas_days <= 30:
                eas_milestone = "Execution mode — close an offer or backup plan"
            elif eas_days <= 60:
                eas_milestone = "Lock in start date or backup plan"
            elif eas_days <= 90:
                eas_milestone = "Finalize references; confirm primary targets"
            elif eas_days <= 180:
                eas_milestone = "Should have 2–3 active processes"
            elif eas_days <= 365:
                eas_milestone = "Active applications now — build the funnel"
            else:
                eas_milestone = "Long horizon — focus on networking and exploration"
        except ValueError:
            pass

    return templates.TemplateResponse(request, "dashboard.html", {
        "active": stats["active"] or 0,
        "removed": stats["removed"] or 0,
        "new_count": new_count,
        "jobs": jobs,
        "companies": companies,
        "active_filters": active_filters,
        "active_company": company_names,
        "active_exclude": excluded_companies,
        "active_category": category,
        "view": view,
        "q": q,
        "sort": sort,
        "sort_options": [(k, v[2]) for k, v in SORT_OPTIONS.items()],
        "loc": loc,
        "location_options": location_options,
        "presets": presets,
        "last_run": last_run,
        "scrape_status": _last_run_status["status"],
        "ai_key_set": ai_configured(),
        "track": track,
        "pipeline_counts": pipeline_counts,
        "app_statuses": _APP_STATUSES[1:],  # skip blank option
        # Daily Standup
        "week_apps": week_apps,
        "weekly_goal": weekly_goal,
        "stale_followups": stale_followups,
        "top_new_jobs": top_new_jobs,
        "interviewing": interviewing,
        "eas_days": eas_days,
        "eas_milestone": eas_milestone,
    })


# ── Filter presets ─────────────────────────────────────────────────────

@app.post("/presets/save", dependencies=[Depends(require_login)])
def preset_save(name: str = Form(...), filters: str = Form(""),
                company: str = Form(""), view: str = Form("active"),
                q: str = Form(""), sort: str = Form("newest"),
                loc: str = Form(""), exclude: str = Form(""),
                category: str = Form("defense-tech")):
    """Save the current dashboard filter state as a named preset."""
    parts = []
    if category == "prime":
        parts.append("category=prime")
    if filters.strip():
        parts.append("filters=" + quote(filters.strip()))
    if company.strip():
        parts.append("company=" + quote(company.strip()))
    if view == "removed":
        parts.append("view=removed")
    if q.strip():
        parts.append("q=" + quote(q.strip()))
    if sort and sort != "newest":
        parts.append("sort=" + quote(sort))
    if loc.strip():
        parts.append("loc=" + quote(loc.strip()))
    if exclude.strip():
        parts.append("exclude=" + quote(exclude.strip()))
    qs = "&".join(parts)

    name = name.strip()[:60]
    if name:
        with get_conn() as c:
            c.execute(
                "INSERT INTO filter_presets (name, query_string) VALUES (?, ?)",
                (name, qs),
            )
    return RedirectResponse("/classic?" + qs if qs else "/classic", status_code=303)


@app.post("/presets/{pid}/delete", dependencies=[Depends(require_login)])
def preset_delete(pid: int, request: Request):
    with get_conn() as c:
        c.execute("DELETE FROM filter_presets WHERE id = ?", (pid,))
    return RedirectResponse(request.headers.get("referer") or "/classic", status_code=303)


# ── Scrape trigger ─────────────────────────────────────────────────────

def _progress_bar_html(pct: int, label: str, polling: bool, with_stop: bool = True) -> str:
    """Return the HTML fragment for the progress bar area."""
    poll_attrs = (
        ' hx-get="/scrape/progress-fragment"'
        ' hx-trigger="every 2s"'
        ' hx-swap="outerHTML"'
    ) if polling else ""
    stop_btn = ""
    if polling and with_stop:
        stop_btn = (
            '<button hx-post="/scrape/stop"'
            ' hx-target="#scrape-progress"'
            ' hx-swap="outerHTML"'
            ' class="px-2 py-0.5 text-xs bg-rose-500 text-white rounded hover:bg-rose-600">'
            'Stop</button>'
        )
    return (
        f'<div id="scrape-progress" class="flex items-center gap-2"{poll_attrs}>'
        f'<div class="w-40 h-2 bg-slate-200 rounded-full overflow-hidden">'
        f'<div class="h-2 bg-emerald-500 rounded-full transition-all duration-500" style="width:{pct}%"></div>'
        f'</div>'
        f'<span class="text-xs text-slate-500 whitespace-nowrap">{label}</span>'
        f'{stop_btn}'
        f'</div>'
    )


@app.post("/scrape", dependencies=[Depends(require_login)])
def trigger_scrape():
    if _scrape_lock.locked():
        return HTMLResponse(_progress_bar_html(
            _last_run_status["progress"],
            f"Running… {_last_run_status['companies_done']}/{_last_run_status['companies_total']}",
            polling=True,
        ))
    t = threading.Thread(target=scheduled_scrape, daemon=True)
    t.start()
    return HTMLResponse(_progress_bar_html(0, "Starting…", polling=True))


@app.post("/scrape/stop", dependencies=[Depends(require_login)])
def stop_scrape():
    if not _scrape_lock.locked():
        return HTMLResponse(
            '<span id="scrape-progress" class="text-sm text-slate-500">Not running</span>'
        )
    _scrape_cancel.set()
    # Keep polling so the user sees when it actually stops; hide the Stop button
    return HTMLResponse(_progress_bar_html(
        _last_run_status["progress"],
        "Stopping… (finishing current company)",
        polling=True,
        with_stop=False,
    ))


@app.get("/scrape/progress-fragment", dependencies=[Depends(require_login)])
def scrape_progress_fragment():
    s = _last_run_status
    if s["status"] == "running":
        pct = s["progress"]
        done = s["companies_done"]
        total = s["companies_total"]
        name = s["current_company"] or "Starting…"
        cancelling = _scrape_cancel.is_set()
        if cancelling:
            label = f"Stopping… (finishing {name})"
        else:
            label = f"Scraping {name}… ({done}/{total})" if total else name
        return HTMLResponse(_progress_bar_html(pct, label, polling=True, with_stop=not cancelling))
    elif s["status"] == "error":
        return HTMLResponse(
            f'<span id="scrape-progress" class="text-sm text-rose-500">Error — check logs</span>'
        )
    else:
        result = s.get("result")
        if result and isinstance(result, tuple):
            active, new, removed = result
            parts = [f"{new} new" if new else "0 new", f"{active} active"]
            if removed:
                parts.append(f"{removed} removed")
            msg = " · ".join(parts)
        else:
            msg = "Done"
        if s.get("cancelled"):
            return HTMLResponse(
                f'<span id="scrape-progress" class="text-sm text-amber-600">Stopped · {msg}</span>'
            )
        return HTMLResponse(
            f'<span id="scrape-progress" class="text-sm text-emerald-600">{msg}</span>'
        )


@app.get("/scrape/status", dependencies=[Depends(require_login)])
def scrape_status():
    return _last_run_status


# ── Redesigned dashboard (/next) ───────────────────────────────────────
# A prebuilt React page in app/static/next that reads and writes through
# the JSON API in api.py. The classic dashboard at / is unchanged.

app.include_router(api_router)
app.include_router(export_router)
_NEXT_INDEX = os.path.join("app", "static", "next", "index.html")


def _next_stylesheet():
    """The redesign's built stylesheet (hashed filename), shared by every
    server-rendered page so all tabs carry the same shell and palette."""
    try:
        with open(_NEXT_INDEX, encoding="utf-8") as fh:
            match = re.search(r'href="(/static/next/assets/[^"]+\.css)"', fh.read())
        return match.group(1) if match else ""
    except OSError:
        return ""


templates.env.globals["shell_css"] = _next_stylesheet()


@app.get("/next", dependencies=[Depends(require_login)])
def next_dashboard():
    if not os.path.exists(_NEXT_INDEX):
        raise HTTPException(status_code=404, detail="New dashboard has not been built")
    return FileResponse(_NEXT_INDEX, headers={"Cache-Control": "no-cache"})


def _scan_state():
    s = _last_run_status
    return {"running": _scrape_lock.locked(), "status": s["status"], "progress": s["progress"],
            "done": s["companies_done"], "total": s["companies_total"],
            "company": s["current_company"]}


@app.post("/api/scan", dependencies=[Depends(require_login_api)])
def api_scan_start():
    if not _scrape_lock.locked():
        threading.Thread(target=scheduled_scrape, daemon=True).start()
    return {**_scan_state(), "running": True}


@app.get("/api/scan", dependencies=[Depends(require_login_api)])
def api_scan_status():
    return _scan_state()


# ── Companies CRUD ─────────────────────────────────────────────────────

@app.get("/companies", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def companies_page(request: Request):
    with get_conn() as c:
        companies = c.execute("""
            SELECT co.*, COUNT(j.id) AS active_jobs,
                   (SELECT COUNT(*) FROM jobs t
                    WHERE t.company_id = co.id AND t.app_status != '') AS tracked_apps
            FROM companies co
            LEFT JOIN jobs j ON j.company_id = co.id AND j.status = 'active'
            GROUP BY co.id
            ORDER BY co.name
        """).fetchall()
        added_names = {row["name"] for row in c.execute("SELECT name FROM companies").fetchall()}
    return templates.TemplateResponse(request, "companies.html", {
        "companies": companies,
        "recommended": RECOMMENDED,
        "added_names": added_names,
    })


def _normalize_url(url: str) -> str:
    """Normalize a careers URL for duplicate detection."""
    return (url or "").strip().lower().rstrip("/").replace("http://", "https://")


def _find_dup_company(c, url: str):
    """Return the name of an existing company whose URL normalizes to the same
    value as `url`, else None. Compared in Python so we don't rely on fragile
    SQL slash-stripping, which used to produce false collisions and block
    legitimate new companies."""
    norm = _normalize_url(url)
    if not norm:
        return None
    for row in c.execute("SELECT name, url FROM companies").fetchall():
        if _normalize_url(row["url"]) == norm:
            return row["name"]
    return None


@app.post("/companies/recommended/add", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def recommended_add(name: str = Form(...), url: str = Form(...)):
    """HTMX: add a recommended company and return an 'Added' badge."""
    with get_conn() as c:
        # Reject duplicates by URL — name-only uniqueness has bitten us before
        # (e.g. "Anduril" vs "Anduril Industries" pointing to the same Greenhouse).
        existing = _find_dup_company(c, url)
        if existing:
            return HTMLResponse(
                f'<span class="px-2 py-1 text-xs font-medium text-amber-700 '
                f'bg-amber-50 border border-amber-200 rounded">Already added as {existing}</span>'
            )
        c.execute(
            "INSERT OR IGNORE INTO companies (name, url) VALUES (?, ?)",
            (name.strip(), url.strip()),
        )
    return HTMLResponse(
        '<span class="px-2 py-1 text-xs font-medium text-emerald-700 '
        'bg-emerald-50 border border-emerald-200 rounded">✓ Added</span>'
    )


@app.post("/companies/add", dependencies=[Depends(require_login)])
def companies_add(name: str = Form(...), url: str = Form(...),
                  ignore_location_filter: str = Form("")):
    ignore = 1 if ignore_location_filter else 0
    with get_conn() as c:
        # URL uniqueness check — prevents "Anduril" vs "Anduril Industries"
        # both pointing to the same Greenhouse board, which causes false
        # "NEW" flags and duplicate digest entries.
        existing = _find_dup_company(c, url)
        if existing:
            return RedirectResponse(
                f"/companies?err=dup_url&existing={existing}", status_code=303
            )
        c.execute("INSERT OR IGNORE INTO companies (name, url, ignore_location_filter) VALUES (?, ?, ?)",
                  (name.strip(), url.strip(), ignore))
    return RedirectResponse("/companies", status_code=303)


@app.post("/companies/{cid}/toggle", dependencies=[Depends(require_login)])
def companies_toggle(cid: int):
    with get_conn() as c:
        c.execute("UPDATE companies SET enabled = 1 - enabled WHERE id = ?", (cid,))
    return RedirectResponse("/companies", status_code=303)


@app.post("/companies/{cid}/delete", dependencies=[Depends(require_login)])
def companies_delete(cid: int):
    with get_conn() as c:
        c.execute("DELETE FROM jobs WHERE company_id = ?", (cid,))
        c.execute("DELETE FROM companies WHERE id = ?", (cid,))
    return RedirectResponse("/companies", status_code=303)


@app.post("/companies/bulk-delete", dependencies=[Depends(require_login)])
def companies_bulk_delete(ids: list[int] = Form([])):
    if not ids:
        return RedirectResponse("/companies", status_code=303)
    qs = ",".join("?" * len(ids))
    with get_conn() as c:
        names = [r["name"] for r in c.execute(
            f"SELECT name FROM companies WHERE id IN ({qs})", ids)]
        c.execute(f"DELETE FROM jobs WHERE company_id IN ({qs})", ids)
        c.execute(f"DELETE FROM companies WHERE id IN ({qs})", ids)
    log.info("Bulk-deleted %d companies: %s", len(names), ", ".join(names))
    return RedirectResponse(f"/companies?deleted={len(names)}", status_code=303)


def _fetch_company_with_count(cid: int):
    """Helper: load one company row plus its active job count (matches the columns
    the company row template expects)."""
    with get_conn() as c:
        return c.execute("""
            SELECT co.*, COUNT(j.id) AS active_jobs,
                   (SELECT COUNT(*) FROM jobs t
                    WHERE t.company_id = co.id AND t.app_status != '') AS tracked_apps
            FROM companies co
            LEFT JOIN jobs j ON j.company_id = co.id AND j.status = 'active'
            WHERE co.id = ?
            GROUP BY co.id
        """, (cid,)).fetchone()


@app.get("/companies/{cid}/edit-form", response_class=HTMLResponse,
         dependencies=[Depends(require_login)])
def company_edit_form(request: Request, cid: int):
    co = _fetch_company_with_count(cid)
    if not co:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "_company_row.html",
                                      {"co": co, "mode": "edit"})


@app.get("/companies/{cid}/row", response_class=HTMLResponse,
         dependencies=[Depends(require_login)])
def company_row(request: Request, cid: int):
    co = _fetch_company_with_count(cid)
    if not co:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "_company_row.html",
                                      {"co": co, "mode": "display"})


@app.post("/companies/{cid}/edit", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def company_edit(request: Request, cid: int,
                 name: str = Form(...), url: str = Form(...),
                 ignore_location_filter: str = Form(""),
                 funding_stage: str = Form(""),
                 revenue_band: str = Form(""),
                 pitch_style: str = Form(""),
                 extra_keywords: str = Form(""),
                 ignore_keyword_filter: str = Form("")):
    ignore = 1 if ignore_location_filter else 0
    ignore_kw = 1 if ignore_keyword_filter else 0
    extra_keywords = ", ".join(
        t.strip().lower() for t in extra_keywords.split(",") if t.strip())[:500]
    valid_stages = {"", "public", "series-c-plus", "series-b", "series-a",
                    "seed", "pe-backed", "corporate-owned"}
    valid_bands = {"", "pre-revenue", "under-5m", "5m-25m", "25m-100m", "100m-plus"}
    if funding_stage not in valid_stages:
        funding_stage = ""
    if revenue_band not in valid_bands:
        revenue_band = ""
    with get_conn() as c:
        c.execute(
            "UPDATE companies SET name = ?, url = ?, ignore_location_filter = ?, "
            "funding_stage = ?, revenue_band = ?, pitch_style = ?, "
            "extra_keywords = ?, ignore_keyword_filter = ? WHERE id = ?",
            (name.strip(), url.strip(), ignore, funding_stage, revenue_band,
             pitch_style.strip()[:2000], extra_keywords, ignore_kw, cid),
        )
    co = _fetch_company_with_count(cid)
    if not co:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "_company_row.html",
                                      {"co": co, "mode": "display"})


# ── Keywords CRUD ──────────────────────────────────────────────────────

@app.get("/keywords", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def keywords_page(request: Request):
    with get_conn() as c:
        include = c.execute("SELECT * FROM keywords WHERE group_name = 'include' ORDER BY term").fetchall()
        excl_titles = c.execute("SELECT * FROM exclusions WHERE category = 'title' ORDER BY term").fetchall()
        excl_seniority = c.execute("SELECT * FROM exclusions WHERE category = 'seniority' ORDER BY term").fetchall()
        locations = c.execute("SELECT * FROM locations ORDER BY term").fetchall()
    return templates.TemplateResponse(request, "keywords.html", {
        "include_keywords": include,
        "excl_titles": excl_titles,
        "excl_seniority": excl_seniority,
        "locations": locations,
    })


@app.post("/keywords/add", dependencies=[Depends(require_login)])
def keywords_add(term: str = Form(...), kind: str = Form(...)):
    """kind: include | exclude_title | exclude_seniority | location"""
    term = term.strip().lower()
    if not term:
        return RedirectResponse("/keywords", status_code=303)
    with get_conn() as c:
        if kind == "include":
            c.execute("INSERT OR IGNORE INTO keywords (group_name, term) VALUES ('include', ?)", (term,))
        elif kind == "exclude_title":
            c.execute("INSERT OR IGNORE INTO exclusions (category, term) VALUES ('title', ?)", (term,))
        elif kind == "exclude_seniority":
            c.execute("INSERT OR IGNORE INTO exclusions (category, term) VALUES ('seniority', ?)", (term,))
        elif kind == "location":
            c.execute("INSERT OR IGNORE INTO locations (term) VALUES (?)", (term,))
    return RedirectResponse("/keywords", status_code=303)


@app.post("/keywords/{table}/{rid}/toggle", dependencies=[Depends(require_login)])
def keywords_toggle(table: str, rid: int):
    table_map = {"keywords": "keywords", "exclusions": "exclusions", "locations": "locations"}
    if table not in table_map:
        raise HTTPException(400)
    with get_conn() as c:
        c.execute(f"UPDATE {table_map[table]} SET enabled = 1 - enabled WHERE id = ?", (rid,))
    return RedirectResponse("/keywords", status_code=303)


@app.post("/keywords/{table}/{rid}/delete", dependencies=[Depends(require_login)])
def keywords_delete(table: str, rid: int):
    table_map = {"keywords": "keywords", "exclusions": "exclusions", "locations": "locations"}
    if table not in table_map:
        raise HTTPException(400)
    with get_conn() as c:
        c.execute(f"DELETE FROM {table_map[table]} WHERE id = ?", (rid,))
    return RedirectResponse("/keywords", status_code=303)


# ── Job actions ────────────────────────────────────────────────────────

@app.post("/jobs/{jid}/star", dependencies=[Depends(require_login)])
def job_star(jid: str, request: Request):
    with get_conn() as c:
        c.execute("UPDATE jobs SET starred = 1 - starred WHERE id = ?", (jid,))
    referer = request.headers.get("referer", "/")
    return RedirectResponse(referer, status_code=303)


@app.post("/jobs/{jid}/hide", dependencies=[Depends(require_login)])
def job_hide(jid: str, request: Request):
    with get_conn() as c:
        c.execute("UPDATE jobs SET hidden = 1 WHERE id = ?", (jid,))
    referer = request.headers.get("referer", "/")
    return RedirectResponse(referer, status_code=303)


# ── Bulk job actions ──────────────────────────────────────────────────

@app.post("/jobs/bulk/star", dependencies=[Depends(require_login)])
def jobs_bulk_star(job_ids: list[str] = Form([])):
    """Toggle star for many jobs (each individually toggles)."""
    if not job_ids:
        return {"ok": True, "updated": 0}
    placeholders = ",".join("?" * len(job_ids))
    with get_conn() as c:
        c.execute(
            f"UPDATE jobs SET starred = 1 - starred WHERE id IN ({placeholders})",
            job_ids,
        )
    return {"ok": True, "updated": len(job_ids)}


@app.post("/jobs/bulk/hide", dependencies=[Depends(require_login)])
def jobs_bulk_hide(job_ids: list[str] = Form([])):
    if not job_ids:
        return {"ok": True, "updated": 0}
    placeholders = ",".join("?" * len(job_ids))
    with get_conn() as c:
        c.execute(
            f"UPDATE jobs SET hidden = 1 WHERE id IN ({placeholders})",
            job_ids,
        )
    return {"ok": True, "updated": len(job_ids)}


@app.post("/jobs/bulk/status", dependencies=[Depends(require_login)])
def jobs_bulk_status(job_ids: list[str] = Form([]), status: str = Form("")):
    valid = {v for v, _ in _APP_STATUSES}
    if status not in valid:
        status = ""
    if not job_ids:
        return {"ok": True, "updated": 0}
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with get_conn() as c:
        funnel.apply_status(c, job_ids, status, today)
    return {"ok": True, "updated": len(job_ids), "status": status}


@app.post("/jobs/{jid}/rescore", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def job_rescore(jid: str):
    """HTMX: re-run AI analysis for a single job and return the updated score badge."""
    from .ai_analyzer import ai_configured, analyze_job

    def _badge_html(score: int) -> str:
        color = ("bg-emerald-600" if score >= 75
                 else "bg-amber-500" if score >= 50
                 else "bg-slate-400")
        return (
            f'<span id="score-{jid}" class="inline-flex items-center gap-1">'
            f'<span class="px-2 py-0.5 text-xs font-bold text-white rounded {color}">'
            f'{score}% MATCH</span>'
            f'<button hx-post="/jobs/{jid}/rescore" hx-target="#score-{jid}" hx-swap="outerHTML"'
            f' class="text-slate-400 hover:text-slate-700 p-0.5 rounded transition-colors" title="Re-score">'
            f'<i data-lucide="refresh-cw" class="!w-3 !h-3"></i></button>'
            f'</span>'
        )

    def _err_html(msg: str) -> str:
        return (
            f'<span id="score-{jid}" class="inline-flex items-center gap-1">'
            f'<span class="text-xs text-rose-500">{msg}</span>'
            f'<button hx-post="/jobs/{jid}/rescore" hx-target="#score-{jid}" hx-swap="outerHTML"'
            f' class="text-slate-400 hover:text-slate-700 p-0.5 rounded transition-colors" title="Re-score">'
            f'<i data-lucide="refresh-cw" class="!w-3 !h-3"></i></button>'
            f'</span>'
        )

    if not ai_configured():
        return HTMLResponse(_err_html("No API key"))

    resume_text = (get_setting("resume_text", "") or "").strip()
    linkedin_text = (get_setting("linkedin_text", "") or "").strip()
    if not resume_text and not linkedin_text:
        return HTMLResponse(_err_html("No profile uploaded"))

    with get_conn() as c:
        job = c.execute(
            "SELECT id, title, location, description FROM jobs WHERE id = ?", (jid,)
        ).fetchone()
    if not job:
        return HTMLResponse(_err_html("Job not found"))

    try:
        score, summary, growth_score, growth_signals = analyze_job(
            resume_text, linkedin_text,
            job["title"], job["location"] or "", job["description"] or ""
        )
        with get_conn() as c:
            c.execute(
                "UPDATE jobs SET ai_score = ?, ai_summary = ?, "
                "growth_score = ?, growth_signals = ? WHERE id = ?",
                (score, summary, growth_score, ",".join(growth_signals), jid)
            )
        return HTMLResponse(_badge_html(score))
    except Exception as exc:
        log.warning(f"Re-score failed for {jid}: {exc}")
        return HTMLResponse(_err_html("Scoring failed"))


@app.post("/jobs/{jid}/status", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def job_status(jid: str, status: str = Form("")):
    """HTMX: update application tracking status for a job."""
    valid = {v for v, _ in _APP_STATUSES}
    if status not in valid:
        status = ""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with get_conn() as c:
        funnel.apply_status(c, [jid], status, today)
        # Read back so the widget renders the reason/channel dropdowns correctly
        row = c.execute(
            "SELECT archive_reason, app_channel FROM jobs WHERE id = ?", (jid,)
        ).fetchone()
    reason = row["archive_reason"] if row else ""
    channel = row["app_channel"] if row else ""
    return HTMLResponse(_status_widget_html(jid, status, reason, channel))


@app.post("/jobs/{jid}/channel", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def job_channel(jid: str, channel: str = Form("")):
    """HTMX: record how an application was made (referral / cold / SkillBridge)."""
    if channel not in {c for c, _ in funnel.CHANNELS}:
        channel = ""
    with get_conn() as c:
        c.execute("UPDATE jobs SET app_channel = ? WHERE id = ?", (channel, jid))
        row = c.execute(
            "SELECT app_status, archive_reason FROM jobs WHERE id = ?", (jid,)
        ).fetchone()
    status = row["app_status"] if row else ""
    reason = row["archive_reason"] if row else ""
    return HTMLResponse(_status_widget_html(jid, status, reason, channel))


@app.post("/jobs/{jid}/archive-reason", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def job_archive_reason(jid: str, reason: str = Form("")):
    """HTMX: save the reason for marking a job as 'passed'."""
    valid = {r[0] for r in _ARCHIVE_REASONS}
    if reason not in valid:
        reason = ""
    with get_conn() as c:
        c.execute("UPDATE jobs SET archive_reason = ? WHERE id = ?", (reason, jid))
        row = c.execute(
            "SELECT app_status, app_channel FROM jobs WHERE id = ?", (jid,)
        ).fetchone()
    status = row["app_status"] if row else ""
    return HTMLResponse(_status_widget_html(jid, status, reason, row["app_channel"] if row else ""))


@app.post("/jobs/{jid}/notes", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def job_notes(jid: str, notes: str = Form("")):
    """HTMX: save free-text notes for a job. Returns a brief 'Saved' confirmation."""
    with get_conn() as c:
        c.execute("UPDATE jobs SET notes = ? WHERE id = ?", (notes.strip(), jid))
    return HTMLResponse('<span class="text-emerald-600">✓ Saved</span>')


# ── Recruiter tracker ─────────────────────────────────────────────────

@app.get("/recruiters", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def recruiters_page(request: Request, edit_id: int = 0):
    with get_conn() as c:
        rows = c.execute(
            "SELECT * FROM recruiters ORDER BY company, name"
        ).fetchall()
        edit_rec = None
        if edit_id:
            edit_rec = c.execute(
                "SELECT * FROM recruiters WHERE id = ?", (edit_id,)
            ).fetchone()
        # For autocomplete: companies the user is tracking
        company_options = [
            r["name"] for r in c.execute(
                "SELECT name FROM companies ORDER BY name"
            ).fetchall()
        ]
    return templates.TemplateResponse(request, "recruiters.html", {
        "recruiters": rows,
        "edit_rec": edit_rec,
        "company_options": company_options,
    })


@app.post("/recruiters/add", dependencies=[Depends(require_login)])
def recruiter_add(name: str = Form(...), company: str = Form(""),
                  email: str = Form(""), linkedin_url: str = Form(""),
                  phone: str = Form(""), notes: str = Form("")):
    with get_conn() as c:
        c.execute(
            "INSERT INTO recruiters (name, company, email, linkedin_url, phone, notes) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (name.strip()[:100], company.strip()[:100], email.strip()[:200],
             linkedin_url.strip()[:300], phone.strip()[:50], notes.strip())
        )
    return RedirectResponse("/recruiters", status_code=303)


@app.post("/recruiters/{rid}/update", dependencies=[Depends(require_login)])
def recruiter_update(rid: int, name: str = Form(...), company: str = Form(""),
                     email: str = Form(""), linkedin_url: str = Form(""),
                     phone: str = Form(""), notes: str = Form("")):
    with get_conn() as c:
        c.execute(
            "UPDATE recruiters SET name = ?, company = ?, email = ?, "
            "linkedin_url = ?, phone = ?, notes = ? WHERE id = ?",
            (name.strip()[:100], company.strip()[:100], email.strip()[:200],
             linkedin_url.strip()[:300], phone.strip()[:50], notes.strip(), rid)
        )
    return RedirectResponse("/recruiters", status_code=303)


@app.post("/recruiters/{rid}/touch", dependencies=[Depends(require_login)])
def recruiter_touch(rid: int):
    """Mark recruiter as contacted today."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with get_conn() as c:
        c.execute("UPDATE recruiters SET last_contacted = ? WHERE id = ?", (today, rid))
    return RedirectResponse("/recruiters", status_code=303)


@app.post("/recruiters/{rid}/delete", dependencies=[Depends(require_login)])
def recruiter_delete(rid: int):
    with get_conn() as c:
        c.execute("DELETE FROM recruiters WHERE id = ?", (rid,))
    return RedirectResponse("/recruiters", status_code=303)


# ── Manual job add (used by browser bookmarklet) ──────────────────────

@app.get("/jobs/add", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def add_job_page(request: Request, url: str = "", title: str = ""):
    """Form to manually add a job (typically opened by the browser bookmarklet)."""
    with get_conn() as c:
        companies = c.execute(
            "SELECT name FROM companies ORDER BY name"
        ).fetchall()
    return templates.TemplateResponse(request, "add_job.html", {
        "url": url,
        "title": title,
        "companies": [r["name"] for r in companies],
    })


@app.post("/jobs/add", dependencies=[Depends(require_login)])
def add_job_submit(title: str = Form(...), url: str = Form(...),
                   company_name: str = Form(...), location: str = Form(""),
                   description: str = Form("")):
    import hashlib
    company_name = company_name.strip()
    title = title.strip()
    url = url.strip()
    if not company_name or not title or not url:
        return RedirectResponse("/jobs/add?err=missing", status_code=303)
    with get_conn() as c:
        # Get-or-create company. Look up by name FIRST, then by URL — prevents
        # "Anduril" vs "Anduril Industries" duplicates when the user types
        # a short name for a company we already track under the official name.
        row = c.execute(
            "SELECT id FROM companies WHERE name = ?", (company_name,)
        ).fetchone()
        if not row:
            # Fall back to URL match: if any existing company shares the same
            # careers-board host/path, reuse that company instead of duplicating.
            norm = _normalize_url(url)
            # Match against the URL's base (host + first path segment) since
            # job URLs include /jobs/12345 but the company URL is /COMPANY only.
            from urllib.parse import urlparse
            p = urlparse(norm)
            base_guess = f"{p.scheme}://{p.netloc}{('/' + p.path.strip('/').split('/')[0]) if p.path.strip('/') else ''}"
            row = c.execute(
                "SELECT id FROM companies WHERE LOWER(url) = ? OR LOWER(url) LIKE ?",
                (base_guess, f"{base_guess}%")
            ).fetchone()
        if row:
            company_id = row["id"]
        else:
            # INSERT OR IGNORE so the normalized-URL unique index can't 500 us;
            # if the board already exists under another name, reuse that row.
            cur = c.execute(
                "INSERT OR IGNORE INTO companies (name, url, enabled) VALUES (?, ?, 0)",
                (company_name, url)
            )
            if cur.rowcount:
                company_id = cur.lastrowid
            else:
                company_id = c.execute(
                    "SELECT id FROM companies "
                    "WHERE LOWER(RTRIM(TRIM(url), '/')) = LOWER(RTRIM(TRIM(?), '/')) LIMIT 1",
                    (url,)
                ).fetchone()["id"]
        # Stable manual job ID derived from URL
        jid = "manual_" + hashlib.sha1(url.encode()).hexdigest()[:14]
        c.execute("""
            INSERT INTO jobs (id, company_id, title, url, location, description,
                              status, is_new, manual)
            VALUES (?, ?, ?, ?, ?, ?, 'active', 1, 1)
            ON CONFLICT(id) DO UPDATE SET
                title = excluded.title,
                location = excluded.location,
                description = excluded.description,
                status = 'active'
        """, (jid, company_id, title, url, location.strip(), description.strip()))
    # Close the popup window if opened via bookmarklet; fall back to redirect.
    return HTMLResponse(
        '<!doctype html><html><body style="font-family:sans-serif;padding:30px">'
        '<h3 style="color:#16a34a">✓ Job added</h3>'
        '<p>You can close this window.</p>'
        '<script>setTimeout(function(){window.close();window.location="/";},800);</script>'
        '</body></html>'
    )


# ── STAR story bank ───────────────────────────────────────────────────

_COMPETENCY_OPTIONS = [
    "leadership", "crisis-management", "cross-functional", "technical-depth",
    "conflict-resolution", "customer-focus", "planning", "mentorship",
    "ambiguity", "innovation", "execution-under-pressure",
]


@app.get("/stories", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def stories_page(request: Request):
    with get_conn() as c:
        rows = c.execute(
            "SELECT * FROM star_stories ORDER BY created_at DESC"
        ).fetchall()
    return templates.TemplateResponse(request, "stories.html", {
        "stories": rows,
        "competency_options": _COMPETENCY_OPTIONS,
        "edit_id": None,
        "is_edit": False,
        "s": None,
        "ai_key_set": ai_configured(),
        "ai_banner": None,
    })


@app.get("/stories/{sid}/edit", response_class=HTMLResponse,
         dependencies=[Depends(require_login)])
def story_edit_page(request: Request, sid: int):
    with get_conn() as c:
        rows = c.execute(
            "SELECT * FROM star_stories ORDER BY created_at DESC"
        ).fetchall()
        target = c.execute(
            "SELECT * FROM star_stories WHERE id = ?", (sid,)
        ).fetchone()
    if not target:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "stories.html", {
        "stories": rows,
        "competency_options": _COMPETENCY_OPTIONS,
        "edit_id": sid,
        "is_edit": True,
        "s": target,
        "ai_key_set": ai_configured(),
        "ai_banner": None,
    })


# ── AI assistance for STAR stories ────────────────────────────────────

@app.post("/stories/ai/draft", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def story_ai_draft(request: Request, description: str = Form(...)):
    """HTMX: take a free-form description, return the form partial pre-filled
    with AI-extracted STAR fields."""
    from .ai_analyzer import extract_star_from_description
    try:
        draft = extract_star_from_description(description)
    except Exception as exc:
        log.warning(f"STAR draft failed: {exc}")
        return HTMLResponse(
            '<div id="story-form-wrapper" class="bg-white border border-rose-300 rounded-lg p-5 mb-6">'
            '<p class="text-sm text-rose-600">Draft failed — check Fly logs and try again.</p>'
            '</div>'
        )
    # Build "fake" story object so the partial can render it; pass suggested
    # competencies separately so the chip UI can highlight them.
    s = {
        "title": draft["title"],
        "situation": draft["situation"],
        "task": draft["task"],
        "action": draft["action"],
        "result": draft["result"],
        "competencies": "",   # user hasn't saved any yet
        "suggested_competencies": draft["suggested_competencies"],
    }
    suggested = ", ".join(draft["suggested_competencies"]) or "none"
    return templates.TemplateResponse(request, "_story_form.html", {
        "is_edit": False,
        "edit_id": None,
        "s": s,
        "competency_options": _COMPETENCY_OPTIONS,
        "ai_key_set": True,
        "ai_banner": f"✨ AI drafted — review below. Suggested competencies: {suggested}.",
    })


@app.post("/stories/ai/polish", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def story_ai_polish(request: Request, title: str = Form(""),
                    situation: str = Form(""), task: str = Form(""),
                    action: str = Form(""), result: str = Form(""),
                    competencies: list[str] = Form([])):
    """HTMX: polish the existing STAR fields and return the refreshed form."""
    from .ai_analyzer import polish_star
    try:
        polished = polish_star(title, situation, task, action, result)
    except Exception as exc:
        log.warning(f"STAR polish failed: {exc}")
        return HTMLResponse(
            '<div id="story-form-wrapper" class="bg-white border border-rose-300 rounded-lg p-5 mb-6">'
            '<p class="text-sm text-rose-600">Polish failed — check Fly logs and try again.</p>'
            '</div>'
        )
    s = {
        "title": polished["title"],
        "situation": polished["situation"],
        "task": polished["task"],
        "action": polished["action"],
        "result": polished["result"],
        "competencies": ",".join(competencies),  # preserve user's tagged set
        "suggested_competencies": [],
    }
    return templates.TemplateResponse(request, "_story_form.html", {
        "is_edit": False,
        "edit_id": None,
        "s": s,
        "competency_options": _COMPETENCY_OPTIONS,
        "ai_key_set": True,
        "ai_banner": "✨ Polished — review changes below and save when ready.",
    })


@app.post("/stories/ai/critique", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def story_ai_critique(situation: str = Form(""), task: str = Form(""),
                      action: str = Form(""), result: str = Form("")):
    """HTMX: return a Markdown critique of the current STAR draft."""
    from .ai_analyzer import critique_star
    try:
        crit = critique_star(situation, task, action, result)
    except Exception as exc:
        log.warning(f"STAR critique failed: {exc}")
        return HTMLResponse(
            '<div id="ai-critique" class="mt-3 px-3 py-2 bg-rose-50 border border-rose-200 rounded text-xs text-rose-700">'
            'Critique failed — check Fly logs and try again.'
            '</div>'
        )
    safe = (crit.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;"))
    return HTMLResponse(
        '<div id="ai-critique" class="mt-3 bg-amber-50 border border-amber-200 rounded p-3">'
        '<div class="flex items-center justify-between mb-2">'
        '<span class="text-xs font-medium text-amber-900 uppercase tracking-wide">'
        '🔍 AI Coach Critique</span>'
        '<button onclick="this.parentNode.parentNode.outerHTML=\'<div id=\\\'ai-critique\\\' class=\\\'mt-3\\\'></div>\'"'
        ' class="text-xs text-slate-500 hover:text-slate-900">✕</button>'
        '</div>'
        f'<div class="text-xs text-slate-800 whitespace-pre-wrap leading-relaxed">{safe}</div>'
        '</div>'
    )


@app.post("/stories/add", dependencies=[Depends(require_login)])
def story_add(title: str = Form(...), situation: str = Form(""),
              task: str = Form(""), action: str = Form(""),
              result: str = Form(""), competencies: list[str] = Form([])):
    comp_csv = ",".join(c.strip() for c in competencies if c.strip())
    with get_conn() as c:
        c.execute(
            "INSERT INTO star_stories (title, situation, task, action, result, competencies) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (title.strip()[:200], situation.strip(), task.strip(),
             action.strip(), result.strip(), comp_csv)
        )
    return RedirectResponse("/stories", status_code=303)


@app.post("/stories/{sid}/update", dependencies=[Depends(require_login)])
def story_update(sid: int, title: str = Form(...), situation: str = Form(""),
                 task: str = Form(""), action: str = Form(""),
                 result: str = Form(""), competencies: list[str] = Form([])):
    comp_csv = ",".join(c.strip() for c in competencies if c.strip())
    with get_conn() as c:
        c.execute(
            "UPDATE star_stories SET title = ?, situation = ?, task = ?, "
            "action = ?, result = ?, competencies = ? WHERE id = ?",
            (title.strip()[:200], situation.strip(), task.strip(),
             action.strip(), result.strip(), comp_csv, sid)
        )
    return RedirectResponse("/stories", status_code=303)


@app.post("/stories/{sid}/delete", dependencies=[Depends(require_login)])
def story_delete(sid: int):
    with get_conn() as c:
        c.execute("DELETE FROM star_stories WHERE id = ?", (sid,))
    return RedirectResponse("/stories", status_code=303)


# ── Pitch generator ───────────────────────────────────────────────────

def _pitch_widget_html(jid: str, pitch: str) -> str:
    """Return the HTML fragment for the pitch area below a job card.
    Mirrors the Jinja macro pitch_widget() in dashboard.html."""
    if not pitch:
        return (
            f'<div id="pitch-{jid}" class="mt-2">'
            f'<button hx-post="/jobs/{jid}/pitch"'
            f' hx-target="#pitch-{jid}" hx-swap="outerHTML" hx-disabled-elt="this"'
            f' hx-indicator="#pitch-loading-{jid}"'
            f' class="text-xs px-2 py-1 border border-slate-300 rounded'
            f' text-slate-600 hover:bg-slate-50 hover:text-slate-900">'
            f'✍️ Draft pitch</button>'
            f'<span id="pitch-loading-{jid}" class="htmx-indicator text-xs text-slate-400 ml-2">'
            f'Drafting (10–20s)…</span>'
            f'</div>'
        )
    safe = (pitch.replace("&", "&amp;")
                 .replace("<", "&lt;")
                 .replace(">", "&gt;"))
    return (
        f'<div id="pitch-{jid}" class="mt-2">'
        f'<div class="bg-indigo-50 border border-indigo-200 rounded p-3">'
        f'<div class="flex items-center justify-between mb-2">'
        f'<span class="text-xs font-medium text-indigo-900 uppercase tracking-wide">'
        f'AI Pitch Draft</span>'
        f'<div class="flex items-center gap-1">'
        f'<button onclick="navigator.clipboard.writeText(document.getElementById(\'pitch-text-{jid}\').innerText);'
        f'this.textContent=\'✓ Copied\';setTimeout(()=>this.textContent=\'Copy\',1500)"'
        f' class="text-xs px-2 py-0.5 text-slate-600 hover:text-slate-900 border border-slate-300 rounded hover:bg-white">'
        f'Copy</button>'
        f'<button hx-post="/jobs/{jid}/pitch" hx-target="#pitch-{jid}"'
        f' hx-swap="outerHTML" hx-disabled-elt="this" title="Regenerate"'
        f' class="text-xs px-2 py-0.5 text-slate-600 hover:text-slate-900 border border-slate-300 rounded hover:bg-white">'
        f'↻</button>'
        f'<button hx-post="/jobs/{jid}/pitch/clear" hx-target="#pitch-{jid}"'
        f' hx-swap="outerHTML" title="Clear"'
        f' class="text-xs px-2 py-0.5 text-slate-600 hover:text-rose-600 border border-slate-300 rounded hover:bg-white">'
        f'✕</button>'
        f'</div></div>'
        f'<div id="pitch-text-{jid}" class="text-xs text-slate-800 whitespace-pre-wrap leading-relaxed">'
        f'{safe}</div>'
        f'</div></div>'
    )


def _pitch_error_html(jid: str, msg: str) -> str:
    return (
        f'<div id="pitch-{jid}" class="mt-2">'
        f'<div class="text-xs text-rose-600">{msg}</div>'
        f'<button hx-post="/jobs/{jid}/pitch" hx-target="#pitch-{jid}"'
        f' hx-swap="outerHTML" hx-disabled-elt="this"'
        f' class="text-xs px-2 py-1 mt-1 border border-slate-300 rounded'
        f' text-slate-600 hover:bg-slate-50">Retry</button>'
        f'</div>'
    )


@app.post("/jobs/{jid}/pitch", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def job_pitch_generate(jid: str):
    """HTMX: generate (or regenerate) the AI pitch for one job."""
    from .ai_analyzer import ai_configured, generate_pitch

    if not ai_configured():
        return HTMLResponse(_pitch_error_html(jid, "No API key configured"))

    resume_text = (get_setting("resume_text", "") or "").strip()
    linkedin_text = (get_setting("linkedin_text", "") or "").strip()
    if not resume_text and not linkedin_text:
        return HTMLResponse(_pitch_error_html(jid, "Upload a resume in Settings first"))

    with get_conn() as c:
        job = c.execute(
            "SELECT j.id, j.title, j.location, j.description, "
            "co.name AS company_name, co.pitch_style "
            "FROM jobs j JOIN companies co ON co.id = j.company_id "
            "WHERE j.id = ?", (jid,)
        ).fetchone()
    if not job:
        return HTMLResponse(_pitch_error_html(jid, "Job not found"))

    try:
        pitch = generate_pitch(
            resume_text, linkedin_text,
            job["title"], job["location"] or "", job["description"] or "",
            company_name=job["company_name"],
            company_pitch_style=job["pitch_style"] or "",
        )
    except Exception as exc:
        log.warning(f"Pitch generation failed for {jid}: {exc}")
        return HTMLResponse(_pitch_error_html(jid, "Generation failed — check logs"))

    with get_conn() as c:
        c.execute("UPDATE jobs SET pitch = ? WHERE id = ?", (pitch, jid))
    return HTMLResponse(_pitch_widget_html(jid, pitch))


@app.post("/jobs/{jid}/pitch/clear", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def job_pitch_clear(jid: str):
    """HTMX: clear the saved pitch for a job."""
    with get_conn() as c:
        c.execute("UPDATE jobs SET pitch = '' WHERE id = ?", (jid,))
    return HTMLResponse(_pitch_widget_html(jid, ""))


# ── Tailor: critique a pasted draft resume + cover letter vs. this job ────

def _tailor_feedback_html(jid: str, feedback: str) -> str:
    """Render the Tailor analysis box. Mirrors the inline block in
    tailor_widget() in dashboard.html (same #tailor-fb-{jid} container)."""
    if not feedback:
        return f'<div id="tailor-fb-{jid}"></div>'
    safe = (feedback.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    return (
        f'<div id="tailor-fb-{jid}" class="mt-2 bg-amber-50 border border-amber-200 rounded p-3">'
        f'<div class="flex items-center justify-between mb-2">'
        f'<span class="text-xs font-medium text-amber-900 uppercase tracking-wide">Tailor Analysis</span>'
        f'<button hx-post="/jobs/{jid}/tailor/clear" hx-target="#tailor-fb-{jid}" hx-swap="outerHTML"'
        f' class="text-xs px-2 py-0.5 text-slate-600 hover:text-rose-600 border border-slate-300 rounded hover:bg-white">'
        f'✕</button></div>'
        f'<div class="text-xs text-slate-800 whitespace-pre-wrap leading-relaxed">{safe}</div>'
        f'</div>'
    )


@app.post("/jobs/{jid}/drafts", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def job_drafts_save(jid: str, draft_resume: str = Form(""), draft_cover: str = Form("")):
    """HTMX: auto-save the pasted draft resume + cover letter for a job."""
    with get_conn() as c:
        c.execute("UPDATE jobs SET draft_resume = ?, draft_cover = ? WHERE id = ?",
                  (draft_resume, draft_cover, jid))
    return HTMLResponse('<span class="text-xs text-emerald-600">saved ✓</span>')


@app.post("/jobs/{jid}/tailor", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def job_tailor(jid: str, draft_resume: str = Form(""), draft_cover: str = Form("")):
    """HTMX: save the drafts, then critique them against this specific job."""
    from .ai_analyzer import ai_configured, critique_application

    with get_conn() as c:
        c.execute("UPDATE jobs SET draft_resume = ?, draft_cover = ? WHERE id = ?",
                  (draft_resume, draft_cover, jid))
        job = c.execute(
            "SELECT j.title, j.location, j.description, co.name AS company_name "
            "FROM jobs j JOIN companies co ON co.id = j.company_id WHERE j.id = ?",
            (jid,)).fetchone()
    if not job:
        return HTMLResponse(_tailor_feedback_html(jid, "Job not found."))
    if not ai_configured():
        return HTMLResponse(_tailor_feedback_html(jid, "No API key configured."))
    if not draft_resume.strip() and not draft_cover.strip():
        return HTMLResponse(_tailor_feedback_html(
            jid, "Paste a draft resume or cover letter above, then Analyze."))

    try:
        fb = critique_application(
            job["title"], job["location"] or "", job["description"] or "",
            job["company_name"], draft_resume, draft_cover)
    except Exception as exc:
        log.warning(f"Tailor analysis failed for {jid}: {exc}")
        return HTMLResponse(_tailor_feedback_html(jid, "Analysis failed — check logs."))

    with get_conn() as c:
        c.execute("UPDATE jobs SET tailor_feedback = ? WHERE id = ?", (fb, jid))
    return HTMLResponse(_tailor_feedback_html(jid, fb))


@app.post("/jobs/{jid}/tailor/clear", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def job_tailor_clear(jid: str):
    """HTMX: clear the saved Tailor analysis (keeps the drafts)."""
    with get_conn() as c:
        c.execute("UPDATE jobs SET tailor_feedback = '' WHERE id = ?", (jid,))
    return HTMLResponse(_tailor_feedback_html(jid, ""))


# ── Interview prep generator ──────────────────────────────────────────

def _prep_widget_html(jid: str, prep: str) -> str:
    """HTML fragment for the interview-prep area on a job card."""
    if not prep:
        return (
            f'<div id="prep-{jid}" class="mt-2">'
            f'<button hx-post="/jobs/{jid}/interview-prep"'
            f' hx-target="#prep-{jid}" hx-swap="outerHTML" hx-disabled-elt="this"'
            f' hx-indicator="#prep-loading-{jid}"'
            f' class="text-xs px-2 py-1 border border-slate-300 rounded'
            f' text-slate-600 hover:bg-slate-50 hover:text-slate-900">'
            f'🎤 Interview prep</button>'
            f'<span id="prep-loading-{jid}" class="htmx-indicator text-xs text-slate-400 ml-2">'
            f'Prepping (15–30s)…</span>'
            f'</div>'
        )
    safe = (prep.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;"))
    return (
        f'<div id="prep-{jid}" class="mt-2">'
        f'<div class="bg-purple-50 border border-purple-200 rounded p-3">'
        f'<div class="flex items-center justify-between mb-2">'
        f'<span class="text-xs font-medium text-purple-900 uppercase tracking-wide">'
        f'Interview Prep</span>'
        f'<div class="flex items-center gap-1">'
        f'<button onclick="navigator.clipboard.writeText(document.getElementById(\'prep-text-{jid}\').innerText);'
        f'this.textContent=\'✓ Copied\';setTimeout(()=>this.textContent=\'Copy\',1500)"'
        f' class="text-xs px-2 py-0.5 text-slate-600 hover:text-slate-900 border border-slate-300 rounded hover:bg-white">'
        f'Copy</button>'
        f'<button hx-post="/jobs/{jid}/interview-prep" hx-target="#prep-{jid}"'
        f' hx-swap="outerHTML" hx-disabled-elt="this" title="Regenerate"'
        f' class="text-xs px-2 py-0.5 text-slate-600 hover:text-slate-900 border border-slate-300 rounded hover:bg-white">'
        f'↻</button>'
        f'<button hx-post="/jobs/{jid}/interview-prep/clear" hx-target="#prep-{jid}"'
        f' hx-swap="outerHTML" title="Clear"'
        f' class="text-xs px-2 py-0.5 text-slate-600 hover:text-rose-600 border border-slate-300 rounded hover:bg-white">'
        f'✕</button>'
        f'</div></div>'
        f'<div id="prep-text-{jid}" class="text-xs text-slate-800 whitespace-pre-wrap leading-relaxed font-mono">'
        f'{safe}</div>'
        f'</div></div>'
    )


def _prep_error_html(jid: str, msg: str) -> str:
    return (
        f'<div id="prep-{jid}" class="mt-2">'
        f'<div class="text-xs text-rose-600">{msg}</div>'
        f'<button hx-post="/jobs/{jid}/interview-prep" hx-target="#prep-{jid}"'
        f' hx-swap="outerHTML" hx-disabled-elt="this"'
        f' class="text-xs px-2 py-1 mt-1 border border-slate-300 rounded'
        f' text-slate-600 hover:bg-slate-50">Retry</button>'
        f'</div>'
    )


@app.post("/jobs/{jid}/interview-prep", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def job_interview_prep(jid: str):
    """HTMX: generate (or regenerate) the interview prep brief for a job."""
    from .ai_analyzer import ai_configured, generate_interview_prep

    if not ai_configured():
        return HTMLResponse(_prep_error_html(jid, "No API key configured"))

    resume_text = (get_setting("resume_text", "") or "").strip()
    linkedin_text = (get_setting("linkedin_text", "") or "").strip()
    if not resume_text and not linkedin_text:
        return HTMLResponse(_prep_error_html(jid, "Upload a resume in Settings first"))

    with get_conn() as c:
        job = c.execute(
            "SELECT id, title, location, description FROM jobs WHERE id = ?", (jid,)
        ).fetchone()
        stories = [dict(r) for r in c.execute(
            "SELECT title, situation, task, action, result, competencies "
            "FROM star_stories ORDER BY created_at DESC"
        ).fetchall()]
    if not job:
        return HTMLResponse(_prep_error_html(jid, "Job not found"))

    try:
        prep = generate_interview_prep(
            resume_text, linkedin_text, stories,
            job["title"], job["location"] or "", job["description"] or ""
        )
    except Exception as exc:
        log.warning(f"Interview prep failed for {jid}: {exc}")
        return HTMLResponse(_prep_error_html(jid, "Generation failed — check logs"))

    with get_conn() as c:
        c.execute("UPDATE jobs SET interview_prep = ? WHERE id = ?", (prep, jid))
    return HTMLResponse(_prep_widget_html(jid, prep))


@app.post("/jobs/{jid}/interview-prep/clear", response_class=HTMLResponse,
          dependencies=[Depends(require_login)])
def job_interview_prep_clear(jid: str):
    with get_conn() as c:
        c.execute("UPDATE jobs SET interview_prep = '' WHERE id = ?", (jid,))
    return HTMLResponse(_prep_widget_html(jid, ""))


# Matches a salary range: "$120,000 – $160,000" or "$120K - $160K"
_SALARY_RANGE_RE = re.compile(
    r'\$\s*[\d,]+(?:\.\d+)?(?:\s*[Kk])?'
    r'\s*[-–—/]+\s*'
    r'\$\s*[\d,]+(?:\.\d+)?(?:\s*[Kk])?',
    re.IGNORECASE,
)

# Matches a labeled salary (label must co-occur with a dollar amount on same line)
_SALARY_LABEL_RE = re.compile(
    r'\b(?:'
    r'(?:base|total|target|annual|hourly|competitive)\s+(?:salary|compensation|pay)'
    r'|salary\s*(?:range)?'
    r'|pay\s+range'
    r'|compensation\s*(?:range|package)?'
    r'|wage\s*(?:range)?'
    r'|hourly\s+rate'
    r')',
    re.IGNORECASE,
)

_DOLLAR_RE = re.compile(r'\$\s*[\d,]+', re.IGNORECASE)


def _extract_salary(description: str) -> str | None:
    """Return salary lines from a job description, or None if none found.
    A line qualifies if it has a dollar range, or has a salary-specific label
    alongside any dollar amount."""
    if not description:
        return None
    lines = description.splitlines()
    hits = []
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        has_range   = bool(_SALARY_RANGE_RE.search(stripped))
        has_labeled = bool(_SALARY_LABEL_RE.search(stripped)) and bool(_DOLLAR_RE.search(stripped))
        if has_range or has_labeled:
            # Include preceding short line as context (e.g. a "Compensation:" header)
            if i > 0 and lines[i - 1].strip() and not hits:
                prev = lines[i - 1].strip()
                if len(prev) < 80:
                    hits.append(prev)
            hits.append(stripped)
            if len(hits) >= 6:
                break
    return "\n".join(hits) if hits else None


@app.get("/jobs/{jid}/preview", response_class=HTMLResponse,
         dependencies=[Depends(require_login)])
def job_preview(jid: str):
    """HTMX fragment: return salary info extracted from the cached description."""
    with get_conn() as c:
        row = c.execute("SELECT description, url, first_seen FROM jobs WHERE id = ?",
                        (jid,)).fetchone()
    if not row:
        return HTMLResponse(
            '<div class="text-xs text-slate-400 italic mt-2">Job not found.</div>'
        )
    desc = (row["description"] or "").strip()
    # Fallback: desc_cache uses the same key as the job id
    if not desc:
        with get_conn() as c2:
            cached = c2.execute(
                "SELECT description FROM desc_cache WHERE cache_key = ?", (jid,)
            ).fetchone()
        if cached:
            desc = (cached["description"] or "").strip()

    salary = _extract_salary(desc) if desc else None

    # Format date posted: "May 20, 2026" from "2026-05-20 HH:MM:SS"
    date_posted = ""
    raw_date = row["first_seen"] or ""
    if raw_date:
        try:
            dt = datetime.fromisoformat(raw_date.replace(" ", "T"))
            date_posted = dt.strftime("%b %-d, %Y")
        except Exception:
            date_posted = raw_date[:10]

    date_line = (
        f'<div class="text-xs text-slate-400 mb-1">Posted {date_posted}</div>'
        if date_posted else ""
    )

    if salary:
        safe = (salary
                .replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
                .replace("\n", "<br>"))
        body = (
            f'{date_line}'
            f'<div class="text-xs font-medium text-emerald-700 leading-relaxed">{safe}</div>'
            f'<a href="{row["url"]}" target="_blank" '
            f'class="text-xs text-blue-600 hover:underline mt-1 inline-block">Open full posting →</a>'
        )
    elif desc:
        body = (
            f'{date_line}'
            f'<div class="text-xs text-slate-500 italic">'
            f'No salary info found. '
            f'<a href="{row["url"]}" target="_blank" class="underline">Open posting</a>.'
            f'</div>'
        )
    else:
        body = (
            f'{date_line}'
            f'<div class="text-xs text-slate-500 italic">'
            f'No description cached yet — run a scrape to fetch it. '
            f'<a href="{row["url"]}" target="_blank" class="underline">Open posting</a>.'
            f'</div>'
        )
    hide_btn = (
        f'<button hx-get="/jobs/{jid}/preview-close"'
        f' hx-target="#preview-{jid}" hx-swap="outerHTML"'
        f' class="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs border border-slate-300 rounded-full'
        f' bg-slate-100 text-slate-700 hover:bg-slate-200 cursor-pointer transition-colors">'
        f'<i data-lucide="dollar-sign" class="text-emerald-500"></i>'
        f'<span>Salary / Date</span>'
        f'<i data-lucide="chevron-up" class="!w-3 !h-3 text-slate-400"></i>'
        f'</button>'
    )
    return HTMLResponse(
        f'<div id="preview-{jid}" class="inline-block w-full">'
        f'{hide_btn}'
        f'<div class="mt-2 p-3 bg-slate-50 border border-slate-200 rounded">{body}</div>'
        f'</div>'
    )


@app.get("/jobs/{jid}/preview-close", response_class=HTMLResponse,
         dependencies=[Depends(require_login)])
def job_preview_close(jid: str):
    """HTMX fragment: collapse the preview back to just the toggle pill."""
    return HTMLResponse(
        f'<div id="preview-{jid}" class="inline">'
        f'<button hx-get="/jobs/{jid}/preview"'
        f' hx-target="#preview-{jid}" hx-swap="outerHTML"'
        f' class="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs border border-slate-300 rounded-full'
        f' bg-white text-slate-600 hover:bg-slate-50 hover:border-slate-400 cursor-pointer transition-colors">'
        f'<i data-lucide="dollar-sign" class="text-emerald-500"></i>'
        f'<span>Salary / Date</span>'
        f'<i data-lucide="chevron-right" class="!w-3 !h-3 text-slate-400"></i>'
        f'</button>'
        f'</div>'
    )


# ── Moat analysis ─────────────────────────────────────────────────────

@app.get("/moat", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def moat_page(request: Request):
    return templates.TemplateResponse(request, "moat.html", {
        "moat_text": get_setting("moat_analysis", ""),
        "moat_at": get_setting("moat_analysis_at", ""),
        "ai_key_set": ai_configured(),
    })


@app.post("/moat/refresh", dependencies=[Depends(require_login)])
def moat_refresh():
    """Run a fresh moat analysis over the top-scoring active jobs."""
    from .ai_analyzer import generate_moat_analysis
    if not ai_configured():
        return RedirectResponse("/moat?err=no_key", status_code=303)
    resume_text = (get_setting("resume_text", "") or "").strip()
    linkedin_text = (get_setting("linkedin_text", "") or "").strip()
    if not resume_text and not linkedin_text:
        return RedirectResponse("/moat?err=no_profile", status_code=303)

    with get_conn() as c:
        jobs = [dict(r) for r in c.execute("""
            SELECT j.id, j.title, j.ai_score, j.location, j.description,
                   co.name AS company_name
            FROM jobs j JOIN companies co ON co.id = j.company_id
            WHERE j.status = 'active' AND j.hidden = 0
              AND j.app_status NOT IN ('passed')
            ORDER BY j.ai_score IS NULL, j.ai_score DESC
            LIMIT 50
        """).fetchall()]

    if not jobs:
        return RedirectResponse("/moat?err=no_jobs", status_code=303)

    try:
        analysis = generate_moat_analysis(resume_text, linkedin_text, jobs)
    except Exception as exc:
        log.warning(f"Moat analysis failed: {exc}")
        return RedirectResponse("/moat?err=gen", status_code=303)

    set_setting("moat_analysis", analysis)
    set_setting("moat_analysis_at", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
    return RedirectResponse("/moat?ok=1", status_code=303)


# ── Development plan ──────────────────────────────────────────────────

@app.get("/develop", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def develop_page(request: Request):
    return templates.TemplateResponse(request, "develop.html", {
        "plan_text": get_setting("development_plan", ""),
        "plan_at": get_setting("development_plan_at", ""),
        "ai_key_set": ai_configured(),
    })


@app.post("/develop/refresh", dependencies=[Depends(require_login)])
def develop_refresh():
    """Generate a fresh development plan based on profile + scored JD sample."""
    from .ai_analyzer import generate_development_plan
    if not ai_configured():
        return RedirectResponse("/develop?err=no_key", status_code=303)
    resume_text = (get_setting("resume_text", "") or "").strip()
    linkedin_text = (get_setting("linkedin_text", "") or "").strip()
    if not resume_text and not linkedin_text:
        return RedirectResponse("/develop?err=no_profile", status_code=303)

    # EAS days for stage-awareness
    eas_setting = (get_setting("eas_date", "") or "").strip()
    eas_days = None
    if eas_setting:
        try:
            from datetime import date as _date
            eas_dt = datetime.strptime(eas_setting, "%Y-%m-%d").date()
            eas_days = (eas_dt - _date.today()).days
        except ValueError:
            pass

    # Sample ~30 jobs: top match, mid-band ("almost fits" — gap territory), high growth
    with get_conn() as c:
        top_match = [dict(r) for r in c.execute("""
            SELECT j.id, j.title, co.name AS company_name, j.ai_score,
                   j.growth_score, j.growth_signals, j.description
            FROM jobs j JOIN companies co ON co.id = j.company_id
            WHERE j.status = 'active' AND j.hidden = 0
              AND j.ai_score IS NOT NULL
            ORDER BY j.ai_score DESC LIMIT 12
        """).fetchall()]
        mid_match = [dict(r) for r in c.execute("""
            SELECT j.id, j.title, co.name AS company_name, j.ai_score,
                   j.growth_score, j.growth_signals, j.description
            FROM jobs j JOIN companies co ON co.id = j.company_id
            WHERE j.status = 'active' AND j.hidden = 0
              AND j.ai_score BETWEEN 50 AND 69
            ORDER BY j.ai_score DESC LIMIT 12
        """).fetchall()]
        high_growth = [dict(r) for r in c.execute("""
            SELECT j.id, j.title, co.name AS company_name, j.ai_score,
                   j.growth_score, j.growth_signals, j.description
            FROM jobs j JOIN companies co ON co.id = j.company_id
            WHERE j.status = 'active' AND j.hidden = 0
              AND j.growth_score >= 60
            ORDER BY j.growth_score DESC LIMIT 10
        """).fetchall()]

    # Dedupe by id, preserve sampling order so the AI sees variety
    seen = set()
    jobs_sample = []
    for batch in (top_match, mid_match, high_growth):
        for j in batch:
            if j["id"] not in seen:
                seen.add(j["id"])
                jobs_sample.append(j)

    if not jobs_sample:
        return RedirectResponse("/develop?err=no_jobs", status_code=303)

    try:
        plan = generate_development_plan(
            resume_text, linkedin_text, jobs_sample, eas_days
        )
    except Exception as exc:
        log.warning(f"Development plan generation failed: {exc}")
        return RedirectResponse("/develop?err=gen", status_code=303)

    set_setting("development_plan", plan)
    set_setting(
        "development_plan_at",
        datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    )
    return RedirectResponse("/develop?ok=1", status_code=303)


# ── Company dossier ───────────────────────────────────────────────────

@app.post("/intel/{cid}/dossier", dependencies=[Depends(require_login)])
def company_dossier_generate(cid: int):
    """Build (or rebuild) the pre-interview dossier for one company."""
    from .ai_analyzer import generate_company_dossier
    from .intel import get_cached_intel
    if not ai_configured():
        return RedirectResponse("/intel?err=no_key", status_code=303)
    resume_text = (get_setting("resume_text", "") or "").strip()
    with get_conn() as c:
        co = c.execute(
            "SELECT id, name, funding_note FROM companies WHERE id = ?", (cid,)
        ).fetchone()
    if not co:
        raise HTTPException(404)
    intel = get_cached_intel(co["name"])
    try:
        dossier = generate_company_dossier(
            co["name"], intel, co["funding_note"] or "", resume_text
        )
    except Exception as exc:
        log.warning(f"Dossier generation failed for {co['name']}: {exc}")
        return RedirectResponse("/intel?err=dossier", status_code=303)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    with get_conn() as c:
        c.execute(
            "UPDATE companies SET dossier = ?, dossier_at = ? WHERE id = ?",
            (dossier, now, cid)
        )
    return RedirectResponse("/intel?ok=dossier", status_code=303)


@app.post("/intel/{cid}/dossier/clear", dependencies=[Depends(require_login)])
def company_dossier_clear(cid: int):
    with get_conn() as c:
        c.execute("UPDATE companies SET dossier = '', dossier_at = NULL WHERE id = ?", (cid,))
    return RedirectResponse("/intel", status_code=303)


# ── Negotiation calculator ────────────────────────────────────────────

@app.get("/negotiate", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def negotiate_page(request: Request):
    return templates.TemplateResponse(request, "negotiate.html", {
        "ai_key_set": ai_configured(),
        "advice": None,
        "inputs": {},
    })


@app.post("/negotiate", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def negotiate_compute(request: Request,
                      company: str = Form(""), role: str = Form(""),
                      base_salary: str = Form(""), bonus: str = Form(""),
                      equity: str = Form(""), signing: str = Form(""),
                      location: str = Form(""), other: str = Form("")):
    from .ai_analyzer import generate_negotiation_advice
    if not ai_configured():
        return templates.TemplateResponse(request, "negotiate.html", {
            "ai_key_set": False, "advice": None,
            "inputs": {"company": company, "role": role, "base_salary": base_salary,
                       "bonus": bonus, "equity": equity, "signing": signing,
                       "location": location, "other": other},
            "error": "Add an Anthropic API key first.",
        })

    resume_text = (get_setting("resume_text", "") or "").strip()
    linkedin_text = (get_setting("linkedin_text", "") or "").strip()
    profile = resume_text or linkedin_text or "(no profile uploaded)"

    offer = (
        f"Company: {company}\n"
        f"Role: {role}\n"
        f"Base salary: {base_salary}\n"
        f"Bonus: {bonus}\n"
        f"Equity: {equity}\n"
        f"Signing: {signing}\n"
        f"Location: {location}\n"
        f"Other details: {other}"
    )
    try:
        advice = generate_negotiation_advice(profile, offer)
        error = None
    except Exception as exc:
        log.warning(f"Negotiation generation failed: {exc}")
        advice = None
        error = "Generation failed — check logs."

    return templates.TemplateResponse(request, "negotiate.html", {
        "ai_key_set": True,
        "advice": advice,
        "error": error,
        "inputs": {"company": company, "role": role, "base_salary": base_salary,
                   "bonus": bonus, "equity": equity, "signing": signing,
                   "location": location, "other": other},
    })


# ── Decision matrix ───────────────────────────────────────────────────

_DEFAULT_CRITERIA = [
    {"name": "Compensation",     "weight": 8},
    {"name": "Mission fit",      "weight": 9},
    {"name": "Learning / growth", "weight": 7},
    {"name": "Team caliber",     "weight": 7},
    {"name": "Location",         "weight": 6},
    {"name": "Runway / stability","weight": 5},
]


def _default_matrix_data():
    return {
        "options": [
            {"name": "Offer A", "notes": ""},
            {"name": "Offer B", "notes": ""},
        ],
        "criteria": list(_DEFAULT_CRITERIA),
        "scores": {},   # {option_idx: {criterion_idx: score}}
    }


def _matrix_results(data: dict) -> list:
    """Compute weighted scores per option, return ranked list."""
    options = data.get("options", [])
    criteria = data.get("criteria", [])
    scores = data.get("scores", {})
    total_weight = sum(c.get("weight", 0) for c in criteria) or 1
    results = []
    for oi, opt in enumerate(options):
        opt_scores = scores.get(str(oi), {})
        weighted = sum(
            (opt_scores.get(str(ci), 0) or 0) * c.get("weight", 0)
            for ci, c in enumerate(criteria)
        )
        normalized = weighted / total_weight  # 0-10 scale
        results.append({
            "idx": oi,
            "name": opt.get("name", f"Option {oi+1}"),
            "notes": opt.get("notes", ""),
            "weighted": weighted,
            "score": round(normalized, 2),
        })
    results.sort(key=lambda r: r["weighted"], reverse=True)
    return results


@app.get("/decide", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def decisions_page(request: Request):
    with get_conn() as c:
        rows = c.execute(
            "SELECT id, name, updated_at FROM decision_matrices ORDER BY updated_at DESC"
        ).fetchall()
    return templates.TemplateResponse(request, "decisions.html", {
        "matrices": rows,
    })


@app.post("/decide/new", dependencies=[Depends(require_login)])
def decision_new(name: str = Form(...)):
    import json as _json
    with get_conn() as c:
        cur = c.execute(
            "INSERT INTO decision_matrices (name, data_json) VALUES (?, ?)",
            (name.strip()[:100] or "Untitled Decision", _json.dumps(_default_matrix_data()))
        )
        mid = cur.lastrowid
    return RedirectResponse(f"/decide/{mid}", status_code=303)


@app.get("/decide/{mid}", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def decision_view(request: Request, mid: int):
    import json as _json
    with get_conn() as c:
        row = c.execute(
            "SELECT * FROM decision_matrices WHERE id = ?", (mid,)
        ).fetchone()
    if not row:
        raise HTTPException(404)
    data = _json.loads(row["data_json"] or "{}")
    return templates.TemplateResponse(request, "decision.html", {
        "matrix": row,
        "data": data,
        "results": _matrix_results(data),
    })


@app.post("/decide/{mid}/save", dependencies=[Depends(require_login)])
async def decision_save(mid: int, request: Request):
    """Save the full matrix state from the form. Form fields use a structured
    naming scheme:
      name_<name>
      option_name_<oi>, option_notes_<oi>
      criterion_name_<ci>, criterion_weight_<ci>
      score_<oi>_<ci>
    """
    import json as _json
    form = await request.form()
    matrix_name = (form.get("name") or "Untitled").strip()[:100]

    # Collect options
    options = []
    oi = 0
    while True:
        oname = form.get(f"option_name_{oi}")
        if oname is None:
            break
        if oname.strip():
            options.append({
                "name": oname.strip()[:100],
                "notes": (form.get(f"option_notes_{oi}") or "").strip()[:300],
            })
        oi += 1

    # Collect criteria
    criteria = []
    ci = 0
    while True:
        cname = form.get(f"criterion_name_{ci}")
        if cname is None:
            break
        if cname.strip():
            try:
                weight = int(form.get(f"criterion_weight_{ci}") or 5)
            except ValueError:
                weight = 5
            criteria.append({
                "name": cname.strip()[:60],
                "weight": max(1, min(10, weight)),
            })
        ci += 1

    # Collect scores keyed by ORIGINAL form indices but re-mapped to final indices.
    # We assume the form's option/criterion indices match what we just collected
    # if no rows were skipped. Simplest path: rebuild scores using positional order.
    scores = {}
    for new_oi, opt in enumerate(options):
        opt_scores = {}
        for new_ci, cr in enumerate(criteria):
            raw = form.get(f"score_{new_oi}_{new_ci}")
            try:
                s = int(raw) if raw else 0
            except ValueError:
                s = 0
            opt_scores[str(new_ci)] = max(0, min(10, s))
        scores[str(new_oi)] = opt_scores

    data = {"options": options, "criteria": criteria, "scores": scores}
    with get_conn() as c:
        c.execute(
            "UPDATE decision_matrices SET name = ?, data_json = ?, "
            "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (matrix_name, _json.dumps(data), mid)
        )
    return RedirectResponse(f"/decide/{mid}", status_code=303)


@app.post("/decide/{mid}/add-option", dependencies=[Depends(require_login)])
def decision_add_option(mid: int):
    import json as _json
    with get_conn() as c:
        row = c.execute("SELECT data_json FROM decision_matrices WHERE id = ?", (mid,)).fetchone()
        if not row:
            raise HTTPException(404)
        data = _json.loads(row["data_json"] or "{}")
        data.setdefault("options", []).append({"name": f"Option {len(data['options'])+1}", "notes": ""})
        c.execute(
            "UPDATE decision_matrices SET data_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (_json.dumps(data), mid)
        )
    return RedirectResponse(f"/decide/{mid}", status_code=303)


@app.post("/decide/{mid}/add-criterion", dependencies=[Depends(require_login)])
def decision_add_criterion(mid: int):
    import json as _json
    with get_conn() as c:
        row = c.execute("SELECT data_json FROM decision_matrices WHERE id = ?", (mid,)).fetchone()
        if not row:
            raise HTTPException(404)
        data = _json.loads(row["data_json"] or "{}")
        data.setdefault("criteria", []).append({"name": "New criterion", "weight": 5})
        c.execute(
            "UPDATE decision_matrices SET data_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (_json.dumps(data), mid)
        )
    return RedirectResponse(f"/decide/{mid}", status_code=303)


@app.post("/decide/{mid}/delete", dependencies=[Depends(require_login)])
def decision_delete(mid: int):
    with get_conn() as c:
        c.execute("DELETE FROM decision_matrices WHERE id = ?", (mid,))
    return RedirectResponse("/decide", status_code=303)


# ── Company intel (DoD contracts + funding) ──────────────────────────

@app.get("/intel", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def intel_page(request: Request):
    from .intel import format_money
    import json as _json
    with get_conn() as c:
        rows = c.execute("""
            SELECT co.id, co.name, co.funding_note, co.funding_url, co.enabled,
                   co.dossier, co.dossier_at,
                   COUNT(CASE WHEN j.status = 'active' AND j.hidden = 0 THEN 1 END) AS active_jobs,
                   d.total_amount, d.num_awards, d.top_awards_json, d.fetched_at
            FROM companies co
            LEFT JOIN jobs j ON j.company_id = co.id
            LEFT JOIN dod_contracts d ON d.company_name = co.name
            GROUP BY co.id
            ORDER BY COALESCE(d.total_amount, 0) DESC, co.name
        """).fetchall()
    items = []
    grand_total = 0.0
    grand_awards = 0
    for r in rows:
        total = r["total_amount"] or 0.0
        n = r["num_awards"] or 0
        grand_total += total
        grand_awards += n
        items.append({
            "id": r["id"],
            "name": r["name"],
            "enabled": r["enabled"],
            "active_jobs": r["active_jobs"] or 0,
            "funding_note": r["funding_note"] or "",
            "funding_url": r["funding_url"] or "",
            "dod_total": total,
            "dod_total_pretty": format_money(total) if total else "—",
            "dod_awards": n,
            "top_awards": _json.loads(r["top_awards_json"] or "[]") if r["top_awards_json"] else [],
            "fetched_at": r["fetched_at"] or "",
            "dossier": r["dossier"] or "",
            "dossier_at": r["dossier_at"] or "",
        })
    return templates.TemplateResponse(request, "intel.html", {
        "items": items,
        "grand_total_pretty": format_money(grand_total) if grand_total else "—",
        "grand_awards": grand_awards,
    })


@app.post("/intel/refresh/{cid}", dependencies=[Depends(require_login)])
def intel_refresh_one(cid: int):
    from .intel import refresh_company_contracts
    with get_conn() as c:
        row = c.execute("SELECT name FROM companies WHERE id = ?", (cid,)).fetchone()
    if not row:
        raise HTTPException(404)
    try:
        refresh_company_contracts(row["name"])
    except Exception as exc:
        log.warning(f"DoD intel refresh failed for {row['name']}: {exc}")
        return RedirectResponse("/intel?err=refresh", status_code=303)
    return RedirectResponse("/intel?ok=refresh", status_code=303)


@app.post("/intel/refresh-all", dependencies=[Depends(require_login)])
def intel_refresh_all():
    """Refresh DoD contracts for every enabled company. Runs synchronously —
    may take 30-90s for a large list."""
    from .intel import refresh_company_contracts
    import time as _time
    with get_conn() as c:
        names = [r["name"] for r in c.execute(
            "SELECT name FROM companies WHERE enabled = 1 ORDER BY name"
        ).fetchall()]
    done = 0
    failed = 0
    for name in names:
        try:
            refresh_company_contracts(name)
            done += 1
        except Exception as exc:
            log.warning(f"DoD intel refresh failed for {name}: {exc}")
            failed += 1
        _time.sleep(0.3)  # be nice to USAspending.gov
    return RedirectResponse(
        f"/intel?ok=refreshed&done={done}&failed={failed}", status_code=303
    )


@app.post("/companies/{cid}/funding", dependencies=[Depends(require_login)])
def company_funding_update(cid: int, funding_note: str = Form(""),
                           funding_url: str = Form("")):
    with get_conn() as c:
        c.execute(
            "UPDATE companies SET funding_note = ?, funding_url = ? WHERE id = ?",
            (funding_note.strip()[:300], funding_url.strip()[:500], cid)
        )
    return RedirectResponse("/intel", status_code=303)


# ── Analytics ──────────────────────────────────────────────────────────

@app.get("/analytics", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def analytics_page(request: Request):
    with get_conn() as c:
        # Pipeline funnel counts
        pipeline_rows = c.execute("""
            SELECT app_status, COUNT(*) AS n FROM jobs
            WHERE status = 'active' AND hidden = 0 AND app_status != ''
            GROUP BY app_status
        """).fetchall()
        pipeline = {r["app_status"]: r["n"] for r in pipeline_rows}

        # Score distribution — bucket ai_score into 0-9, 10-19, … 90-100
        score_rows = c.execute("""
            SELECT (ai_score / 10) * 10 AS bucket, COUNT(*) AS n
            FROM jobs WHERE status = 'active' AND ai_score IS NOT NULL
            GROUP BY bucket ORDER BY bucket
        """).fetchall()
        score_map = {r["bucket"]: r["n"] for r in score_rows}

        # Active jobs by company (top 15 by count)
        company_rows = c.execute("""
            SELECT co.name, COUNT(j.id) AS n
            FROM jobs j JOIN companies co ON j.company_id = co.id
            WHERE j.status = 'active' AND j.hidden = 0
            GROUP BY co.id ORDER BY n DESC LIMIT 15
        """).fetchall()

        # New jobs per week — last 8 weeks
        week_rows = c.execute("""
            SELECT strftime('%Y-W%W', first_seen) AS wk, COUNT(*) AS n
            FROM jobs WHERE first_seen >= date('now', '-56 days')
            GROUP BY wk ORDER BY wk
        """).fetchall()

        # Why-you-passed breakdown (last 60d worth, all passed jobs with a reason)
        reason_rows = c.execute("""
            SELECT archive_reason AS reason, COUNT(*) AS n FROM jobs
            WHERE app_status = 'passed' AND archive_reason != ''
            GROUP BY archive_reason ORDER BY n DESC
        """).fetchall()

        # Summary stats
        totals = c.execute("""
            SELECT
              SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END)        AS active,
              SUM(CASE WHEN status = 'removed' THEN 1 ELSE 0 END)       AS removed,
              SUM(CASE WHEN ai_score IS NOT NULL AND status = 'active'
                       THEN 1 ELSE 0 END)                               AS scored,
              AVG(CASE WHEN ai_score IS NOT NULL AND status = 'active'
                       THEN ai_score END)                               AS avg_score,
              SUM(CASE WHEN salary_max IS NOT NULL AND status = 'active'
                       THEN 1 ELSE 0 END)                               AS with_salary
            FROM jobs
        """).fetchone()

    # Build JSON payloads for Chart.js
    pipeline_order = ["interested", "applied", "screening", "interviewing", "offer", "passed", "rejected"]
    pipeline_colors = {
        "interested": "#94a3b8",
        "applied":    "#3b82f6",
        "screening":  "#6366f1",
        "interviewing": "#a855f7",
        "offer":      "#10b981",
        "passed":     "#64748b",
        "rejected":   "#f43f5e",
    }

    score_labels  = [f"{b}–{b + 9}" for b in range(0, 100, 10)]
    score_data    = [score_map.get(b, 0) for b in range(0, 100, 10)]

    _reason_labels_map = {v: label for v, label in _ARCHIVE_REASONS if v}

    # Conversion funnel — every application ever made, including ones whose
    # posting has since been removed (those outcomes still count).
    with get_conn() as c:
        app_rows = [dict(r) for r in c.execute("""
            SELECT app_status, app_channel, ai_score, applied_at, screen_at,
                   interview_at, offer_at, rejected_at
            FROM jobs
            WHERE app_status IN ('applied','screening','interviewing','offer','rejected')
               OR (app_status = 'passed' AND applied_at IS NOT NULL)
        """).fetchall()]
    channel_labels = {v: label for v, label in funnel.CHANNELS if v}
    by_channel = funnel.funnel_by(app_rows, lambda r: r["app_channel"] or "")
    by_band = funnel.funnel_by(app_rows, lambda r: funnel.score_band(r["ai_score"]))

    def _funnel_rows(groups, order, labels=None):
        rows = []
        for key in order:
            counts = groups.get(key)
            if not counts:
                continue
            n = counts["applied"]
            rows.append({
                "label": (labels or {}).get(key, key) or "Channel not set",
                **counts,
                "screen_rate": round(100 * counts["screen"] / n) if n else 0,
            })
        return rows

    return templates.TemplateResponse(request, "analytics.html", {
        "funnel_channels": _funnel_rows(by_channel, ["referral", "skillbridge", "cold", ""], channel_labels),
        "funnel_bands": _funnel_rows(by_band, ["80+", "65–79", "50–64", "<50", "unscored"]),
        "funnel_ready": funnel.readiness(app_rows),
        "pipeline_labels_json":  json.dumps([s.capitalize() for s in pipeline_order]),
        "pipeline_data_json":    json.dumps([pipeline.get(s, 0) for s in pipeline_order]),
        "pipeline_colors_json":  json.dumps([pipeline_colors[s] for s in pipeline_order]),
        "score_labels_json":     json.dumps(score_labels),
        "score_data_json":       json.dumps(score_data),
        "company_labels_json":   json.dumps([r["name"] for r in company_rows]),
        "company_data_json":     json.dumps([r["n"] for r in company_rows]),
        "week_labels_json":      json.dumps([r["wk"] for r in week_rows]),
        "week_data_json":        json.dumps([r["n"] for r in week_rows]),
        "reason_labels_json":    json.dumps([_reason_labels_map.get(r["reason"], r["reason"]) for r in reason_rows]),
        "reason_data_json":      json.dumps([r["n"] for r in reason_rows]),
        "total_active":    totals["active"] or 0,
        "total_removed":   totals["removed"] or 0,
        "total_scored":    totals["scored"] or 0,
        "avg_score":       round(totals["avg_score"] or 0, 1),
        "with_salary":     totals["with_salary"] or 0,
    })


# ── Run history ────────────────────────────────────────────────────────

@app.get("/runs", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def runs_page(request: Request):
    with get_conn() as c:
        rows = c.execute("""
            SELECT id, started_at, finished_at, jobs_total, jobs_new, jobs_removed,
                   email_sent, error
            FROM runs
            ORDER BY id DESC
            LIMIT 100
        """).fetchall()

    runs = []
    for r in rows:
        started = r["started_at"]
        finished = r["finished_at"]
        duration = ""
        if started and finished:
            try:
                # SQLite stores as "YYYY-MM-DD HH:MM:SS"
                s = datetime.fromisoformat(started.replace(" ", "T"))
                f = datetime.fromisoformat(finished.replace(" ", "T"))
                secs = int((f - s).total_seconds())
                if secs < 60:
                    duration = f"{secs}s"
                else:
                    duration = f"{secs // 60}m {secs % 60}s"
            except Exception:
                duration = ""
        runs.append({
            "id": r["id"],
            "started_at": started,
            "finished_at": finished,
            "duration": duration,
            "jobs_total": r["jobs_total"],
            "jobs_new": r["jobs_new"],
            "jobs_removed": r["jobs_removed"],
            "email_sent": bool(r["email_sent"]),
            "error": r["error"] or "",
            "is_running": started and not finished,
        })
    return templates.TemplateResponse(request, "runs.html", {"runs": runs})


# ── Settings ───────────────────────────────────────────────────────────

@app.get("/settings", response_class=HTMLResponse, dependencies=[Depends(require_login)])
def settings_page(request: Request):
    return templates.TemplateResponse(request, "settings.html", {
        "email_sender": get_setting("email_sender", ""),
        "email_recipient": get_setting("email_recipient", ""),
        "email_enabled": get_setting("email_enabled", "1") == "1",
        "schedule_hour": int(get_setting("schedule_hour", "7")),
        "schedule_minute": int(get_setting("schedule_minute", "0")),
        "resume_filename": get_setting("resume_filename", ""),
        "resume_chars": len(get_setting("resume_text", "") or ""),
        "linkedin_filename": get_setting("linkedin_filename", ""),
        "linkedin_chars": len(get_setting("linkedin_text", "") or ""),
        "ai_key_set": ai_configured(),
        "ai_scope": get_setting("ai_scope", "all"),
        "eas_date": get_setting("eas_date", ""),
        "weekly_app_goal": int(get_setting("weekly_app_goal", "10") or 10),
        "candidate_background": get_setting("candidate_background", ""),
        "target_field": get_setting("target_field", ""),
    })


@app.post("/settings/resume", dependencies=[Depends(require_login)])
async def settings_resume(resume: UploadFile = File(...)):
    """Upload a resume PDF; extract its text for AI job-match analysis."""
    from .ai_analyzer import extract_pdf_text

    data = await resume.read()
    if not data:
        return RedirectResponse("/settings?err=resume_empty", status_code=303)
    try:
        text = extract_pdf_text(data)
    except Exception as exc:
        log.warning(f"Resume PDF parse failed: {exc}")
        return RedirectResponse("/settings?err=resume_parse", status_code=303)
    if len(text.strip()) < 100:
        # Almost certainly a scanned/image PDF with no extractable text.
        return RedirectResponse("/settings?err=resume_short", status_code=303)

    set_setting("resume_text", text)
    set_setting("resume_filename", resume.filename or "resume.pdf")
    # Resume changed — invalidate every existing analysis, then immediately
    # re-score all jobs against the new resume (progress bar on the settings page).
    with get_conn() as c:
        c.execute("UPDATE jobs SET ai_score = NULL, ai_summary = ''")
    threading.Thread(target=_run_rescore_bg, daemon=True).start()
    return RedirectResponse("/settings?ok=resume", status_code=303)


@app.post("/settings/linkedin", dependencies=[Depends(require_login)])
async def settings_linkedin(linkedin: UploadFile = File(...)):
    """Upload a LinkedIn profile PDF (Profile -> More -> Save to PDF)."""
    from .ai_analyzer import extract_pdf_text

    data = await linkedin.read()
    if not data:
        return RedirectResponse("/settings?err=linkedin_empty", status_code=303)
    try:
        text = extract_pdf_text(data)
    except Exception as exc:
        log.warning(f"LinkedIn PDF parse failed: {exc}")
        return RedirectResponse("/settings?err=linkedin_parse", status_code=303)
    if len(text.strip()) < 100:
        return RedirectResponse("/settings?err=linkedin_short", status_code=303)

    set_setting("linkedin_text", text)
    set_setting("linkedin_filename", linkedin.filename or "linkedin.pdf")
    # Profile changed — invalidate existing analyses, then re-score immediately.
    with get_conn() as c:
        c.execute("UPDATE jobs SET ai_score = NULL, ai_summary = ''")
    threading.Thread(target=_run_rescore_bg, daemon=True).start()
    return RedirectResponse("/settings?ok=linkedin", status_code=303)


@app.post("/settings/email", dependencies=[Depends(require_login)])
def settings_email(sender: str = Form(""), recipient: str = Form(""),
                   app_password: str = Form(""), enabled: str = Form("")):
    set_setting("email_sender", sender.strip())
    set_setting("email_recipient", recipient.strip())
    if app_password.strip():
        set_setting("email_app_password", app_password.strip())
    set_setting("email_enabled", "1" if enabled else "0")
    return RedirectResponse("/settings", status_code=303)


@app.post("/settings/password", dependencies=[Depends(require_login)])
def settings_password(new_password: str = Form(...)):
    if len(new_password) < 6:
        return RedirectResponse("/settings?err=short", status_code=303)
    set_setting("admin_password_hash", hash_password(new_password))
    return RedirectResponse("/settings?ok=1", status_code=303)


@app.post("/settings/schedule", dependencies=[Depends(require_login)])
def settings_schedule(hour: int = Form(...), minute: int = Form(...)):
    if not (0 <= hour <= 23) or not (0 <= minute <= 59):
        return RedirectResponse("/settings?err=bad_time", status_code=303)
    set_setting("schedule_hour", str(hour))
    set_setting("schedule_minute", str(minute))
    try:
        _reschedule_daily(hour, minute)
    except Exception as exc:
        log.warning(f"Reschedule failed: {exc}")
        return RedirectResponse("/settings?err=reschedule", status_code=303)
    return RedirectResponse("/settings?ok=1", status_code=303)


@app.post("/settings/ai-scope", dependencies=[Depends(require_login)])
def settings_ai_scope(scope: str = Form(...)):
    """Set whether AI analysis runs on new jobs only or all unscored jobs."""
    if scope not in ("new_only", "all"):
        return RedirectResponse("/settings?err=bad_scope", status_code=303)
    set_setting("ai_scope", scope)
    return RedirectResponse("/settings?ok=ai_scope", status_code=303)


@app.post("/settings/persona", dependencies=[Depends(require_login)])
def settings_persona(candidate_background: str = Form(""), target_field: str = Form("")):
    """Set the candidate persona (background + target field) that drives every AI
    prompt. Leaving a field blank falls back to this instance's built-in default,
    so the same codebase can serve a different user via a second deployment."""
    set_setting("candidate_background", candidate_background.strip()[:600])
    set_setting("target_field", target_field.strip()[:200])
    return RedirectResponse("/settings?ok=persona", status_code=303)


@app.post("/settings/reanalyze-all", dependencies=[Depends(require_login)])
def settings_reanalyze_all():
    """Clear all AI scores AND immediately start background re-analysis.
    Useful after a prompt/schema change like adding growth signals."""
    # Clear all scores for active jobs, then re-score with a live progress bar.
    with get_conn() as c:
        c.execute(
            "UPDATE jobs SET ai_score = NULL, ai_summary = '', "
            "growth_score = 0, growth_signals = '' WHERE status = 'active'"
        )
    threading.Thread(target=_run_rescore_bg, daemon=True).start()
    return RedirectResponse("/settings?ok=reanalyze", status_code=303)


@app.get("/settings/rescore-status", response_class=HTMLResponse,
         dependencies=[Depends(require_login)])
def rescore_status():
    """HTMX-polling fragment: live progress bar for the AI re-scoring action.
    Polls itself every 2s while running; renders empty (and stops polling) when
    idle, and a one-time success banner when done."""
    s = _analysis_status
    if s["status"] == "running":
        total = s["total"] or 0
        done = s["done"] or 0
        pct = int(100 * done / total) if total else 0
        label = (s["label"] or "").strip()
        return HTMLResponse(
            '<div id="rescore-status" hx-get="/settings/rescore-status" '
            'hx-trigger="every 2s" hx-swap="outerHTML" '
            'class="mt-3 p-3 rounded-lg border border-blue-200 bg-blue-50">'
            '<div class="flex items-center justify-between text-sm text-blue-800 mb-1.5">'
            f'<span class="font-medium">Re-scoring jobs against your resume…</span>'
            f'<span>{done}/{total} ({pct}%)</span></div>'
            '<div class="h-2 bg-blue-100 rounded-full overflow-hidden">'
            f'<div class="h-full bg-blue-600 transition-all duration-500" style="width:{pct}%"></div></div>'
            + (f'<div class="text-xs text-blue-600 mt-1.5 truncate">{label}</div>' if label else '')
            + '</div>'
        )
    elif s["status"] == "done":
        # Show success once, then flip to idle so it clears on the next poll/load.
        _analysis_status["status"] = "idle"
        return HTMLResponse(
            '<div id="rescore-status" class="mt-3 p-3 rounded-lg border border-emerald-200 '
            'bg-emerald-50 text-sm text-emerald-800 font-medium">'
            f'✓ Re-scored {s["total"]} job(s) against your latest resume.</div>'
        )
    elif s["status"] == "error":
        _analysis_status["status"] = "idle"
        return HTMLResponse(
            '<div id="rescore-status" class="mt-3 p-3 rounded-lg border border-rose-200 '
            f'bg-rose-50 text-sm text-rose-700">Re-scoring error: {s["label"]}</div>'
        )
    # idle — render nothing and stop polling
    return HTMLResponse('<div id="rescore-status"></div>')


@app.post("/settings/transition", dependencies=[Depends(require_login)])
def settings_transition(eas_date: str = Form(""), weekly_app_goal: int = Form(10)):
    """Save EAS/separation date and weekly application goal."""
    eas_date = (eas_date or "").strip()
    # Validate YYYY-MM-DD if provided; empty means "not set"
    if eas_date:
        try:
            datetime.strptime(eas_date, "%Y-%m-%d")
        except ValueError:
            return RedirectResponse("/settings?err=bad_eas", status_code=303)
    weekly_app_goal = max(0, min(200, int(weekly_app_goal or 0)))
    set_setting("eas_date", eas_date)
    set_setting("weekly_app_goal", str(weekly_app_goal))
    return RedirectResponse("/settings?ok=transition", status_code=303)
