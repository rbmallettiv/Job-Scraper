"""JSON API for the redesigned dashboard served at /next."""
import html
import json
import re
from collections import Counter
from datetime import date, datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import funnel
from .auth import require_login_api
from .database import get_conn, get_setting

router = APIRouter(prefix="/api", dependencies=[Depends(require_login_api)])

_SENTENCE = re.compile(r"[^.\n•;]+")
_CLEARANCE = re.compile(r"clearance|ts/sci|top secret|\bsecret\b", re.I)
_OBTAIN = re.compile(r"obtain|eligib", re.I)
_OPTIONAL = re.compile(r"nice to have|preferred|a plus|desired|bonus|not required", re.I)
_HOLD = re.compile(r"active|current|must (have|hold|possess)|required", re.I)
_TRAVEL = re.compile(r"(\d{1,3})\s*%[^.\n•]{0,40}travel|travel[^.\n•]{0,80}?(\d{1,3})\s*%", re.I)
_BLOCK_TAG = re.compile(r"<\s*/?\s*(p|div|li|ul|ol|br|h[1-6]|tr|table|section)\b[^>]*>", re.I)
_TAG = re.compile(r"<[^>]+>")
WEEKS = 8


def plain_text(description):
    """Posting HTML as text, one line per block element."""
    text = _BLOCK_TAG.sub("\n", description or "")
    text = html.unescape(_TAG.sub("", text)).replace("\u00a0", " ")
    return re.sub(r"[ \t]+", " ", text)


def clearance_level(description, is_cleared):
    """'active' when the posting requires a clearance already held, 'eligible'
    when it only requires being able to get one, else 'none'."""
    eligible = bool(is_cleared)
    # "U.S." would otherwise end the sentence right before "Secret clearance"
    for sentence in _SENTENCE.findall(plain_text(description).replace("U.S.", "US")):
        if not _CLEARANCE.search(sentence) or _OPTIONAL.search(sentence):
            continue
        if _OBTAIN.search(sentence):
            eligible = True
        elif _HOLD.search(sentence):
            return "active"
    return "eligible" if eligible else "none"


def travel_percent(description):
    found = [int(a or b) for a, b in _TRAVEL.findall(plain_text(description))]
    found = [n for n in found if 0 < n <= 100]
    return max(found) if found else None


def excerpt(text, limit=420):
    text = re.sub(r"\s+", " ", plain_text(text)).strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def shared_lines(descriptions, min_jobs=3):
    """Lines that repeat across a company's postings (the "about us" and
    benefits boilerplate), so excerpts can start at what the role is."""
    counts = Counter()
    for description in descriptions:
        counts.update({ln.strip() for ln in plain_text(description).splitlines() if len(ln.strip()) > 40})
    return {line for line, n in counts.items() if n >= min_jobs}


def role_excerpt(description, boilerplate, limit=420):
    lines = [ln.strip() for ln in plain_text(description).splitlines()]
    return excerpt("\n".join(ln for ln in lines if ln and ln not in boilerplate), limit)


