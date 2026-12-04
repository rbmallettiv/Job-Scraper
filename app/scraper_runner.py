"""Bridges the existing scraper.py with the SQLite-backed data model."""
import sys
import os
import time
import re

# Add parent dir so we can import scraper.py
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scraper import detect_platform, fetch_description, scrape_company
from notifier import send_email, new_only
from .database import get_conn, get_setting

import logging
log = logging.getLogger("runner")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname).1s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)


def _parse_salary_range(text):
    """Extract salary_min / salary_max integers from job description text.

    Handles: $120K–$160K, $120,000 - $160,000, $120k to $160k, $130K (single).
    Returns (None, None) if no salary is detected.
    """
    if not text:
        return None, None
    # Strip commas so $120,000 → $120000
    cleaned = text.lower().replace(",", "")
    # Range: $120k - $160k  |  $120000 - $160000  |  $120k to $160k
    range_pat = re.compile(
        r'\$\s*(\d+(?:\.\d+)?)\s*(k)?\s*(?:/yr\b|/year\b|/hour\b|/hr\b)?\s*'
        r'(?:–|—|-|to)\s*'
        r'\$?\s*(\d+(?:\.\d+)?)\s*(k)?',
        re.IGNORECASE,
    )
    m = range_pat.search(cleaned)
    if m:
        lo = float(m.group(1)) * (1000 if m.group(2) else 1)
        hi = float(m.group(3)) * (1000 if m.group(4) else 1)
        if not m.group(2) and lo < 1000:
            lo *= 1000
        if not m.group(4) and hi < 1000:
            hi *= 1000
        lo, hi = int(lo), int(hi)
        if 20_000 <= lo <= 700_000 and 20_000 <= hi <= 700_000 and lo <= hi:
            return lo, hi
    # Single value: $130k
    single_pat = re.compile(r'\$\s*(\d+(?:\.\d+)?)\s*(k)\b', re.IGNORECASE)
    m = single_pat.search(cleaned)
    if m:
        val = int(float(m.group(1)) * 1000)
        if 20_000 <= val <= 700_000:
            return val, val
    return None, None


CLEARANCE_TERMS = [
    "security clearance", "active clearance", "active secret", "active top secret",
    "secret clearance", "top secret", "ts/sci", "ts sci", "ts-sci",
    "clearance required", "clearance is required",
    "ability to obtain a clearance", "ability to obtain a security clearance",
    "ability to obtain and maintain", "must hold a clearance", "must hold an active",
    "public trust clearance", "dod clearance",
]

ENG_DEGREE_TERMS = [
    "engineering degree", "degree in engineering",
    "computer science", "electrical engineering", "mechanical engineering",
    "aerospace engineering", "software engineering", "systems engineering",
    "computer engineering", "bs in engineering", "b.s. in engineering",
    "stem degree", "technical degree", "engineering or related", "cs or related",
]


def load_config_from_db():
    with get_conn() as c:
        companies = [dict(r) for r in c.execute(
            "SELECT id, name, url, enabled, ignore_location_filter, category, "
            "extra_keywords, ignore_keyword_filter "
            "FROM companies WHERE enabled = 1"
        ).fetchall()]

        keywords = [r["term"] for r in c.execute(
            "SELECT term FROM keywords WHERE group_name = 'include' AND enabled = 1"
        ).fetchall()]

        exclude_titles = [r["term"] for r in c.execute(
            "SELECT term FROM exclusions WHERE category = 'title' AND enabled = 1"
        ).fetchall()]

        exclude_seniority = [r["term"] for r in c.execute(
            "SELECT term FROM exclusions WHERE category = 'seniority' AND enabled = 1"
        ).fetchall()]

        locations = [r["term"] for r in c.execute(
            "SELECT term FROM locations WHERE enabled = 1"
        ).fetchall()]

    return {
        "companies": companies,
        "keywords": keywords,
        "exclude_titles": exclude_titles,
        "exclude_seniority": exclude_seniority,
        "locations": locations,
    }


