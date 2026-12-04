"""One-time migration: import config.yaml + existing JSON state into SQLite.
Safe to re-run — uses INSERT OR IGNORE."""
import json
import os
import yaml
from app.database import init_db, get_conn, set_setting


def main():
    init_db()
    print(f"DB initialized")

    # ── Load config.yaml ────────────────────────────────────────────────
    # A fresh clone has no config.yaml: start empty and set things up in the app.
    config = {}
    if os.path.exists("config.yaml"):
        with open("config.yaml") as f:
            config = yaml.safe_load(f) or {}

    with get_conn() as c:
        # Companies
        for co in config.get("companies", []):
            c.execute(
                "INSERT OR IGNORE INTO companies (name, url, ignore_location_filter, enabled) "
                "VALUES (?, ?, ?, 1)",
                (co["name"], co["url"], int(co.get("ignore_location_filter", False))),
            )
        n_companies = c.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
        print(f"Companies: {n_companies}")

        # Keywords (groups: 'include')
        for group in config.get("keyword_groups", []):
            for term in group:
                c.execute(
                    "INSERT OR IGNORE INTO keywords (group_name, term, enabled) VALUES ('include', ?, 1)",
                    (term,),
                )
        n_keywords = c.execute("SELECT COUNT(*) FROM keywords").fetchone()[0]
        print(f"Keywords: {n_keywords}")

        # Exclusions
        for cat, key in [("title", "exclude_title_terms"), ("seniority", "exclude_seniority")]:
            for term in config.get(key, []):
                c.execute(
                    "INSERT OR IGNORE INTO exclusions (category, term, enabled) VALUES (?, ?, 1)",
                    (cat, term),
                )
        n_excl = c.execute("SELECT COUNT(*) FROM exclusions").fetchone()[0]
        print(f"Exclusions: {n_excl}")

        # Locations
        for term in config.get("location_filter", []):
            c.execute(
                "INSERT OR IGNORE INTO locations (term, region, enabled) VALUES (?, '', 1)",
                (term,),
            )
        n_loc = c.execute("SELECT COUNT(*) FROM locations").fetchone()[0]
        print(f"Locations: {n_loc}")

    # ── Email settings ──────────────────────────────────────────────────
    email = config.get("email", {})
    if email:
        set_setting("email_sender", email.get("sender", ""))
        set_setting("email_recipient", email.get("recipient", ""))
        set_setting("email_app_password", email.get("app_password", ""))
        set_setting("email_enabled", "1")
        set_setting("schedule_hour", "7")
        set_setting("schedule_minute", "0")
        print("Email settings migrated")

    # ── Set initial admin password if not yet set ───────────────────────
    from app.auth import hash_password
    existing_pw = c.execute  # not used here
    with get_conn() as c:
        row = c.execute("SELECT value FROM settings WHERE key = 'admin_password_hash'").fetchone()
    if not row:
        # Default password — change immediately after first login
        default_pw = "changeme"
        set_setting("admin_password_hash", hash_password(default_pw))
        print(f"\n*** Default password: '{default_pw}' — CHANGE THIS after first login ***\n")

    # ── Import previously-seen jobs and description cache ───────────────
    if os.path.exists("seen_jobs.json"):
        with open("seen_jobs.json") as f:
            seen = json.load(f)
        with get_conn() as c:
            for company_name, jobs in seen.items():
                row = c.execute("SELECT id FROM companies WHERE name = ?", (company_name,)).fetchone()
                if not row:
                    continue
                company_id = row["id"]
                for j in jobs:
                    if isinstance(j, str):
                        continue  # old format
                    c.execute(
                        "INSERT OR IGNORE INTO jobs (id, company_id, title, url, status) "
                        "VALUES (?, ?, ?, ?, 'active')",
                        (j["id"], company_id, j.get("title", ""), j.get("url", "")),
                    )
        n_jobs = 0
        with get_conn() as c:
            n_jobs = c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        print(f"Jobs imported: {n_jobs}")

    if os.path.exists("desc_cache.json"):
        with open("desc_cache.json") as f:
            cache = json.load(f)
        with get_conn() as c:
            for k, v in cache.items():
                c.execute(
                    "INSERT OR IGNORE INTO desc_cache (cache_key, description) VALUES (?, ?)",
                    (k, v),
                )
        with get_conn() as c:
            n = c.execute("SELECT COUNT(*) FROM desc_cache").fetchone()[0]
        print(f"Description cache: {n}")

    print("\nMigration complete.")


if __name__ == "__main__":
    main()
