import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import logging
log = logging.getLogger("notifier")


def _badge(text, color):
    return (f"<span style='background:{color};color:white;font-size:11px;"
            f"padding:2px 7px;border-radius:3px;font-weight:bold;"
            f"margin-right:4px;white-space:nowrap'>{text}</span>")


def new_only(digest):
    """Keep only jobs first seen this run; drop companies left with none."""
    out = {}
    for company, jobs in digest.items():
        fresh = [j for j in jobs if j.get("is_new")]
        if fresh:
            out[company] = fresh
    return out


def send_email(sender, recipient, app_password,
               all_jobs, removed_jobs, new_total, total, removed_total,
               tracked_removed=None, source_warnings=None):

    msg = MIMEMultipart("alternative")
    msg["Subject"] = (f"Azimuth: {new_total} new job{'s' if new_total != 1 else ''}"
                      if new_total else "Azimuth: alerts")
    msg["From"]    = sender
    msg["To"]      = recipient

    lines = [f"""<html><body style='font-family:sans-serif;max-width:740px;
margin:auto;padding:24px;color:#1a1a1a'>
"""]

    # ── Tracked job removal alert (most prominent — shown first) ──────────────
    if tracked_removed:
        lines.append(
            "<div style='background:#fef2f2;border:2px solid #ef4444;border-radius:8px;"
            "padding:16px 20px;margin-bottom:24px'>"
            "<h2 style='color:#dc2626;margin:0 0 6px 0;font-size:16px'>"
            "⚠️ Tracked Jobs Removed from Board</h2>"
            "<p style='color:#991b1b;font-size:13px;margin:0 0 12px 0'>"
            "The following jobs you were tracking have disappeared from the job board. "
            "Act quickly if still interested.</p>"
            "<ul style='padding-left:20px;margin:0'>"
        )
        for company, jobs in tracked_removed.items():
            for job in jobs:
                url      = job.get("url", "")
                title    = job.get("title", "Unknown")
                status   = job.get("app_status", "")
                starred  = job.get("starred", 0)
                linked   = (f'<a href="{url}" style="color:#dc2626;font-weight:bold">'
                            f'{title}</a>' if url else f"<strong>{title}</strong>")
                tag = ""
                if status:
                    tag = (f" <span style='background:#fca5a5;color:#7f1d1d;font-size:11px;"
                           f"padding:1px 6px;border-radius:3px;font-weight:bold'>"
                           f"{status.upper()}</span>")
                elif starred:
                    tag = (f" <span style='background:#fde68a;color:#78350f;font-size:11px;"
                           f"padding:1px 6px;border-radius:3px;font-weight:bold'>★ STARRED</span>")
                lines.append(
                    f"<li style='margin-bottom:8px'><em>{company}</em> — {linked}{tag}</li>"
                )
        lines.append("</ul></div>")

    # ── Source health warnings — a previously-working board went dark or the
    # scrape errored. Without this, dead sources fail silently for weeks.
    if source_warnings:
        lines.append(
            "<div style='background:#fffbeb;border:1px solid #f59e0b;border-radius:8px;"
            "padding:12px 18px;margin-bottom:24px'>"
            "<h3 style='color:#b45309;margin:0 0 6px 0;font-size:14px'>"
            "⚠️ Source Health</h3>"
            "<ul style='padding-left:20px;margin:0;color:#92400e;font-size:12px'>"
        )
        for w in source_warnings:
            lines.append(f"<li style='margin-bottom:4px'>{w}</li>")
        lines.append("</ul></div>")

    # ── Top Matches — the highest-scoring of today's new roles. The 40% floor
    # keeps the box from highlighting weak matches on a thin day.
    all_scored = [
        (company, j, j.get("ai_score") or 0)
        for company, jobs in all_jobs.items()
        for j in jobs
        if j.get("ai_score") is not None and j["ai_score"] > 40
    ]
    all_scored.sort(key=lambda x: -x[2])
    picks = all_scored[:7]

    if picks:
        lines.append(
            "<div style='background:#f0fdf4;border:1px solid #bbf7d0;border-radius:8px;"
            "padding:14px 18px;margin-bottom:24px'>"
            "<h3 style='color:#15803d;margin:0 0 4px 0;font-size:15px'>"
            "🎯 Top new matches</h3>"
            "<ol style='padding-left:22px;margin:0;color:#1a1a1a'>"
        )
        for company, job, score in picks:
            is_new = bool(job.get("is_new"))
            growth = job.get("growth_score") or 0
            title = job.get("title", "")
            url = job.get("url", "")
            location = job.get("location", "")
            linked = (f'<a href="{url}" style="color:#15803d;font-weight:600;text-decoration:none">{title}</a>'
                      if url else f'<strong>{title}</strong>')
            new_tag = _badge("NEW", "#22c55e") if is_new else ""
            growth_tag = ""
            if growth >= 60:
                growth_tag = (" <span style='background:#6366f1;color:white;font-size:10px;"
                              "padding:1px 5px;border-radius:3px;font-weight:bold'>🚀 GROWTH</span>")
            loc_str = f" <span style='color:#6b7280;font-size:12px'>· {location}</span>" if location else ""
            score_color = "#15803d" if score >= 60 else "#b45309"
            # New roles get a green tint + left accent so they pop in the list.
            li_style = (
                "margin-bottom:6px;background:#dcfce7;border-left:3px solid #22c55e;"
                "padding:4px 8px;border-radius:4px;list-style-position:inside"
                if is_new else "margin-bottom:6px"
            )
            lines.append(
                f"<li style='{li_style}'>"
                f"<span style='color:{score_color};font-weight:700;font-size:13px'>{score}%</span> "
                f"{new_tag}{linked}{growth_tag}"
                f" <span style='color:#6b7280;font-size:12px'>— {company}</span>{loc_str}"
                f"</li>"
            )
        lines.append("</ol></div>")

    lines.append(f"""<h2 style='margin-bottom:4px'>New Job Openings</h2>
<p style='font-size:13px;color:#555;line-height:2'>
  {_badge('NEW','#22c55e')} posted since last check &nbsp;
  {_badge('% MATCH','#16a34a')} AI fit score vs. your resume &nbsp;
  {_badge('🚀 GROWTH','#6366f1')} founding-role / new-team signal &nbsp;
  {_badge('CLEARANCE','#f59e0b')} requires active clearance &nbsp;
  {_badge('ENG DEGREE','#ef4444')} requires engineering/CS degree
  <br><strong>{new_total}</strong> new since the last check
</p><hr style='border:none;border-top:1px solid #e5e7eb'>
""")

    for company, jobs in all_jobs.items():
        lines.append(
            f"<h3 style='margin-bottom:4px'>{company} "
            f"<span style='font-size:13px;font-weight:normal;color:#9ca3af'>"
            f"{len(jobs)} new</span></h3>"
            f"<ul style='padding-left:20px;margin-top:6px'>"
        )

        # Sort: highest match score first, then NEW > existing, then cleared > uncleared
        sorted_jobs = sorted(
            jobs,
            key=lambda x: (
                -(x.get("ai_score") or 0),
                not x.get("is_new"),
                not x.get("is_cleared"),
            ),
        )
        for job in sorted_jobs:
            title    = job["title"]
            url      = job.get("url", "")
            location = job.get("location", "")

            linked   = f'<a href="{url}" style="color:#1d4ed8;font-weight:500">{title}</a>' if url else title
            loc_str  = f" <span style='color:#6b7280;font-size:13px'>— {location}</span>" if location else ""

            badges = ""
            if job.get("is_new"):
                badges += _badge("NEW", "#22c55e")
            score = job.get("ai_score")
            if score is not None:
                color = "#16a34a" if score >= 75 else "#f59e0b" if score >= 50 else "#94a3b8"
                badges += _badge(f"{score}% MATCH", color)
            growth = job.get("growth_score") or 0
            if growth >= 60:
                badges += _badge("🚀 GROWTH", "#6366f1")
            if job.get("is_cleared"):
                badges += _badge("CLEARANCE", "#f59e0b")
            if job.get("degree") == "engineering":
                badges += _badge("ENG DEGREE", "#ef4444")
            elif job.get("degree") == "non-engineering":
                badges += _badge("OPEN DEGREE", "#6366f1")

            summary_line = ""
            ai_summary = (job.get("ai_summary") or "").strip()
            if ai_summary:
                summary_line = (
                    f"<div style='font-size:12px;color:#6b7280;font-style:italic;"
                    f"margin-top:3px;line-height:1.4'>{ai_summary}</div>"
                )

            lines.append(f"<li style='margin-bottom:12px'>{badges}{linked}{loc_str}{summary_line}</li>")

        lines.append("</ul>")

    # ── Removed listings ─────────────────────────────────────────────────────
    if removed_jobs:
        lines.append(
            "<h3 style='color:#9ca3af;margin-top:24px'>Removed Listings</h3>"
            "<ul style='padding-left:20px;color:#9ca3af'>"
        )
        for company, jobs in removed_jobs.items():
            for job in jobs:
                url   = job.get("url", "")
                title = job.get("title", "Unknown")
                linked = (f'<a href="{url}" style="color:#9ca3af;text-decoration:line-through">'
                          f'{title}</a>' if url else f"<s>{title}</s>")
                lines.append(f"<li style='margin-bottom:6px'><em>{company}</em> — {linked}</li>")
        lines.append("</ul>")

    # ── Footer / unsubscribe ──────────────────────────────────────────────────
    lines.append("""
<hr style='border:none;border-top:1px solid #e5e7eb;margin-top:28px'>
<p style='font-size:12px;color:#9ca3af'>
  To <strong>pause</strong> these alerts: double-click
  <code>pause.bat</code> in <code>C:\\Users\\russe\\Projects\\job-scraper</code>.
  Run it again to resume.
</p>
</body></html>""")

    msg.attach(MIMEText("".join(lines), "html"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(sender, app_password)
        server.sendmail(sender, recipient, msg.as_string())

    log.info(f"Email sent to {recipient} "
             f"({new_total} new / {total} active / {removed_total} removed)")