def matches_keywords(job, keywords):
    """Match against TITLE only — descriptions often mention PM/PO in passing."""
    if not keywords:
        return True
    title = job["title"].lower()
    return any(kw.lower() in title for kw in keywords)


def matches_location(job, locations, ignore=False):
    if ignore or not locations:
        return True
    loc = (job.get("location") or "").lower()
    return any(t.lower() in loc for t in locations)


def is_excluded(job, exclude_titles, exclude_seniority):
    t = job["title"].lower()
    return any(x.lower() in t for x in exclude_titles) or any(x.lower() in t for x in exclude_seniority)


def parse_extra_keywords(text):
    return [t.strip() for t in (text or "").split(",") if t.strip()]


# "Ignore keywords" on a big board (Anduril ~2,400 postings) would flood the
# dashboard and the AI-scoring budget, so it only takes effect on small boards.
IGNORE_KEYWORDS_MAX_RAW = 100


def passes_title_filters(job, keywords, exclude_titles, exclude_seniority,
                         extra_keywords=(), ignore_keywords=False):
    """Company-level exceptions beat global rules: with ignore_keywords every
    title passes, and a title matching one of the company's extra keywords
    passes even if it hits a global exclusion (e.g. "Growth Director")."""
    if ignore_keywords:
        return True
    if extra_keywords and matches_keywords(job, extra_keywords):
        return True
    return (matches_keywords(job, keywords)
            and not is_excluded(job, exclude_titles, exclude_seniority))


def requires_clearance(job):
    text = f"{job['title']} {job.get('description','')}".lower()
    return any(t in text for t in CLEARANCE_TERMS)


def detect_degree(job):
    desc = (job.get("description") or "").lower()
    if len(desc) < 150:
        return ""
    return "engineering" if any(t in desc for t in ENG_DEGREE_TERMS) else "non-engineering"


def get_cached_description(cache_key):
    with get_conn() as c:
        row = c.execute("SELECT description FROM desc_cache WHERE cache_key = ?", (cache_key,)).fetchone()
    return row["description"] if row else None


def cache_description(cache_key, desc):
    with get_conn() as c:
        c.execute(
            "INSERT OR REPLACE INTO desc_cache (cache_key, description) VALUES (?, ?)",
            (cache_key, desc),
        )


# How many jobs to AI-analyze in a single scrape — a safety rail so a large
# backlog can't blow up one run's time or cost. Leftovers are picked up next run.
AI_MAX_PER_RUN = 250

# Platforms whose adapters keyword-search big boards (subset per run). Their
# jobs get a removal grace period: a job must be absent for several consecutive
# runs before being marked removed, because absence from one run's search
# window doesn't mean the posting is gone.
KEYWORD_SEARCHED_PLATFORMS = ("workday", "phenom", "brassring")
REMOVAL_GRACE_RUNS = 3


def job_key(j):
    """Stable DB primary key for a scraped job dict. Namespaced platforms
    (workday/phenom/brassring) include a board identifier so req-ids can't
    collide across companies on the same platform."""
    plat = j.get("_platform", "x")
    ns = j.get("_ns")
    return f"{plat}_{ns}_{j['id']}" if ns else f"{plat}_{j['id']}"


# Long postings put the requirements after a long "about us"; 5,000 chars cut
# many of them off before the qualifications started.
DESCRIPTION_MAX_CHARS = 15000

AI_SCORE_CUTOFF = 35
_ENGINEERING_TITLE = ("(lower(title) LIKE '%engineer%' OR lower(title) LIKE '%software%' "
                      "OR lower(title) LIKE '%developer%' OR lower(title) LIKE '% swe%')")
_CUT_EXEMPT_CLEARED = f"(is_cleared = 1 AND NOT {_ENGINEERING_TITLE})"


