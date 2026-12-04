"""Source health: boards that fail quietly."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app.database as database  # noqa: E402

_DB = os.path.join(tempfile.mkdtemp(), "health.db")
database.DB_PATH = _DB

from app.database import get_conn, init_db  # noqa: E402


class TestNeverMatched(unittest.TestCase):
    def setUp(self):
        database.DB_PATH = _DB
        init_db()
        with get_conn() as c:
            c.execute("DELETE FROM company_runs")
            c.execute("DELETE FROM companies")
            c.execute("INSERT INTO companies (id, name, url) VALUES (1, 'LandingCo', 'https://landing.example/careers')")
            c.execute("INSERT INTO companies (id, name, url) VALUES (2, 'QuietAshby', 'https://jobs.ashbyhq.com/quiet')")

    def _runs(self, n, company_id, raw=81, matched=0):
        with get_conn() as c:
            for _ in range(n):
                run = c.execute("INSERT INTO runs (finished_at) VALUES (CURRENT_TIMESTAMP)").lastrowid
                c.execute("INSERT INTO company_runs (run_id, company_id, raw_count, matched_count) VALUES (?, ?, ?, ?)",
                          (run, company_id, raw, matched))
        return run

    def _warnings(self, run):
        from app.scraper_runner import _compute_source_warnings
        return _compute_source_warnings(run)

    def test_landing_page_flagged_weekly_after_two_weeks(self):
        self.assertEqual(self._warnings(self._runs(13, 1)), [])
        w = self._warnings(self._runs(1, 1))
        self.assertEqual(len(w), 1)
        self.assertIn("LandingCo", w[0])
        self.assertIn("81 links", w[0])
        self.assertEqual(self._warnings(self._runs(1, 1)), [])          # run 15: quiet
        self.assertEqual(len(self._warnings(self._runs(6, 1))), 1)       # run 21: weekly reminder

    def test_one_match_resets_the_streak(self):
        self._runs(10, 1)
        self._runs(1, 1, matched=2)
        self.assertEqual(self._warnings(self._runs(13, 1)), [])

    def test_real_job_board_with_no_matches_stays_quiet(self):
        self.assertEqual(self._warnings(self._runs(14, 2, raw=30)), [])


if __name__ == "__main__":
    unittest.main()
