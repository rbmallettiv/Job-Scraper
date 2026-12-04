"""SQLite schema and connection helpers."""
import os
import sqlite3
from contextlib import contextmanager

import logging
log = logging.getLogger("db")

DB_PATH = os.environ.get("JOBS_DB_PATH", "data/jobs.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    url TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    ignore_location_filter INTEGER NOT NULL DEFAULT 0,
    notes TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS keywords (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_name TEXT NOT NULL,
    term TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    UNIQUE(group_name, term)
);

CREATE TABLE IF NOT EXISTS exclusions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,   -- 'title' or 'seniority'
    term TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    UNIQUE(category, term)
);

CREATE TABLE IF NOT EXISTS locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    term TEXT NOT NULL UNIQUE,
    region TEXT DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,         -- platform_jobid
    company_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    url TEXT DEFAULT '',
    location TEXT DEFAULT '',
    description TEXT DEFAULT '',
    is_cleared INTEGER NOT NULL DEFAULT 0,
    degree TEXT DEFAULT '',       -- 'engineering' | 'non-engineering' | ''
    first_seen TEXT DEFAULT CURRENT_TIMESTAMP,
    last_seen TEXT DEFAULT CURRENT_TIMESTAMP,
    status TEXT NOT NULL DEFAULT 'active',  -- 'active' | 'removed'
    starred INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (company_id) REFERENCES companies(id)
);