def save_score(c, job_id, score, summary, growth_score, growth_signals):
    """Store an AI score. Under AI_SCORE_CUTOFF the job is hidden as an auto-cut
    (never when starred or tracked, nor when clearance-required with a
    non-engineering title: the scorer undervalues a clearance advantage, but a
    clearance doesn't make engineering roles reachable); a later score at/above
    the cutoff restores auto-cut jobs only, so manual hides stay hidden."""
    c.execute(f"""
        UPDATE jobs SET ai_score = ?, ai_summary = ?, growth_score = ?, growth_signals = ?,
          auto_cut = CASE
            WHEN ? < ? AND starred = 0 AND app_status = '' AND NOT {_CUT_EXEMPT_CLEARED} AND (hidden = 0 OR auto_cut = 1) THEN 1
            ELSE 0 END,
          hidden = CASE
            WHEN ? < ? AND starred = 0 AND app_status = '' AND NOT {_CUT_EXEMPT_CLEARED} THEN 1
            WHEN auto_cut = 1 THEN 0
            ELSE hidden END
        WHERE id = ?""",
        (score, summary, growth_score, ",".join(growth_signals),
         score, AI_SCORE_CUTOFF, score, AI_SCORE_CUTOFF, job_id))


def run_ai_analysis(progress_callback=None, cancel_check=None):
    """Score active, not-yet-analyzed jobs against the uploaded resume.

    Skipped silently when no ANTHROPIC_API_KEY is set or no resume has been
    uploaded. Updates jobs.ai_score / jobs.ai_summary in place. cancel_check()
    is polled between jobs so the Stop button works mid-analysis.
    """
    from .ai_analyzer import ai_configured, analyze_job

    if not ai_configured():
        log.info("AI analysis: no ANTHROPIC_API_KEY set — skipping")
        return

    resume_text = (get_setting("resume_text", "") or "").strip()
    linkedin_text = (get_setting("linkedin_text", "") or "").strip()
    if not resume_text and not linkedin_text:
        log.info("AI analysis: no resume or LinkedIn profile uploaded — skipping")
        return

    ai_scope = get_setting("ai_scope", "all")
    scope_clause = "AND is_new = 1 " if ai_scope == "new_only" else ""
    with get_conn() as c:
        pending = [dict(r) for r in c.execute(
            "SELECT id, title, location, description FROM jobs "
            f"WHERE status = 'active' AND ai_score IS NULL {scope_clause}"
            "ORDER BY is_new DESC, first_seen DESC"
        ).fetchall()]

    if not pending:
        label = "new" if ai_scope == "new_only" else "active"
        log.info(f"AI analysis: all {label} jobs already scored")
        return

    capped = pending[:AI_MAX_PER_RUN]
    extra = (f" ({len(pending)} pending; rest next run)"
             if len(pending) > len(capped) else "")
    log.info(f"AI analysis: scoring {len(capped)} job(s) against resume{extra}")

    done = 0
    consecutive_failures = 0
    for job in capped:
        if cancel_check and cancel_check():
            log.warning("AI analysis: cancelled by user")
            break
        try:
            score, summary, growth_score, growth_signals = analyze_job(
                resume_text, linkedin_text,
                job["title"], job["location"], job["description"]
            )
        except Exception as exc:
            consecutive_failures += 1
            log.warning(f"  AI analysis failed for {job['title']!r}: {exc}")
            # Something systemic (bad key, billing, outage) — stop early
            # rather than burn the whole list failing one call at a time.
            if consecutive_failures >= 5:
                log.warning("  AI analysis: 5 consecutive failures — aborting this run")
                break
            continue
        consecutive_failures = 0
        with get_conn() as c:
            save_score(c, job["id"], score, summary, growth_score, growth_signals)
        done += 1
        if progress_callback:
            progress_callback(done, len(capped), f"Analyzing: {job['title']}")

    log.info(f"AI analysis: scored {done}/{len(capped)} job(s)")


# Eligibility checks are cheap but not free; the first backfill covers the
# visible roles over a run or two, after that only new roles need one.
ELIGIBILITY_MAX_PER_RUN = 300


def save_eligibility(c, job_id, result):
    import json
    c.execute(
        "UPDATE jobs SET elig_verdict = ?, elig_required_years = ?, elig_candidate_years = ?, "
        "elig_requirements = ?, elig_gaps = ?, elig_soft_gaps = ?, elig_note = ? WHERE id = ?",
        (result["verdict"], result["required_years"], result["candidate_years"],
         json.dumps(result["requirements"]), json.dumps(result["gaps"]),
         json.dumps(result.get("soft_gaps", [])), result["note"], job_id))


