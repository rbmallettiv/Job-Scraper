import json
import os
import sys
import time
import yaml
from scraper import scrape_company, fetch_description
from notifier import send_email

SEEN_FILE     = "seen_jobs.json"
DESC_CACHE    = "desc_cache.json"
PAUSE_FILE    = "PAUSED"

CLEARANCE_TERMS = [
    # Must be specific phrases — avoid bare "secret", "sci", "classified",
    # which match "trade secret", "computer science", "classified as", etc.
    "security clearance",
    "active clearance",
    "active secret",
    "active top secret",
    "secret clearance",
    "top secret",
    "ts/sci",
    "ts sci",
    "ts-sci",
    "clearance required",
    "clearance is required",
    "ability to obtain a clearance",
    "ability to obtain a security clearance",
    "ability to obtain and maintain",
    "must hold a clearance",
    "must hold an active",
    "public trust clearance",
    "dod clearance",
]

ENG_DEGREE_TERMS = [
    "engineering degree", "degree in engineering",
    "computer science", "electrical engineering", "mechanical engineering",
    "aerospace engineering", "software engineering", "systems engineering",
    "computer engineering", "bs in engineering", "b.s. in engineering",
    "stem degree", "technical degree", "engineering or related", "cs or related",
]


# ── Persistence helpers ───────────────────────────────────────────────────────

def load_seen():
    if not os.path.exists(SEEN_FILE):
        return {}
    with open(SEEN_FILE) as f:
        data = json.load(f)
    # Migrate old format (list of id strings) → list of dicts
    out = {}
    for company, items in data.items():
        if items and isinstance(items[0], str):
            out[company] = [{"id": i, "title": "", "url": ""} for i in items]
        else:
            out[company] = items
    return out


def save_seen(seen):
    with open(SEEN_FILE, "w") as f:
        json.dump(seen, f, indent=2)


def load_desc_cache():
    if not os.path.exists(DESC_CACHE):
        return {}
    with open(DESC_CACHE) as f:
        return json.load(f)


def save_desc_cache(cache):
    with open(DESC_CACHE, "w") as f:
        json.dump(cache, f, indent=2)


# ── Filters & detectors ───────────────────────────────────────────────────────

def matches_location(job, location_filter, ignore=False):
    if ignore or not location_filter:
        return True
    loc = job.get("location", "").lower()
    return any(lf.lower() in loc for lf in location_filter)


def matches_keywords(job, keyword_groups, match_mode="any"):
    if not keyword_groups:
        return True
    text = f"{job['title']} {job.get('description', '')}".lower()
    results = [any(kw.lower() in text for kw in grp) for grp in keyword_groups]
    return all(results) if match_mode == "all" else any(results)


def is_excluded(job, exclude_titles, exclude_seniority):
    title = job["title"].lower()
    return (
        any(t.lower() in title for t in exclude_titles)
        or any(s.lower() in title for s in exclude_seniority)
    )


def requires_clearance(job):
    text = f"{job['title']} {job.get('description', '')}".lower()
    return any(t in text for t in CLEARANCE_TERMS)


def detect_degree(job):
    """Returns 'engineering', 'non-engineering', or None (unknown)."""
    desc = job.get("description", "").lower()
    if len(desc) < 150:
        return None
    return "engineering" if any(t in desc for t in ENG_DEGREE_TERMS) else "non-engineering"


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    dry_run = "--dry-run" in sys.argv

    if os.path.exists(PAUSE_FILE):
        print("Alerts are PAUSED. Delete the PAUSED file (or run pause.bat) to resume.")
        return

    with open("config.yaml") as f:
        config = yaml.safe_load(f)

    email_cfg        = config["email"]
    keyword_groups   = config.get("keyword_groups", [])
    match_mode       = config.get("match_mode", "any")
    location_filter  = config.get("location_filter", [])
    exclude_titles   = config.get("exclude_title_terms", [])
    exclude_seniority = config.get("exclude_seniority", [])
    companies        = config.get("companies", [])

    seen       = load_seen()
    desc_cache = load_desc_cache()
    all_jobs   = {}
    removed_jobs = {}

    for company in companies:
        name       = company["name"]
        ignore_loc = company.get("ignore_location_filter", False)
        print(f"Checking {name}...")

        jobs     = scrape_company(company)
        prev_map = {j["id"]: j for j in seen.get(name, [])}

        # ── Step 1: filter without description ───────────────────────────────
        candidates = [
            j for j in jobs
            if matches_keywords(j, keyword_groups, match_mode)
            and matches_location(j, location_filter, ignore=ignore_loc)
            and not is_excluded(j, exclude_titles, exclude_seniority)
        ]

        # ── Step 2: fetch descriptions (Greenhouse only; others already have it) ──
        fetched = 0
        for j in candidates:
            cache_key = f"{j.get('_platform','x')}_{j['id']}"
            if cache_key not in desc_cache:
                desc_cache[cache_key] = fetch_description(j)
                fetched += 1
                if fetched % 5 == 0:
                    time.sleep(0.3)  # gentle rate limiting
            j["description"] = desc_cache[cache_key]

        # ── Step 3: tag each job ─────────────────────────────────────────────
        for j in candidates:
            j["is_new"]    = j["id"] not in prev_map
            j["is_cleared"] = requires_clearance(j)
            j["degree"]    = detect_degree(j)

        # ── Step 4: find removed jobs ────────────────────────────────────────
        current_ids = {j["id"] for j in candidates}
        removed = [j for j in prev_map.values()
                   if j["id"] not in current_ids and j.get("title")]

        new_count = sum(1 for j in candidates if j["is_new"])

        if candidates:
            all_jobs[name] = candidates
            suffix = f"| {fetched} desc fetched" if fetched else ""
            print(f"  {len(candidates)} active | {new_count} new | {len(removed)} removed {suffix}")
        else:
            print(f"  No matches | {len(removed)} removed")

        if removed:
            removed_jobs[name] = removed

        # Save current active matching jobs (title + url preserved for removed tracking)
        seen[name] = [
            {"id": j["id"], "title": j["title"], "url": j.get("url", "")}
            for j in candidates
        ]

    save_desc_cache(desc_cache)
    save_seen(seen)

    total         = sum(len(v) for v in all_jobs.values())
    new_total     = sum(sum(1 for j in v if j["is_new"]) for v in all_jobs.values())
    removed_total = sum(len(v) for v in removed_jobs.values())

    if not all_jobs and not removed_jobs:
        print("No matching jobs found — no email sent.")
        return

    if dry_run or not email_cfg.get("sender") or not email_cfg.get("app_password"):
        print(f"\n--- DRY RUN ({new_total} new / {total} active / {removed_total} removed) ---")
        for company, jobs in all_jobs.items():
            print(f"\n{company}:")
            for j in sorted(jobs, key=lambda x: (not x["is_new"], not x["is_cleared"])):
                b = ("NEW " if j["is_new"] else "") + ("CLR " if j["is_cleared"] else "")
                d = ("ENG" if j["degree"] == "engineering"
                     else "OPEN" if j["degree"] == "non-engineering" else "???")
                loc = f" [{j['location']}]" if j.get("location") else ""
                print(f"  [{b.strip() or '---'}][{d}] {j['title']}{loc}")
        if removed_jobs:
            print("\n-- REMOVED --")
            for co, jobs in removed_jobs.items():
                for j in jobs:
                    print(f"  {co}: {j['title']}")
    else:
        send_email(
            email_cfg["sender"],
            email_cfg["recipient"],
            email_cfg["app_password"],
            all_jobs, removed_jobs,
            new_total, total, removed_total,
        )


if __name__ == "__main__":
    main()