CREATE INDEX IF NOT EXISTS idx_jobs_company ON jobs(company_id);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT,
    jobs_total INTEGER DEFAULT 0,
    jobs_new INTEGER DEFAULT 0,
    jobs_removed INTEGER DEFAULT 0,
    email_sent INTEGER DEFAULT 0,
    error TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS desc_cache (
    cache_key TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    cached_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS filter_presets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    query_string TEXT NOT NULL DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS star_stories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    situation TEXT NOT NULL DEFAULT '',
    task TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL DEFAULT '',
    result TEXT NOT NULL DEFAULT '',
    competencies TEXT NOT NULL DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS recruiters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    company TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    linkedin_url TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    last_contacted TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS dod_contracts (
    company_name TEXT PRIMARY KEY,
    total_amount REAL NOT NULL DEFAULT 0,
    num_awards INTEGER NOT NULL DEFAULT 0,
    top_awards_json TEXT NOT NULL DEFAULT '[]',
    fetched_at TEXT
);

CREATE TABLE IF NOT EXISTS decision_matrices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- Per-company, per-run scrape health record. raw_count = jobs the board
-- returned BEFORE filtering (0 = source problem), matched_count = after
-- filters. error is the exception text when the scrape itself failed.
CREATE TABLE IF NOT EXISTS company_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    company_id INTEGER NOT NULL,
    raw_count INTEGER NOT NULL DEFAULT 0,
    matched_count INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_company_runs_co ON company_runs(company_id, id);
"""


def init_db():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    with get_conn() as conn:
        conn.executescript(SCHEMA)
    # Migrations — safe to re-run; ALTER TABLE is skipped if column already exists
    with get_conn() as conn:
        existing = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        if "is_new" not in existing:
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN is_new INTEGER NOT NULL DEFAULT 0"
            )
            log.info("Migration: added jobs.is_new column")
        # AI resume-match analysis: ai_score is NULL until a job has been
        # analyzed; cleared back to NULL whenever the resume changes.
        if "ai_score" not in existing:
            conn.execute("ALTER TABLE jobs ADD COLUMN ai_score INTEGER")
            log.info("Migration: added jobs.ai_score column")
        if "ai_summary" not in existing:
            conn.execute("ALTER TABLE jobs ADD COLUMN ai_summary TEXT DEFAULT ''")
            log.info("Migration: added jobs.ai_summary column")
        if "app_status" not in existing:
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN app_status TEXT NOT NULL DEFAULT ''"
            )
            log.info("Migration: added jobs.app_status column")
        if "applied_at" not in existing:
            conn.execute("ALTER TABLE jobs ADD COLUMN applied_at TEXT")
            log.info("Migration: added jobs.applied_at column")
        if "notes" not in existing:
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN notes TEXT NOT NULL DEFAULT ''"
            )
            log.info("Migration: added jobs.notes column")
        if "salary_min" not in existing:
            conn.execute("ALTER TABLE jobs ADD COLUMN salary_min INTEGER")
            log.info("Migration: added jobs.salary_min column")
        if "salary_max" not in existing:
            conn.execute("ALTER TABLE jobs ADD COLUMN salary_max INTEGER")
            log.info("Migration: added jobs.salary_max column")
        if "pitch" not in existing:
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN pitch TEXT NOT NULL DEFAULT ''"
            )
            log.info("Migration: added jobs.pitch column")
        if "interview_prep" not in existing:
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN interview_prep TEXT NOT NULL DEFAULT ''"
            )
            log.info("Migration: added jobs.interview_prep column")
        if "manual" not in existing:
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN manual INTEGER NOT NULL DEFAULT 0"
            )
            log.info("Migration: added jobs.manual column")
        if "archive_reason" not in existing:
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN archive_reason TEXT NOT NULL DEFAULT ''"
            )
            log.info("Migration: added jobs.archive_reason column")
        if "growth_score" not in existing:
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN growth_score INTEGER NOT NULL DEFAULT 0"
            )
            log.info("Migration: added jobs.growth_score column")
        if "growth_signals" not in existing:
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN growth_signals TEXT NOT NULL DEFAULT ''"
            )
            log.info("Migration: added jobs.growth_signals column")
        # Per-job application drafts + AI critique (the "Tailor" widget): the
        # user pastes a draft resume + cover letter tailored to THIS job and
        # gets it analyzed against the posting.
        if "draft_resume" not in existing:
            conn.execute("ALTER TABLE jobs ADD COLUMN draft_resume TEXT NOT NULL DEFAULT ''")
            log.info("Migration: added jobs.draft_resume column")
        if "draft_cover" not in existing:
            conn.execute("ALTER TABLE jobs ADD COLUMN draft_cover TEXT NOT NULL DEFAULT ''")
            log.info("Migration: added jobs.draft_cover column")
        if "tailor_feedback" not in existing:
            conn.execute("ALTER TABLE jobs ADD COLUMN tailor_feedback TEXT NOT NULL DEFAULT ''")
            log.info("Migration: added jobs.tailor_feedback column")
        if "miss_count" not in existing:
            # Consecutive scrapes where an active job was absent from the board
            # output. Keyword-searched platforms (Workday/Phenom/BrassRing) only
            # return a subset per run, so a job is marked removed only after
            # several consecutive misses — not on the first flaky run.
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN miss_count INTEGER NOT NULL DEFAULT 0"
            )
            log.info("Migration: added jobs.miss_count column")
        # Funnel tracking: how the application was made and when each stage was
        # first reached (applied_at already exists).
        for col, ddl in (("app_channel", "TEXT NOT NULL DEFAULT ''"), ("screen_at", "TEXT"),
                         ("interview_at", "TEXT"), ("offer_at", "TEXT"), ("rejected_at", "TEXT")):
            if col not in existing:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} {ddl}")
                log.info(f"Migration: added jobs.{col} column")
        if "auto_cut" not in existing:
            # 1 when the job was hidden automatically for a low AI score (not by
            # the user), so a later re-score above the cutoff can restore it.
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN auto_cut INTEGER NOT NULL DEFAULT 0"
            )
            log.info("Migration: added jobs.auto_cut column")
        # Eligibility against the posting's stated minimums (separate from the
        # fit score): verdict meets / stretch / out_of_reach, the years asked
        # and credited, and the required items, as JSON lists.
        for col, ddl in (("elig_verdict", "TEXT NOT NULL DEFAULT ''"), ("elig_required_years", "INTEGER"),
                         ("elig_candidate_years", "INTEGER"), ("elig_requirements", "TEXT NOT NULL DEFAULT '[]'"),
                         ("elig_gaps", "TEXT NOT NULL DEFAULT '[]'"), ("elig_note", "TEXT NOT NULL DEFAULT ''"),
                         ("elig_soft_gaps", "TEXT NOT NULL DEFAULT '[]'")):
            if col not in existing:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} {ddl}")
                log.info(f"Migration: added jobs.{col} column")
        # Funding fields on companies (manual entry)
        existing_co = {row[1] for row in conn.execute("PRAGMA table_info(companies)").fetchall()}
        if "funding_note" not in existing_co:
            conn.execute(
                "ALTER TABLE companies ADD COLUMN funding_note TEXT NOT NULL DEFAULT ''"
            )
            log.info("Migration: added companies.funding_note column")
        if "funding_url" not in existing_co:
            conn.execute(
                "ALTER TABLE companies ADD COLUMN funding_url TEXT NOT NULL DEFAULT ''"
            )
            log.info("Migration: added companies.funding_url column")
        if "dossier" not in existing_co:
            conn.execute(
                "ALTER TABLE companies ADD COLUMN dossier TEXT NOT NULL DEFAULT ''"
            )
            log.info("Migration: added companies.dossier column")
        if "dossier_at" not in existing_co:
            conn.execute(
                "ALTER TABLE companies ADD COLUMN dossier_at TEXT"
            )
            log.info("Migration: added companies.dossier_at column")
        if "funding_stage" not in existing_co:
            conn.execute(
                "ALTER TABLE companies ADD COLUMN funding_stage TEXT NOT NULL DEFAULT ''"
            )
            log.info("Migration: added companies.funding_stage column")
        if "revenue_band" not in existing_co:
            conn.execute(
                "ALTER TABLE companies ADD COLUMN revenue_band TEXT NOT NULL DEFAULT ''"
            )
            log.info("Migration: added companies.revenue_band column")
        if "revenue_source" not in existing_co:
            # Where the user got the revenue data (e.g. "Recruiter call, 2026-06-15"
            # or "TechCrunch article"). Helps later when data goes stale.
            conn.execute(
                "ALTER TABLE companies ADD COLUMN revenue_source TEXT NOT NULL DEFAULT ''"
            )
            log.info("Migration: added companies.revenue_source column")
        if "pitch_style" not in existing_co:
            # Per-company tone/format guidance for the pitch generator.
            # Free-text. Examples: "Direct operator-voice, anti-corporate
            # language, 150-200 words, reference Lattice/ALTIUS".
            conn.execute(
                "ALTER TABLE companies ADD COLUMN pitch_style TEXT NOT NULL DEFAULT ''"
            )
            log.info("Migration: added companies.pitch_style column")
        if "category" not in existing_co:
            # 'defense-tech' (startups/scale-ups, the default view) vs 'prime'
            # (traditional defense primes — Lockheed, Northrop, etc.). Drives the
            # separate Primes tab and keeps primes out of the startup dashboard
            # and the daily email digest.
            conn.execute(
                "ALTER TABLE companies ADD COLUMN category TEXT NOT NULL DEFAULT 'defense-tech'"
            )
            log.info("Migration: added companies.category column")
        if "extra_keywords" not in existing_co:
            # Per-company title keywords, comma-separated, added on top of the
            # global include list (e.g. "growth, mission success" for Rune).
            conn.execute(
                "ALTER TABLE companies ADD COLUMN extra_keywords TEXT NOT NULL DEFAULT ''"
            )
            log.info("Migration: added companies.extra_keywords column")
        if "ignore_keyword_filter" not in existing_co:
            conn.execute(
                "ALTER TABLE companies ADD COLUMN ignore_keyword_filter INTEGER NOT NULL DEFAULT 0"
            )
            log.info("Migration: added companies.ignore_keyword_filter column")
        # Company-health rating (Strong / Stable / Watch / Weak) and the one-line
        # reason behind it, shown on the redesigned dashboard's Companies view.
        for col in ("health", "health_note"):
            if col not in existing_co:
                conn.execute(f"ALTER TABLE companies ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
                log.info(f"Migration: added companies.{col} column")

        # ── Bulletproof guard against duplicate company boards ──────────────
        # The recurring "Anduril shows all-new every day" bug came from two
        # ENABLED company rows pointing at the same careers board: each scrape
        # flips the shared jobs' is_new flag back on. A normalized-URL unique
        # index makes it impossible for ANY code path (manual add, recommended
        # add, bookmarklet) to create a second row on the same board.
        try:
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_companies_url_norm "
                "ON companies(LOWER(RTRIM(TRIM(url), '/')))"
            )
        except Exception as exc:
            # Pre-existing duplicates would make this fail — log and continue so
            # startup never crashes. Dedupe, then it takes on the next boot.
            log.warning(f"Migration: companies URL unique index skipped — {exc}")

        # ── One-time: namespace keyword-searched platform job IDs ────────────
        # Workday/Phenom/BrassRing job ids are only unique per board, but
        # jobs.id was "{platform}_{id}" — two companies on the same platform
        # could collide and silently clobber each other's rows. New format is
        # "{platform}_{ns}_{id}" (ns = tenant / domain label / board ids).
        # MUST match the _ns emitted by the scraper adapters.
        done = conn.execute(
            "SELECT value FROM settings WHERE key = 'id_ns_migrated'").fetchone()
        if not done:
            from urllib.parse import urlparse, parse_qs
            for co in conn.execute("SELECT id, url FROM companies").fetchall():
                cid, url = co[0], (co[1] or "")
                host = urlparse(url).netloc
                plat = ns = None
                if "myworkdayjobs.com" in host:
                    plat, ns = "workday", host.split(".")[0]
                elif any(h in url for h in ("lockheedmartinjobs.com", "jobs.boeing.com",
                                            "careers.l3harris.com", "phenompeople.com")):
                    parts = host.split(".")
                    plat, ns = "phenom", (parts[-2] if len(parts) >= 2 else host)
                elif "brassring.com" in host:
                    q = parse_qs(urlparse(url).query)
                    p_ = (q.get("partnerid") or q.get("partnerId") or [""])[0]
                    s_ = (q.get("siteid") or q.get("siteId") or [""])[0]
                    if p_ and s_:
                        plat, ns = "brassring", f"{p_}-{s_}"
                if not (plat and ns):
                    continue
                pref, npref = f"{plat}_", f"{plat}_{ns}_"
                try:
                    conn.execute(
                        "UPDATE jobs SET id = ? || substr(id, ?) "
                        "WHERE company_id = ? AND id LIKE ? AND id NOT LIKE ?",
                        (npref, len(pref) + 1, cid, pref + "%", npref + "%"))
                except Exception as exc:
                    log.warning(f"Migration: id namespace failed for company {cid}: {exc}")
            conn.execute("INSERT OR REPLACE INTO settings (key, value) "
                         "VALUES ('id_ns_migrated', '1')")
            log.info("Migration: namespaced workday/phenom/brassring job ids")


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# ── settings helpers ───────────────────────────────────────────────────

def get_setting(key, default=None):
    with get_conn() as c:
        row = c.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key, value):
    with get_conn() as c:
        c.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                  "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, str(value)))
