"""Application funnel: which stage each application reached, conversion counts
grouped by channel or AI-score band, and whether there is enough outcome data
to judge the AI score."""

CHANNELS = [
    ("", "— Channel —"),
    ("referral", "Referral"),
    ("cold", "Cold apply"),
    ("skillbridge", "SkillBridge"),
]

# Ordered funnel stages: 1 applied, 2 recruiter screen, 3 interview, 4 offer
STAGE_OF_STATUS = {"applied": 1, "screening": 2, "interviewing": 3, "offer": 4}
STAGE_COLUMNS = ["applied_at", "screen_at", "interview_at", "offer_at"]
ALL_DATE_COLUMNS = STAGE_COLUMNS + ["rejected_at"]
APPLICATION_STATUSES = ("applied", "screening", "interviewing", "offer", "rejected")
FUNNEL_KEYS = ["applied", "screen", "interview", "offer"]

# Enough outcomes to compare score bands without reading noise as signal
READY_APPLICATIONS = 15
READY_SCREENS = 3


def is_application(status):
    return status in APPLICATION_STATUSES


def stamp_columns(status):
    """Date columns to stamp (first time only) when a job moves to `status`.
    Earlier stages are stamped too, so jumping straight to 'interviewing'
    still records that the application and screen happened."""
    if status == "rejected":
        return ["applied_at", "rejected_at"]
    stage = STAGE_OF_STATUS.get(status, 0)
    return STAGE_COLUMNS[:stage]


def reset_stale_stage_dates(c, job_ids):
    """Before a job enters the funnel, drop stage dates left over from an
    earlier status that was set and then cleared, so they aren't reused."""
    marks = ",".join("?" * len(job_ids))
    live = ",".join("?" * len(APPLICATION_STATUSES))
    clears = ", ".join(f"{col} = NULL" for col in ALL_DATE_COLUMNS)
    c.execute(
        f"UPDATE jobs SET {clears} WHERE id IN ({marks}) "
        f"AND app_status NOT IN ({live}) "
        f"AND NOT (app_status = 'passed' AND applied_at IS NOT NULL)",
        [*job_ids, *APPLICATION_STATUSES],
    )


def apply_status(c, job_ids, status, today):
    """Set the tracking status on jobs, stamping each funnel-stage date the
    first time that stage is reached. The pass reason only means something
    while a job is 'passed', so it is cleared on any other status."""
    if not job_ids:
        return
    stamps = stamp_columns(status)
    if stamps:
        reset_stale_stage_dates(c, job_ids)
    sets = "".join(f", {col} = COALESCE({col}, ?)" for col in stamps)
    if status != "passed":
        sets += ", archive_reason = ''"
    marks = ",".join("?" * len(job_ids))
    c.execute(f"UPDATE jobs SET app_status = ?{sets} WHERE id IN ({marks})",
              [status, *[today] * len(stamps), *job_ids])


def stage_reached(row):
    """Furthest funnel stage an application reached (0 = never applied).
    A cleared or interest-only status is not an application even when an old
    stage date lingers from a status set by mistake."""
    status = row.get("app_status") or ""
    if status in ("", "interested"):
        return 0
    stage = STAGE_OF_STATUS.get(status, 0)
    for i, col in enumerate(STAGE_COLUMNS, start=1):
        if row.get(col):
            stage = max(stage, i)
    if row.get("app_status") == "rejected":
        stage = max(stage, 1)
    return stage


def score_band(score):
    if score is None:
        return "unscored"
    if score >= 80:
        return "80+"
    if score >= 65:
        return "65–79"
    if score >= 50:
        return "50–64"
    return "<50"


def funnel_by(rows, key):
    """{group: {"applied": n, "screen": n, "interview": n, "offer": n}}"""
    out = {}
    for r in rows:
        stage = stage_reached(r)
        if not stage:
            continue
        counts = out.setdefault(key(r), dict.fromkeys(FUNNEL_KEYS, 0))
        for i, k in enumerate(FUNNEL_KEYS, start=1):
            if stage >= i:
                counts[k] += 1
    return out


def readiness(rows):
    stages = [stage_reached(r) for r in rows]
    apps = sum(1 for s in stages if s >= 1)
    screens = sum(1 for s in stages if s >= 2)
    return {"applications": apps, "screens": screens,
            "ready": apps >= READY_APPLICATIONS and screens >= READY_SCREENS,
            "need_applications": READY_APPLICATIONS, "need_screens": READY_SCREENS}
