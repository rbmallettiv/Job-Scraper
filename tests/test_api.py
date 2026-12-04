"""JSON API behind the redesigned dashboard (/next): payload shape, the
description-derived fields, auth, and the write endpoints."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app.database as database  # noqa: E402

_DB = os.path.join(tempfile.mkdtemp(), "api.db")
database.DB_PATH = _DB

from fastapi.testclient import TestClient  # noqa: E402

from app.api import (clearance_level, excerpt, role_excerpt, shared_lines,  # noqa: E402
                     travel_percent, weekly_actions)
from app.auth import hash_password  # noqa: E402
from app.database import get_conn, init_db, set_setting  # noqa: E402
from app.main import app  # noqa: E402


class TestDerivedFields(unittest.TestCase):
    def test_clearance_active(self):
        self.assertEqual(clearance_level("Active TS/SCI clearance required.", 1), "active")
        self.assertEqual(
            clearance_level("Currently possesses and is able to maintain an active U.S. Secret security clearance", 1),
            "active")

    def test_clearance_eligible(self):
        self.assertEqual(
            clearance_level("Eligible to obtain and maintain an active U.S. Secret security clearance", 1),
            "eligible")
        self.assertEqual(clearance_level("Must be able to obtain a Secret Clearance.", 1), "eligible")

    def test_clearance_flag_without_detail_is_eligible(self):
        self.assertEqual(clearance_level("Security clearance is part of this job.", 1), "eligible")

    def test_clearance_nice_to_have_is_not_a_requirement(self):
        self.assertEqual(
            clearance_level("An active Secret or TS/SCI clearance is a nice to have for this role", 0), "none")

    def test_clearance_reads_html_list_items_separately(self):
        html = "<ul><li>Active Top Secret clearance</li><li>Ability to obtain a passport</li></ul>"
        self.assertEqual(clearance_level(html, 1), "active")

    def test_excerpt_skips_text_shared_across_a_companys_postings(self):
        about = "<p>Acme is a defense technology company with a mission to transform everything.</p>"
        posts = [about + f"<p>Role {i}: run flight test operations at the range.</p>" for i in range(3)]
        shared = shared_lines(posts)
        self.assertEqual(role_excerpt(posts[0], shared), "Role 0: run flight test operations at the range.")
        self.assertEqual(shared_lines(posts[:2]), set())

    def test_clearance_none(self):
        self.assertEqual(clearance_level("We build drones.", 0), "none")

    def test_travel_percent(self):
        self.assertEqual(travel_percent("Willing to travel up to 60% of the time"), 60)
        self.assertEqual(travel_percent("Ability to travel up to 20%"), 20)
        self.assertEqual(travel_percent("50% travel: Hazard Zones for ~35%, other travel for ~15%"), 50)
        self.assertIsNone(travel_percent("Travel as needed."))
        self.assertIsNone(travel_percent("401(k) match up to 100%."))

    def test_excerpt_cuts_on_a_word(self):
        text = "Lead deployments across customer sites. " * 30
        out = excerpt(text, 100)
        self.assertLessEqual(len(out), 101)
        self.assertTrue(out.endswith("…"))
        self.assertEqual(excerpt("Short.", 100), "Short.")
        self.assertEqual(excerpt(None, 100), "")

    def test_weekly_actions_buckets_oldest_first(self):
        today = date(2026, 11, 10)
        dates = [today.isoformat(), (today - timedelta(days=3)).isoformat(),
                 (today - timedelta(days=8)).isoformat(), (today - timedelta(days=55)).isoformat(),
                 (today - timedelta(days=90)).isoformat(), None, "garbage"]
        self.assertEqual(weekly_actions(dates, today), [1, 0, 0, 0, 0, 0, 1, 2])


class TestDashboardApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        database.DB_PATH = _DB
        init_db()
        set_setting("admin_password_hash", hash_password("review"))
        set_setting("weekly_app_goal", "5")
        set_setting("eas_date", "2027-04-23")
        today = date.today()
        with get_conn() as c:
            c.execute("INSERT INTO companies (name, url, health, health_note) VALUES "
                      "('Anduril Industries', 'https://boards.greenhouse.io/a', 'Strong', '31 roles open')")
            c.execute("INSERT INTO companies (name, url, category) VALUES ('Northrop', 'https://n.example/x', 'prime')")
            ids = {r["name"]: r["id"] for r in c.execute("SELECT id, name FROM companies")}

            def job(jid, company, title, score, **cols):
                c.execute("INSERT INTO jobs (id, company_id, title, status, ai_score, ai_summary, location, description) "
                          "VALUES (?, ?, ?, 'active', ?, 'Strong fit.', 'Costa Mesa, CA', ?)",
                          (jid, ids[company], title, score,
                           "Eligible to obtain a Secret clearance. Ability to travel up to 20%."))
                for k, v in cols.items():
                    c.execute(f"UPDATE jobs SET {k} = ? WHERE id = ?", (v, jid))

            job("a1", "Anduril Industries", "Deployment Operations Manager", 84, is_cleared=1,
                salary_min=147000, salary_max=196000, starred=1)
            job("a2", "Anduril Industries", "Hidden role", 70, hidden=1)
            job("a3", "Anduril Industries", "Unscored role", None)
            job("a4", "Anduril Industries", "Closed but applied", 80, status="removed",
                app_status="rejected", applied_at=(today - timedelta(days=2)).isoformat())
            job("a5", "Anduril Industries", "Closed and untracked", 80, status="removed")
            job("a6", "Anduril Industries", "Applied before it was scored", None, status="removed",
                app_status="applied", applied_at=(today - timedelta(days=10)).isoformat())
            job("p1", "Northrop", "Prime role", 90)
            c.execute("INSERT INTO recruiters (name, company, notes, last_contacted) VALUES "
                      "('Kara L', 'Anduril Industries', 'Same squadron', ?)", (today.isoformat(),))
        cls.client = TestClient(app)
        cls.anon = TestClient(app)
        assert cls.client.post("/login", data={"password": "review"},
                               follow_redirects=False).status_code in (302, 303)

    def test_requires_login_with_json_401(self):
        r = self.anon.get("/api/dashboard", follow_redirects=False)
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.anon.post("/api/jobs/a1/status", json={"status": "applied"}).status_code, 401)

    def test_dashboard_lists_visible_scored_jobs_and_tracked_closed_ones(self):
        data = self.client.get("/api/dashboard").json()
        by_id = {j["id"]: j for j in data["jobs"]}
        self.assertEqual(set(by_id), {"a1", "a4", "a6"})
        self.assertIsNone(by_id["a6"]["match"])
        self.assertEqual(by_id["a6"]["stage"], 1)
        a1 = by_id["a1"]
        self.assertEqual((a1["company"], a1["match"], a1["clearance"], a1["travel"]),
                         ("Anduril Industries", 84, "eligible", 20))
        self.assertEqual((a1["salaryMin"], a1["salaryMax"], a1["saved"], a1["closed"]),
                         (147000, 196000, True, False))
        self.assertEqual(a1["summary"], "Strong fit.")
        self.assertIsNone(a1["eligibility"])
        self.assertTrue(by_id["a4"]["closed"])
        self.assertEqual(by_id["a4"]["status"], "rejected")

    def test_dashboard_companies_contacts_and_mission(self):
        data = self.client.get("/api/dashboard").json()
        self.assertEqual([c["name"] for c in data["companies"]], ["Anduril Industries"])
        co = data["companies"][0]
        self.assertEqual((co["health"], co["signal"], co["roles"], co["best"], co["contacts"]),
                         ("Strong", "31 roles open", 1, 84, 1))
        self.assertEqual(data["contacts"][0]["name"], "Kara L")
        self.assertTrue(data["contacts"][0]["warm"])
        self.assertEqual(data["mission"], {"done": 1, "goal": 5})
        self.assertEqual(len(data["weeklyActions"]), 8)
        self.assertEqual(data["weeklyActions"][-1], 2)   # one application + one contact this week
        self.assertEqual(data["user"]["availability"], "Available April 2027")

    def test_status_channel_and_saved_writes(self):
        r = self.client.post("/api/jobs/a1/status", json={"status": "screening"})
        self.assertEqual(r.json(), {"status": "screening", "channel": ""})
        with get_conn() as c:
            row = c.execute("SELECT app_status, applied_at, screen_at FROM jobs WHERE id='a1'").fetchone()
        self.assertEqual(row["app_status"], "screening")
        self.assertTrue(row["applied_at"] and row["screen_at"])

        self.assertEqual(self.client.post("/api/jobs/a1/channel", json={"channel": "referral"}).json()["channel"],
                         "referral")
        self.assertEqual(self.client.post("/api/jobs/a1/saved", json={"saved": False}).json(), {"saved": False})
        with get_conn() as c:
            row = c.execute("SELECT app_channel, starred FROM jobs WHERE id='a1'").fetchone()
        self.assertEqual((row["app_channel"], row["starred"]), ("referral", 0))

    def test_eligibility_in_payload(self):
        with get_conn() as c:
            c.execute("UPDATE jobs SET elig_verdict='out_of_reach', elig_required_years=13, "
                      "elig_candidate_years=8, elig_requirements=?, elig_gaps='[]', "
                      "elig_note='5 years short.' WHERE id='a4'", ('["13+ years"]',))
        a4 = next(j for j in self.client.get("/api/dashboard").json()["jobs"] if j["id"] == "a4")
        self.assertEqual(a4["eligibility"], {"verdict": "out_of_reach", "requiredYears": 13,
                                             "candidateYears": 8, "requirements": ["13+ years"],
                                             "gaps": [], "softGaps": [], "note": "5 years short."})

    def test_writes_reject_bad_values_and_unknown_jobs(self):
        self.assertEqual(self.client.post("/api/jobs/a1/status", json={"status": "promoted"}).status_code, 422)
        self.assertEqual(self.client.post("/api/jobs/a1/channel", json={"channel": "smoke"}).status_code, 422)
        self.assertEqual(self.client.post("/api/jobs/nope/status", json={"status": "applied"}).status_code, 404)

    def test_next_page_requires_login(self):
        self.assertEqual(self.anon.get("/next", follow_redirects=False).status_code, 303)

    def test_new_dashboard_is_the_landing_page(self):
        r = self.client.get("/", follow_redirects=False)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/next"))
        r = self.client.post("/login", data={"password": "review"}, follow_redirects=False)
        self.assertEqual(r.headers["location"], "/next")
        self.assertEqual(self.client.get("/classic").status_code, 200)


if __name__ == "__main__":
    unittest.main()
