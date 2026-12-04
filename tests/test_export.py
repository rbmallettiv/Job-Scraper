"""Data export: every job, company and run as CSV/JSON, login required."""
import csv
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app.database as database  # noqa: E402

_DB = os.path.join(tempfile.mkdtemp(), "export.db")
database.DB_PATH = _DB

from fastapi.testclient import TestClient  # noqa: E402

from app.auth import hash_password  # noqa: E402
from app.database import get_conn, init_db, set_setting  # noqa: E402
from app.main import app  # noqa: E402


class TestExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        database.DB_PATH = _DB
        init_db()
        set_setting("admin_password_hash", hash_password("review"))
        with get_conn() as c:
            c.execute("INSERT INTO companies (name, url, health) VALUES ('Anduril Industries', 'https://a.example/x', 'Strong')")
            cid = c.execute("SELECT id FROM companies").fetchone()["id"]
            c.execute("INSERT INTO jobs (id, company_id, title, status, ai_score, description, notes, hidden) "
                      "VALUES ('g1', ?, 'Deployment Lead', 'active', 82, 'Lead deployments — field work.', 'Called Kara', 0)", (cid,))
            c.execute("INSERT INTO jobs (id, company_id, title, status, hidden) VALUES ('g2', ?, 'Old role', 'removed', 1)", (cid,))
            c.execute("INSERT INTO runs (finished_at, jobs_total, jobs_new) VALUES ('2026-11-17 15:00:00', 2, 1)")
        cls.client = TestClient(app)
        cls.anon = TestClient(app)
        assert cls.client.post("/login", data={"password": "review"}, follow_redirects=False).status_code == 303

    def test_requires_login(self):
        self.assertEqual(self.anon.get("/export/jobs.csv", follow_redirects=False).status_code, 303)
        self.assertEqual(self.anon.get("/export/all.zip", follow_redirects=False).status_code, 303)

    def test_jobs_csv_has_every_job_including_removed_and_hidden(self):
        r = self.client.get("/export/jobs.csv")
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r.headers["content-disposition"])
        text = r.content.decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual({row["id"] for row in rows}, {"g1", "g2"})
        g1 = next(row for row in rows if row["id"] == "g1")
        self.assertEqual((g1["company"], g1["ai_score"], g1["notes"], g1["description"]),
                         ("Anduril Industries", "82", "Called Kara", "Lead deployments — field work."))
        g2 = next(row for row in rows if row["id"] == "g2")
        self.assertEqual((g2["status"], g2["hidden"], g2["ai_score"]), ("removed", "1", ""))

    def test_json_and_zip(self):
        data = self.client.get("/export/jobs.json").json()
        self.assertEqual(len(data), 2)
        self.assertEqual(data[0]["company"], "Anduril Industries")
        r = self.client.get("/export/all.zip")
        self.assertEqual(r.headers["content-type"], "application/zip")
        with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
            self.assertEqual(set(zf.namelist()), {"jobs.csv", "jobs.json", "companies.csv", "runs.csv", "README.txt"})
            companies = list(csv.DictReader(io.StringIO(zf.read("companies.csv").decode("utf-8-sig"))))
            self.assertEqual(companies[0]["health"], "Strong")
            runs = list(csv.DictReader(io.StringIO(zf.read("runs.csv").decode("utf-8-sig"))))
            self.assertEqual(runs[0]["jobs_new"], "1")
            self.assertEqual(len(json.loads(zf.read("jobs.json"))), 2)

    def test_unknown_table(self):
        self.assertEqual(self.client.get("/export/secrets.csv").status_code, 404)


if __name__ == "__main__":
    unittest.main()
