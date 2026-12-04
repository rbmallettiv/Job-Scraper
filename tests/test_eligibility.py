"""Eligibility verdict: the posting's stated minimums against the candidate."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app.database as database  # noqa: E402

_DB = os.path.join(tempfile.mkdtemp(), "elig.db")
database.DB_PATH = _DB

from app.ai_analyzer import STRETCH_YEARS, eligibility_verdict, requirements_text  # noqa: E402
from app.database import get_conn, init_db, set_setting  # noqa: E402


class TestVerdict(unittest.TestCase):
    def test_years(self):
        self.assertEqual(eligibility_verdict(6, 8, []), "meets")
        self.assertEqual(eligibility_verdict(8, 8, []), "meets")
        self.assertEqual(eligibility_verdict(9, 8, []), "stretch")
        self.assertEqual(eligibility_verdict(11, 8, []), "stretch")          # 3 short
        self.assertEqual(eligibility_verdict(8 + STRETCH_YEARS + 1, 8, []), "out_of_reach")
        self.assertEqual(eligibility_verdict(13, 8, []), "out_of_reach")

    def test_hard_gap_beats_years(self):
        self.assertEqual(eligibility_verdict(6, 10, ["PMP certification required"]), "out_of_reach")

    def test_fixable_gap_is_a_stretch_unless_years_rule_it_out(self):
        self.assertEqual(eligibility_verdict(3, 8, [], soft_gaps=["FAA Part 107"]), "stretch")
        self.assertEqual(eligibility_verdict(None, None, [], requirements_found=False,
                                             soft_gaps=["Engineering or related degree"]), "stretch")
        self.assertEqual(eligibility_verdict(13, 8, [], soft_gaps=["FAA Part 107"]), "out_of_reach")
        self.assertEqual(eligibility_verdict(5, 8, ["Must live in Georgia"], soft_gaps=["Part 107"]), "out_of_reach")

    def test_no_stated_minimum(self):
        self.assertEqual(eligibility_verdict(None, None, []), "meets")
        self.assertEqual(eligibility_verdict(None, None, [], requirements_found=False), "unclear")
        self.assertEqual(eligibility_verdict(11, 8, [], requirements_found=False), "stretch")

    def test_requirements_text_keeps_the_qualifications(self):
        intro = "About Anduril. " * 400                       # ~6,000 chars of boilerplate
        duties = "What you'll do: run deployments. " * 120
        quals = "Required Qualifications: 5+ years of operations experience. Active Secret clearance."
        text = requirements_text(intro + duties + quals, limit=4000)
        self.assertLessEqual(len(text), 4000 + 10)
        self.assertIn("5+ years of operations experience", text)
        self.assertTrue(text.startswith("About Anduril."))
        self.assertEqual(requirements_text("Short posting.", limit=4000), "Short posting.")


class TestRunEligibility(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        database.DB_PATH = _DB
        init_db()
        set_setting("resume_text", "Marine pilot, 8 years.")
        with get_conn() as c:
            c.execute("INSERT INTO companies (name, url) VALUES ('GA', 'https://ga.example/x')")
            cid = c.execute("SELECT id FROM companies").fetchone()["id"]
            for jid, score, hidden in (("v1", 70, 0), ("v2", 50, 0), ("h1", 30, 1), ("u1", None, 0)):
                c.execute("INSERT INTO jobs (id, company_id, title, status, ai_score, hidden) "
                          "VALUES (?, ?, ?, 'active', ?, ?)", (jid, cid, f"Role {jid}", score, hidden))

    def test_checks_only_visible_scored_roles_and_stores_result(self):
        database.DB_PATH = _DB
        from app import scraper_runner
        calls = []

        def fake(resume, linkedin, title, location, desc):
            calls.append(title)
            return {"verdict": "stretch", "required_years": 11, "candidate_years": 8,
                    "requirements": ["11+ years program administration"], "gaps": [],
                    "note": "You are 3 years short."}

        with mock.patch("app.ai_analyzer.ai_configured", return_value=True), \
                mock.patch("app.ai_analyzer.assess_eligibility", side_effect=fake):
            self.assertEqual(scraper_runner.run_eligibility(), 2)
            # best match first; hidden and unscored roles are skipped
            self.assertEqual(calls, ["Role v1", "Role v2"])
            self.assertEqual(scraper_runner.run_eligibility(), 0)     # nothing left to check
        with get_conn() as c:
            row = c.execute("SELECT * FROM jobs WHERE id = 'v1'").fetchone()
        self.assertEqual((row["elig_verdict"], row["elig_required_years"], row["elig_candidate_years"]),
                         ("stretch", 11, 8))
        self.assertIn("11+ years", row["elig_requirements"])


if __name__ == "__main__":
    unittest.main()