def run_eligibility(progress_callback=None, cancel_check=None, limit=ELIGIBILITY_MAX_PER_RUN):
    """Check the stated minimums of every visible, scored role that has not
    been checked yet, best matches first. Hidden roles are skipped: nobody
    looks at them, so the check would be wasted."""
    from . import ai_analyzer

    if not ai_analyzer.ai_configured():
        return 0
    resume_text = (get_setting("resume_text", "") or "").strip()
    linkedin_text = (get_setting("linkedin_text", "") or "").strip()
    if not resume_text and not linkedin_text:
        return 0
    with get_conn() as c:
        pending = [dict(r) for r in c.execute(
            "SELECT id, title, location, description FROM jobs "
            "WHERE status = 'active' AND hidden = 0 AND ai_score IS NOT NULL AND elig_verdict = '' "
            "ORDER BY ai_score DESC LIMIT ?", (limit,)).fetchall()]
    done = failures = 0
    for job in pending:
        if cancel_check and cancel_check():
            break
        try:
            result = ai_analyzer.assess_eligibility(resume_text, linkedin_text,
                                                    job["title"], job["location"], job["description"])
        except Exception as exc:
            failures += 1
            log.warning(f"  Eligibility check failed for {job['title']!r}: {exc}")
            if failures >= 5:
                log.warning("  Eligibility: 5 failures in a row, stopping this run")
                break
            continue
        failures = 0
        with get_conn() as c:
            save_eligibility(c, job["id"], result)
        done += 1
        if progress_callback:
            progress_callback(done, len(pending), f"Checking requirements: {job['title']}")
    log.info(f"Eligibility: checked {done}/{len(pending)} role(s)")
    return done


