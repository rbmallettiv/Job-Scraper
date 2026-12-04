"""Download everything the scrapes have gathered: jobs (with descriptions,
scores and your tracking), companies, and the run history. CSV opens in
Excel; the zip adds a JSON copy for anything that reads JSON."""
import csv
import io
import json
import zipfile
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from .auth import require_login
from .database import get_conn

router = APIRouter(prefix="/export", dependencies=[Depends(require_login)])

JOB_COLUMNS = [
    "id", "company", "company_category", "title", "location", "url", "status", "first_seen",
    "last_seen", "ai_score", "ai_summary", "growth_score", "growth_signals", "salary_min",
    "salary_max", "is_cleared", "degree", "app_status", "app_channel", "applied_at", "screen_at",
    "interview_at", "offer_at", "rejected_at", "archive_reason", "starred", "hidden", "auto_cut",
    "manual", "notes", "description",
]
COMPANY_COLUMNS = [
    "id", "name", "url", "category", "enabled", "health", "health_note", "funding_stage",
    "funding_note", "funding_url", "revenue_band", "revenue_source", "extra_keywords",
    "ignore_keyword_filter", "ignore_location_filter", "notes", "created_at",
]
RUN_COLUMNS = ["id", "started_at", "finished_at", "jobs_total", "jobs_new", "jobs_removed",
               "email_sent", "error"]


def _rows(c, table):
    if table == "jobs":
        sql = ("SELECT j.*, co.name AS company, co.category AS company_category "
               "FROM jobs j JOIN companies co ON co.id = j.company_id "
               "ORDER BY co.name, j.first_seen DESC")
        columns = JOB_COLUMNS
    elif table == "companies":
        sql = "SELECT * FROM companies ORDER BY name"
        columns = COMPANY_COLUMNS
    else:
        sql = "SELECT * FROM runs ORDER BY id DESC"
        columns = RUN_COLUMNS
    return columns, [dict(r) for r in c.execute(sql).fetchall()]


def to_csv(columns, rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in columns})
    # BOM so Excel reads the UTF-8 (em dashes, accents) correctly
    return ("\ufeff" + out.getvalue()).encode("utf-8")


def _stamp():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _download(body, filename, media_type):
    return Response(body, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/{table}.csv")
def export_csv(table: str):
    if table not in ("jobs", "companies", "runs"):
        return Response("Unknown export", status_code=404)
    with get_conn() as c:
        columns, rows = _rows(c, table)
    return _download(to_csv(columns, rows), f"azimuth-{table}-{_stamp()}.csv", "text/csv; charset=utf-8")


@router.get("/jobs.json")
def export_json():
    with get_conn() as c:
        columns, rows = _rows(c, "jobs")
    body = json.dumps([{k: r.get(k) for k in columns} for r in rows], ensure_ascii=False, indent=1)
    return _download(body.encode("utf-8"), f"azimuth-jobs-{_stamp()}.json", "application/json")


@router.get("/all.zip")
def export_zip():
    buf = io.BytesIO()
    with get_conn() as c, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for table in ("jobs", "companies", "runs"):
            columns, rows = _rows(c, table)
            zf.writestr(f"{table}.csv", to_csv(columns, rows))
            if table == "jobs":
                zf.writestr("jobs.json", json.dumps(
                    [{k: r.get(k) for k in columns} for r in rows], ensure_ascii=False, indent=1))
        zf.writestr("README.txt",
                    "Azimuth export " + _stamp() + "\n\n"
                    "jobs.csv / jobs.json: every job ever scraped or added by hand, including removed and hidden "
                    "ones, with the AI score and summary, posted pay, clearance and degree flags, your pipeline "
                    "status, channel, stage dates and notes, and the stored description (capped at 5,000 chars).\n"
                    "companies.csv: the boards being scraped, with health ratings and per-company settings.\n"
                    "runs.csv: one row per scrape run.\n")
    return _download(buf.getvalue(), f"azimuth-export-{_stamp()}.zip", "application/zip")