def weekly_actions(dates, today):
    """Counts per week for the last WEEKS weeks, oldest first."""
    buckets = [0] * WEEKS
    for value in dates:
        try:
            age = (today - date.fromisoformat((value or "")[:10])).days
        except ValueError:
            continue
        if 0 <= age < WEEKS * 7:
            buckets[WEEKS - 1 - age // 7] += 1
    return buckets


def _days_since(value, today):
    try:
        return max(0, (today - date.fromisoformat((value or "")[:10])).days)
    except ValueError:
        return 0


def _json_list(value):
    try:
        out = json.loads(value or "[]")
    except ValueError:
        return []
    return [str(x) for x in out] if isinstance(out, list) else []


def _eligibility(row):
    """The posting's stated minimums against the candidate, or None when the
    role has not been checked yet."""
    if not row["elig_verdict"]:
        return None
    return {
        "verdict": row["elig_verdict"],
        "requiredYears": row["elig_required_years"],
        "candidateYears": row["elig_candidate_years"],
        "requirements": _json_list(row["elig_requirements"]),
        "gaps": _json_list(row["elig_gaps"]),
        "softGaps": _json_list(row["elig_soft_gaps"]),
        "note": row["elig_note"] or "",
    }


def _job_payload(row, today, boilerplate=frozenset()):
    description = row["description"] or ""
    return {
        "id": row["id"],
        "company": row["company"],
        "title": (row["title"] or "").strip(),
        "location": row["location"] or "",
        "remote": "remote" in (row["location"] or "").lower(),
        "postedDaysAgo": _days_since(row["first_seen"], today),
        "match": row["ai_score"],
        "salaryMin": row["salary_min"],
        "salaryMax": row["salary_max"],
        "clearance": clearance_level(description, row["is_cleared"]),
        "engineeringDegree": row["degree"] == "engineering",
        "travel": travel_percent(description),
        "status": row["app_status"] or "",
        "channel": row["app_channel"] or "",
        "appliedAt": row["applied_at"],
        "stage": funnel.stage_reached(dict(row)),
        "saved": bool(row["starred"]),
        "closed": row["status"] != "active",
        "url": row["url"] or "",
        "summary": row["ai_summary"] or "",
        "excerpt": role_excerpt(description, boilerplate),
        "eligibility": _eligibility(row),
    }


@router.get("/dashboard")
def dashboard():
    today = datetime.now(timezone.utc).date()
    tracked = ",".join(f"'{s}'" for s in funnel.APPLICATION_STATUSES)
    with get_conn() as c:
        job_rows = c.execute(f"""
            SELECT j.*, co.name AS company
            FROM jobs j JOIN companies co ON co.id = j.company_id
            WHERE (j.status = 'active' AND j.hidden = 0 AND j.ai_score IS NOT NULL
                   AND co.category != 'prime')
               OR j.app_status IN ({tracked})
            ORDER BY j.ai_score DESC, j.first_seen DESC
        """).fetchall()
        company_rows = c.execute("""
            SELECT name, health, health_note FROM companies
            WHERE enabled = 1 AND category != 'prime'
        """).fetchall()
        recruiter_rows = c.execute(
            "SELECT id, name, company, email, linkedin_url, notes, last_contacted "
            "FROM recruiters ORDER BY last_contacted IS NOT NULL, last_contacted, name"
        ).fetchall()
        stage_dates = [d for r in c.execute(
            f"SELECT applied_at, screen_at, interview_at FROM jobs "
            f"WHERE applied_at IS NOT NULL AND app_status IN ({tracked}, 'passed')"
        ) for d in r if d]
        applied_this_week = c.execute(
            f"SELECT COUNT(*) FROM jobs WHERE applied_at >= date('now', '-7 days') "
            f"AND app_status IN ({tracked}, 'passed')"
        ).fetchone()[0]
        last_run = c.execute(
            "SELECT finished_at FROM runs WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()

    by_company = {}
    for r in job_rows:
        by_company.setdefault(r["company"], []).append(r["description"])
    boilerplate = {name: shared_lines(texts) for name, texts in by_company.items()}
    jobs = [_job_payload(r, today, boilerplate[r["company"]]) for r in job_rows]
    contacts = [{
        "id": r["id"], "name": r["name"], "company": r["company"], "notes": r["notes"],
        "email": r["email"], "linkedin": r["linkedin_url"],
        "lastContacted": r["last_contacted"], "warm": bool(r["last_contacted"]),
    } for r in recruiter_rows]

    open_jobs = [j for j in jobs if not j["closed"]]
    companies = []
    for r in company_rows:
        roles = [j for j in open_jobs if j["company"] == r["name"]]
        if not roles:
            continue
        companies.append({
            "name": r["name"], "health": r["health"] or "", "signal": r["health_note"] or "",
            "roles": len(roles), "best": max(j["match"] or 0 for j in roles),
            "contacts": sum(1 for k in contacts if k["company"] == r["name"]),
        })
    companies.sort(key=lambda k: (-k["roles"], -k["best"], k["name"]))

    eas = (get_setting("eas_date", "") or "").strip()
    try:
        availability = "Available " + date.fromisoformat(eas).strftime("%B %Y")
    except ValueError:
        availability = ""
    return {
        "user": {"name": get_setting("display_name", ""), "availability": availability},
        "jobs": jobs,
        "contacts": contacts,
        "companies": companies,
        "weeklyActions": weekly_actions(
            stage_dates + [k["lastContacted"] for k in contacts], today),
        "mission": {"done": applied_this_week,
                    "goal": int(get_setting("weekly_app_goal", "10") or 10)},
        "sources": len(company_rows),
        "lastScan": last_run["finished_at"] if last_run else None,
    }


class StatusBody(BaseModel):
    status: Literal["", "interested", "applied", "screening", "interviewing", "offer", "passed", "rejected"]


class ChannelBody(BaseModel):
    channel: Literal["", "referral", "cold", "skillbridge"]


class SavedBody(BaseModel):
    saved: bool


def _require_job(c, jid):
    if not c.execute("SELECT 1 FROM jobs WHERE id = ?", (jid,)).fetchone():
        raise HTTPException(status_code=404, detail="Job not found")


@router.post("/jobs/{jid}/status")
def set_status(jid: str, body: StatusBody):
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with get_conn() as c:
        _require_job(c, jid)
        funnel.apply_status(c, [jid], body.status, today)
        row = c.execute("SELECT app_status, app_channel FROM jobs WHERE id = ?", (jid,)).fetchone()
    return {"status": row["app_status"], "channel": row["app_channel"]}


@router.post("/jobs/{jid}/channel")
def set_channel(jid: str, body: ChannelBody):
    with get_conn() as c:
        _require_job(c, jid)
        c.execute("UPDATE jobs SET app_channel = ? WHERE id = ?", (body.channel, jid))
    return {"channel": body.channel}


@router.post("/jobs/{jid}/saved")
def set_saved(jid: str, body: SavedBody):
    with get_conn() as c:
        _require_job(c, jid)
        c.execute("UPDATE jobs SET starred = ? WHERE id = ?", (int(body.saved), jid))
    return {"saved": body.saved}