def run_scrape(progress_callback=None, cancel_check=None):
    """Returns (jobs_total, jobs_new, jobs_removed).
    progress_callback(companies_done, companies_total, current_name) is called
    at the start of each company and once more when all are finished.
    cancel_check() is polled between companies — if it returns True, the loop
    breaks early (no email sent on cancel).
    """
    cfg = load_config_from_db()
    companies = cfg["companies"]
    total_companies = len(companies)

    # Track run
    with get_conn() as c:
        cur = c.execute("INSERT INTO runs (started_at) VALUES (CURRENT_TIMESTAMP)")
        run_id = cur.lastrowid

    new_total = 0
    active_total = 0
    removed_total = 0
    summary = {}          # company name -> list of jobs (for the email)
    removed_summary = {}
    tracked_removed_summary = {}  # starred / applied / interviewing jobs removed

    cancelled = False
    for i, company in enumerate(companies):
        if cancel_check and cancel_check():
            log.warning("Scrape cancelled by user")
            cancelled = True
            break
        if progress_callback:
            progress_callback(i, total_companies, company["name"])
        company_id = company["id"]
        company_name = company["name"]
        ignore_loc = bool(company["ignore_location_filter"])
        extra_kw = parse_extra_keywords(company.get("extra_keywords"))

        log.info(f"Scraping {company_name}...")
        try:
            # Primes have huge Workday boards — pass the keyword list so the
            # adapter searches for relevant roles instead of grabbing the first
            # 600 reqs (which rarely include the CA PM roles we want).
            scrape_err = ""
            scraped = scrape_company({
                "name": company_name, "url": company["url"],
                "search_terms": (cfg["keywords"] + extra_kw)
                                if company.get("category") == "prime" else None,
            })
        except Exception as exc:
            log.error(f"  ERROR: {exc}")
            scrape_err = str(exc)[:200]
            scraped = []

        ignore_kw = bool(company.get("ignore_keyword_filter"))
        if ignore_kw and len(scraped) > IGNORE_KEYWORDS_MAX_RAW:
            log.warning(f"  {company_name}: 'ignore keywords' skipped — board has "
                        f"{len(scraped)} postings (limit {IGNORE_KEYWORDS_MAX_RAW})")
            ignore_kw = False

        # Filter
        matching = [
            j for j in scraped
            if passes_title_filters(j, cfg["keywords"], cfg["exclude_titles"],
                                    cfg["exclude_seniority"], extra_kw, ignore_kw)
            and matches_location(j, cfg["locations"], ignore=ignore_loc)
        ]

        # Fetch descriptions (Greenhouse only)
        fetched = 0
        for j in matching:
            cache_key = job_key(j)
            cached = get_cached_description(cache_key)
            # Treat empty-string cache hits the same as misses so failed
            # fetches are retried on the next scrape
            if cached:
                j["description"] = cached
            else:
                desc = fetch_description(j)
                if desc:
                    cache_description(cache_key, desc)
                j["description"] = desc
                fetched += 1
                if fetched % 5 == 0:
                    time.sleep(0.3)

        # Tag jobs
        for j in matching:
            j["is_cleared"] = requires_clearance(j)
            j["degree"] = detect_degree(j)

        # All IDs the site returned (before filtering) — used for removal detection.
        # A job is only "removed" if the site no longer lists it at all.
        # Jobs that were filtered out by keyword/location/exclusion rules but are
        # still on the site should NOT be marked removed.
        all_scraped_ids = {job_key(j) for j in scraped}

        # IDs that passed our filters (used for upsert)
        current_ids = {job_key(j) for j in matching}

        # Get previously active for this company (include tracking fields for removal alert).
        # Skip manually-added jobs — they never appear in scraper output so we'd
        # always mark them removed otherwise.
        with get_conn() as c:
            prev_active = {
                r["id"]: dict(r) for r in c.execute(
                    "SELECT id, title, url, starred, app_status FROM jobs "
                    "WHERE company_id = ? AND status = 'active' AND manual = 0",
                    (company_id,)
                ).fetchall()
            }
            # Clear is_new for all this company's jobs before re-evaluating
            c.execute("UPDATE jobs SET is_new = 0 WHERE company_id = ?", (company_id,))

        # Upsert current matches
        company_new_count = 0
        company_jobs_for_email = []
        with get_conn() as c:
            for j in matching:
                key = job_key(j)
                is_new = key not in prev_active
                if is_new:
                    company_new_count += 1
                sal_min, sal_max = _parse_salary_range(j.get("description") or "")
                c.execute("""
                    INSERT INTO jobs (id, company_id, title, url, location, description,
                                     is_cleared, degree, status, last_seen, is_new,
                                     salary_min, salary_max)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', CURRENT_TIMESTAMP, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title = excluded.title,
                        url = excluded.url,
                        location = excluded.location,
                        description = excluded.description,
                        is_cleared = excluded.is_cleared,
                        degree = excluded.degree,
                        status = 'active',
                        last_seen = CURRENT_TIMESTAMP,
                        is_new = excluded.is_new,
                        salary_min = COALESCE(excluded.salary_min, jobs.salary_min),
                        salary_max = COALESCE(excluded.salary_max, jobs.salary_max),
                        miss_count = 0
                """, (key, company_id, j["title"], j.get("url", ""), j.get("location", ""),
                      (j.get("description") or "")[:DESCRIPTION_MAX_CHARS], int(j["is_cleared"]), j["degree"],
                      1 if is_new else 0, sal_min, sal_max))
                j["is_new"] = is_new
                company_jobs_for_email.append(j)

            # Mark removed — only when the scrape actually returned results.
            # If scraped == [] (error / timeout), skip removal entirely so we
            # don't falsely pull down jobs that are still live on the site.
            # Keyword-searched platforms only return a subset per run, so their
            # jobs get a grace period: absent REMOVAL_GRACE_RUNS consecutive
            # runs before being marked removed. Full-list platforms remove on
            # the first authoritative miss, as before.
            removed_in_company = []
            if scraped:
                for prev_key, prev_data in prev_active.items():
                    if prev_key not in all_scraped_ids:
                        plat = prev_key.split("_", 1)[0]
                        grace = (REMOVAL_GRACE_RUNS
                                 if plat in KEYWORD_SEARCHED_PLATFORMS else 1)
                        c.execute("UPDATE jobs SET miss_count = miss_count + 1 "
                                  "WHERE id = ?", (prev_key,))
                        row = c.execute("SELECT miss_count FROM jobs WHERE id = ?",
                                        (prev_key,)).fetchone()
                        if row and row["miss_count"] >= grace:
                            c.execute("UPDATE jobs SET status = 'removed' "
                                      "WHERE id = ?", (prev_key,))
                            removed_in_company.append(prev_data)

        # Primes are tracked in their own website tab — scrape & store them, but
        # keep them OUT of the daily email digest (totals below still count them
        # for the run history).
        is_prime = company.get("category") == "prime"
        if matching:
            active_total += len(matching)
            new_total += company_new_count
            if not is_prime:
                summary[company_name] = company_jobs_for_email
        if removed_in_company:
            removed_total += len(removed_in_company)
            if not is_prime:
                removed_summary[company_name] = removed_in_company
                # Alert for jobs you were actively tracking
                tracked = [
                    j for j in removed_in_company
                    if j.get("starred") or j.get("app_status") in ("applied", "screening", "interviewing", "offer")
                ]
                if tracked:
                    tracked_removed_summary[company_name] = tracked

        # Per-source health record for this run
        with get_conn() as c:
            c.execute(
                "INSERT INTO company_runs (run_id, company_id, raw_count, "
                "matched_count, error) VALUES (?, ?, ?, ?, ?)",
                (run_id, company_id, len(scraped), len(matching), scrape_err))

        log.info(f"  {len(matching)} active | {company_new_count} new | {len(removed_in_company)} removed")
        if progress_callback:
            progress_callback(i + 1, total_companies, company_name)

    # AI resume-match analysis — score newly-seen jobs against the resume.
    # Runs after scraping so descriptions are already fetched/cached.
    if not cancelled:
        try:
            run_ai_analysis(progress_callback, cancel_check)
        except Exception as exc:
            log.warning(f"AI analysis phase failed: {exc}")
        try:
            if (get_setting("eligibility_auto", "0") or "0") == "1":
                run_eligibility(progress_callback, cancel_check)
        except Exception as exc:
            log.warning(f"Eligibility phase failed: {exc}")

    # Enrich email jobs with AI scores now that analysis is complete.
    all_job_keys = [
        job_key(j)
        for jobs_list in summary.values()
        for j in jobs_list
    ]
    if all_job_keys:
        placeholders = ",".join("?" * len(all_job_keys))
        with get_conn() as c:
            scored = {
                r["id"]: (r["ai_score"], r["ai_summary"], r["growth_score"], r["growth_signals"], r["hidden"])
                for r in c.execute(
                    f"SELECT id, ai_score, ai_summary, growth_score, growth_signals, hidden FROM jobs WHERE id IN ({placeholders})",
                    all_job_keys,
                ).fetchall()
            }
        for jobs_list in summary.values():
            for j in jobs_list:
                key = job_key(j)
                if key in scored:
                    score, summary_text, growth, signals, hidden = scored[key]
                    j["ai_score"] = score
                    j["ai_summary"] = summary_text
                    j["growth_score"] = growth
                    j["growth_signals"] = signals
                    j["hidden"] = hidden
        # Hidden jobs (manual hides and sub-cutoff auto-cuts) stay out of the digest
        for name in list(summary):
            summary[name] = [j for j in summary[name] if not j.get("hidden")]
            if not summary[name]:
                del summary[name]

    # Finalize run record
    with get_conn() as c:
        c.execute(
            "UPDATE runs SET finished_at = CURRENT_TIMESTAMP, jobs_total = ?, jobs_new = ?, jobs_removed = ? WHERE id = ?",
            (active_total, new_total, removed_total, run_id),
        )

    source_warnings = _compute_source_warnings(run_id)
    for w in source_warnings:
        log.warning(f"source health: {w}")

    # Send email if enabled (skip on cancel — would be a partial digest)
    # The digest lists only jobs first seen this run; the tracked-removal and
    # source-health alerts still go out on days with no new jobs.
    email_enabled = get_setting("email_enabled", "1") == "1"
    new_jobs = new_only(summary)
    if not cancelled and email_enabled and (new_jobs or tracked_removed_summary or source_warnings):
        sender = get_setting("email_sender")
        recipient = get_setting("email_recipient")
        app_password = get_setting("email_app_password")
        if sender and app_password:
            email_new = sum(len(jl) for jl in new_jobs.values())
            try:
                send_email(sender, recipient, app_password, new_jobs, {},
                           email_new, email_new, 0,
                           tracked_removed=tracked_removed_summary or None,
                           source_warnings=source_warnings or None)
                with get_conn() as c:
                    c.execute("UPDATE runs SET email_sent = 1 WHERE id = ?", (run_id,))
            except Exception as exc:
                log.warning(f"Email failed: {exc}")

    return active_total, new_total, removed_total


