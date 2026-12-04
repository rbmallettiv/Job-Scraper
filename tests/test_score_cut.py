"""Low-score cut: jobs scoring under AI_SCORE_CUTOFF are hidden automatically,
unless the user has starred or is tracking them; a later re-score at or above
the cutoff restores auto-cut jobs but never un-hides a manual hide."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app.database as database  # noqa: E402
from app.database import init_db, get_conn  # noqa: E402
from app.scraper_runner import save_score, AI_SCORE_CUTOFF  # noqa: E402

# Another test module may have imported app.database first, binding DB_PATH to
# the real local DB; get_conn reads the module global, so redirect it here.
database.DB_PATH = os.path.join(tempfile.mkdtemp(), "cut.db")


class TestScoreCut(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        with get_conn() as c:
            c.execute("INSERT INTO companies (name, url) VALUES ('X', 'https://jobs.lever.co/x')")
            cls.cid = c.execute("SELECT id FROM companies").fetchone()[0]

    def _job(self, jid, title="Program Manager", **cols):
        with get_conn() as c:
            c.execute("INSERT INTO jobs (id, company_id, title) VALUES (?, ?, ?)", (jid, self.cid, title))
            for k, v in cols.items():
                c.execute(f"UPDATE jobs SET {k} = ? WHERE id = ?", (v, jid))

    def _row(self, jid):
        with get_conn() as c:
            return dict(c.execute("SELECT ai_score, hidden, auto_cut FROM jobs WHERE id = ?", (jid,)).fetchone())

    def _score(self, jid, score):
        with get_conn() as c:
            save_score(c, jid, score, "s", 0, [])

    def test_cutoff_is_35(self):
        self.assertEqual(AI_SCORE_CUTOFF, 35)

    def test_low_score_is_cut(self):
        self._job("low")
        self._score("low", 30)
        self.assertEqual(self._row("low"), {"ai_score": 30, "hidden": 1, "auto_cut": 1})

    def test_score_at_cutoff_stays(self):
        self._job("edge")
        self._score("edge", 35)
        self.assertEqual(self._row("edge")["hidden"], 0)

    def test_starred_and_tracked_are_protected(self):
        self._job("star", starred=1)
        self._job("track", app_status="applied")
        self._score("star", 5)
        self._score("track", 5)
        self.assertEqual(self._row("star")["hidden"], 0)
        self.assertEqual(self._row("track")["hidden"], 0)

    def test_cleared_jobs_are_exempt(self):
        self._job("cleared", is_cleared=1)
        self._score("cleared", 10)
        self.assertEqual(self._row("cleared")["hidden"], 0)

    def test_cleared_engineering_roles_are_not_exempt(self):
        for jid, title in (("eng1", "Forward Deployed Engineer (TS/SCI)"),
                           ("eng2", "Senior Full-Stack SWE, ArsenalOS"),
                           ("eng3", "Software Engineering Manager")):
            self._job(jid, title=title, is_cleared=1)
            self._score(jid, 10)
            self.assertEqual(self._row(jid)["hidden"], 1, title)

    def test_cleared_job_previously_cut_is_restored_on_rescore(self):
        self._job("was_cut", is_cleared=1, hidden=1, auto_cut=1)
        self._score("was_cut", 10)
        self.assertEqual(self._row("was_cut"), {"ai_score": 10, "hidden": 0, "auto_cut": 0})

    def test_rescore_restores_auto_cut(self):
        self._job("back")
        self._score("back", 10)
        self._score("back", 55)
        self.assertEqual(self._row("back"), {"ai_score": 55, "hidden": 0, "auto_cut": 0})

    def test_rescore_never_unhides_manual_hide(self):
        self._job("manual", hidden=1)
        self._score("manual", 80)
        self.assertEqual(self._row("manual")["hidden"], 1)


if __name__ == "__main__":
    unittest.main()