# A link-scraped page (no known job-board API) that keeps returning links but
# never yields a match is usually a careers landing page, not the job board.
# Real job boards with no matching roles are normal and stay quiet.
NEVER_MATCHED_RUNS = 14


def _never_matched_streak(c, company_id):
    """Consecutive most-recent runs where the board returned items but none
    passed the filters."""
    streak = 0
    for h in c.execute("SELECT raw_count, matched_count, error FROM company_runs "
                       "WHERE company_id = ? ORDER BY id DESC LIMIT 60", (company_id,)).fetchall():
        if h["error"] or h["raw_count"] == 0 or h["matched_count"] > 0:
            break
        streak += 1
    return streak


def _compute_source_warnings(run_id):
    """Health warnings for this run's sources. Flags a company when its scrape
    errored, or when the board returned 0 raw jobs even though the company
    still has active jobs in the DB or recently produced some (i.e. a
    previously-working source went dark). Quiet for boards that are simply
    empty (e.g. a company with no openings)."""
    warnings = []
    with get_conn() as c:
        rows = c.execute("""
            SELECT cr.company_id, co.name, co.url, cr.raw_count, cr.error
            FROM company_runs cr JOIN companies co ON co.id = cr.company_id
            WHERE cr.run_id = ?
            ORDER BY co.name
        """, (run_id,)).fetchall()
        for r in rows:
            if not r["error"] and r["raw_count"] > 0:
                if detect_platform(r["url"] or "") == "generic":
                    streak = _never_matched_streak(c, r["company_id"])
                    # Weekly reminder, not a daily one
                    if streak >= NEVER_MATCHED_RUNS and streak % 7 == 0:
                        warnings.append(
                            f"{r['name']}: the page returns {r['raw_count']} links but nothing has "
                            f"matched in {streak} runs. The URL may be a careers landing page, "
                            f"not the job board.")
                continue
            # Streak of consecutive bad runs, current one included
            streak = 0
            for h in c.execute(
                "SELECT raw_count, error FROM company_runs "
                "WHERE company_id = ? ORDER BY id DESC LIMIT 10",
                    (r["company_id"],)).fetchall():
                if h["error"] or h["raw_count"] == 0:
                    streak += 1
                else:
                    break
            if r["error"]:
                warnings.append(
                    f"{r['name']}: scrape error — {r['error'][:80]} "
                    f"({streak} consecutive run{'s' if streak != 1 else ''})")
                continue
            # raw == 0: only warn if this source was recently producing
            has_active = c.execute(
                "SELECT COUNT(*) FROM jobs WHERE company_id = ? "
                "AND status = 'active' AND manual = 0",
                (r["company_id"],)).fetchone()[0]
            recently_ok = c.execute(
                "SELECT COUNT(*) FROM company_runs WHERE company_id = ? "
                "AND raw_count > 0 AND id IN (SELECT id FROM company_runs "
                "WHERE company_id = ? ORDER BY id DESC LIMIT 5)",
                (r["company_id"], r["company_id"])).fetchone()[0]
            if has_active or recently_ok:
                warnings.append(
                    f"{r['name']}: board returned 0 jobs "
                    f"({streak} consecutive run{'s' if streak != 1 else ''})")
    return warnings
