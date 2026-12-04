"""Parser + filter unit tests. Pure-offline: no network, no DB file.

Run:  python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scraper import (  # noqa: E402
    parse_phenom_html, _parse_html_jobs, _icims_extract_jobs, detect_platform,
    parse_dover_jobs,
)
from app.scraper_runner import (  # noqa: E402
    _parse_salary_range, matches_keywords, matches_location, is_excluded,
    job_key, KEYWORD_SEARCHED_PLATFORMS, passes_title_filters, parse_extra_keywords,
)

KW = ["product manager", "program manager", "product owner", "deployment",
      "mission operations", "solutions architect", "forward deployed"]
LOCS = ["san diego", "los angeles", "el segundo", "costa mesa", "remote"]
EXCL_TITLE = ["recruiter", "npi", "production"]
EXCL_SENIOR = ["director", " vp ", "intern"]


class TestSalaryParser(unittest.TestCase):
    def test_k_range(self):
        self.assertEqual(_parse_salary_range("Pay: $120K–$160K DOE"), (120000, 160000))

    def test_full_range_with_commas(self):
        self.assertEqual(
            _parse_salary_range("salary $120,000 - $160,000 per year"),
            (120000, 160000))

    def test_to_separator(self):
        self.assertEqual(_parse_salary_range("$120k to $160k"), (120000, 160000))

    def test_single_value(self):
        self.assertEqual(_parse_salary_range("comp about $130k base"), (130000, 130000))

    def test_no_salary(self):
        self.assertEqual(_parse_salary_range("Competitive compensation"), (None, None))

    def test_empty(self):
        self.assertEqual(_parse_salary_range(""), (None, None))

    def test_absurd_values_rejected(self):
        self.assertEqual(_parse_salary_range("$5 - $10"), (None, None))


class TestFilters(unittest.TestCase):
    def _job(self, title, location=""):
        return {"title": title, "location": location, "description": ""}

    def test_keyword_match_title_only(self):
        self.assertTrue(matches_keywords(self._job("Senior Product Manager"), KW))
        self.assertFalse(matches_keywords(self._job("Avionics Engineer"), KW))

    def test_location_substring(self):
        self.assertTrue(matches_location(self._job("x", "San Diego, California"), LOCS))
        self.assertFalse(matches_location(self._job("x", "Dallas, Texas"), LOCS))

    def test_location_ignore_flag(self):
        self.assertTrue(matches_location(self._job("x", "Dallas, Texas"), LOCS, ignore=True))

    def test_exclusion_seniority(self):
        self.assertTrue(is_excluded(self._job("Director of Program Management"),
                                    EXCL_TITLE, EXCL_SENIOR))

    def test_exclusion_title_term(self):
        self.assertTrue(is_excluded(self._job("Technical Recruiter"),
                                    EXCL_TITLE, EXCL_SENIOR))

    def test_manufacturing_pm_not_excluded(self):
        # Regression: the 'manufacturing' exclusion used to kill this title.
        # It is now disabled in prod; assert a plain PM title survives the
        # remaining exclusion terms.
        self.assertFalse(is_excluded(
            self._job("Senior Product Manager, Expeditionary Manufacturing"),
            EXCL_TITLE, EXCL_SENIOR))


class TestCompanyExceptions(unittest.TestCase):
    def _passes(self, title, extra=(), ignore=False):
        return passes_title_filters({"title": title}, KW, EXCL_TITLE, EXCL_SENIOR,
                                    extra, ignore)

    def test_no_exceptions_behaves_like_global_rules(self):
        self.assertTrue(self._passes("Program Manager"))
        self.assertFalse(self._passes("Avionics Engineer"))
        self.assertFalse(self._passes("Director, Program Management"))

    def test_extra_keyword_adds_title(self):
        self.assertTrue(self._passes("Head of Mission Success", extra=["mission success"]))
        self.assertFalse(self._passes("Head of Mission Success"))

    def test_extra_keyword_overrides_exclusion(self):
        self.assertTrue(self._passes("Growth Director - U.S. Marine Corps",
                                     extra=["growth"]))

    def test_global_keyword_still_excluded_despite_extras(self):
        # Extras only rescue titles that match the extras themselves
        self.assertFalse(self._passes("Director, Program Management", extra=["growth"]))

    def test_ignore_keywords_passes_everything(self):
        self.assertTrue(self._passes("Avionics Engineer", ignore=True))
        self.assertTrue(self._passes("Technical Recruiter", ignore=True))

    def test_parse_extra_keywords(self):
        self.assertEqual(parse_extra_keywords(" growth, mission success ,, marine "),
                         ["growth", "mission success", "marine"])
        self.assertEqual(parse_extra_keywords(""), [])
        self.assertEqual(parse_extra_keywords(None), [])


class TestJobKey(unittest.TestCase):
    def test_plain_platform(self):
        self.assertEqual(job_key({"_platform": "greenhouse", "id": "123"}),
                         "greenhouse_123")

    def test_namespaced_platform(self):
        self.assertEqual(
            job_key({"_platform": "workday", "_ns": "gdit", "id": "RQ212452"}),
            "workday_gdit_RQ212452")

    def test_cross_company_collision_resolved(self):
        a = job_key({"_platform": "phenom", "_ns": "boeing", "id": "961659"})
        b = job_key({"_platform": "phenom", "_ns": "lockheedmartinjobs", "id": "961659"})
        self.assertNotEqual(a, b)

    def test_grace_platform_list(self):
        self.assertIn("workday", KEYWORD_SEARCHED_PLATFORMS)
        self.assertIn("phenom", KEYWORD_SEARCHED_PLATFORMS)
        self.assertIn("brassring", KEYWORD_SEARCHED_PLATFORMS)


class TestPhenomParser(unittest.TestCase):
    FIXTURE = """
    <section id="search-results-list"><ul>
      <li>
        <a href="/job/long-beach/senior-test-program-manager/185/96123456" data-job-id="1">
          Senior Test Program Manager</a>
        <span class="job-location">Long Beach, California</span>
      </li>
      <li>
        <a href="/job/springfield/senior-program-manager/185/96165960144">
          Senior Program Manager</a>
        <span class="job-location">Springfield, Virginia</span>
      </li>
      <li><a href="/about-us">Not a job link</a></li>
    </ul></section>
    """

    def test_parses_cards(self):
        rows = parse_phenom_html(self.FIXTURE, "https://jobs.boeing.com", "boeing")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["title"], "Senior Test Program Manager")
        self.assertEqual(rows[0]["location"], "Long Beach, California")
        self.assertEqual(rows[0]["_ns"], "boeing")
        self.assertTrue(rows[0]["url"].startswith("https://jobs.boeing.com/job/"))

    def test_id_is_longest_digit_run(self):
        rows = parse_phenom_html(self.FIXTURE, "https://jobs.boeing.com", "boeing")
        self.assertEqual(rows[1]["id"], "96165960144")

    def test_location_falls_back_to_slug(self):
        html = '<a href="/job/el-segundo/pm/185/9600001">PM</a>'
        rows = parse_phenom_html(html, "https://jobs.boeing.com", "boeing")
        self.assertEqual(rows[0]["location"], "el segundo")

    def test_empty_page(self):
        self.assertEqual(parse_phenom_html("<html><body></body></html>",
                                           "https://x.com", "x"), [])


class TestIcimsExtractor(unittest.TestCase):
    FIXTURE = (
        "Job Locations\nUS-CA-San Diego\nTitle\nSenior Program Manager\n"
        "Own delivery of autonomy programs.\nCategory Program Management ID 2026-4411\n"
        "Job Locations\nUS-CA-Poway\nTitle\nProduct Owner\n"
        "Drive roadmap.\nCategory Product ID 2026-4412\n"
    )

    def test_extracts_blocks(self):
        seen = set()
        rows = _icims_extract_jobs(self.FIXTURE, "joby", seen)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["title"], "Senior Program Manager")
        self.assertEqual(rows[0]["location"], "US-CA-San Diego")
        self.assertEqual(rows[0]["id"], "2026-4411")

    def test_dedup_across_frames(self):
        seen = set()
        _icims_extract_jobs(self.FIXTURE, "joby", seen)
        rows2 = _icims_extract_jobs(self.FIXTURE, "joby", seen)
        self.assertEqual(rows2, [])


class TestGenericHtmlParser(unittest.TestCase):
    FIXTURE = """
    <div class="job-listing"><h3>Mission Operations Lead</h3>
      <a href="/careers/mission-ops-lead">Apply</a></div>
    <div class="job-listing"><h3>Deployment Strategist</h3>
      <a href="https://x.co/jobs/dep-strat">Apply</a></div>
    <div class="footer-nav">Nothing here</div>
    """

    def test_extracts_job_cards(self):
        rows = _parse_html_jobs(self.FIXTURE, "https://x.co")
        titles = [r["title"] for r in rows]
        self.assertIn("Mission Operations Lead", titles)
        self.assertIn("Deployment Strategist", titles)

    def test_relative_urls_joined(self):
        rows = _parse_html_jobs(self.FIXTURE, "https://x.co")
        row = next(r for r in rows if r["title"] == "Mission Operations Lead")
        self.assertEqual(row["url"], "https://x.co/careers/mission-ops-lead")


class TestPlatformDetection(unittest.TestCase):
    CASES = [
        ("https://boards.greenhouse.io/andurilindustries", "greenhouse"),
        ("https://jobs.lever.co/shieldai", "lever"),
        ("https://jobs.ashbyhq.com/saronic", "ashby"),
        ("https://gdit.wd5.myworkdayjobs.com/External_Career_Site", "workday"),
        ("https://sjobs.brassring.com/TGnewUI/Search/Home/Home?partnerid=25539&siteid=5313", "brassring"),
        ("https://jobs.gem.com/firestorm", "gem"),
        ("https://jobs.boeing.com", "phenom"),
        ("https://careers.l3harris.com/en", "phenom"),
        ("https://www.careers-page.com/castelion-corporation", "manatal"),
        ("https://ats.rippling.com/boom-supersonic/jobs", "rippling"),
        ("https://app.dover.com/jobs/ulysses-careers", "dover"),
        ("https://www.example.com/careers", "generic"),
    ]

    def test_detection(self):
        for url, expected in self.CASES:
            self.assertEqual(detect_platform(url), expected, url)


class TestDoverParser(unittest.TestCase):
    # Trimmed from app.dover.com/api/v1/careers-page/{id}/jobs (2026-10-02)
    RESULTS = [
        {"id": "c3f96b3f-da3d-41da-93e9-cf5b645f161c", "title": "Technical Operations ",
         "locations": [{"location_type": "IN_OFFICE", "name": "San Francisco, CA",
                        "location_option": {"display_name": "San Francisco, CA"}}],
         "workplace_type": "ONSITE", "is_published": True, "is_sample": False},
        {"id": "aaaa-remote", "title": "Program Manager",
         "locations": [], "workplace_type": "REMOTE", "is_published": True, "is_sample": False},
        {"id": "bbbb-draft", "title": "Unpublished", "locations": [],
         "workplace_type": "ONSITE", "is_published": False, "is_sample": False},
        {"id": "cccc-sample", "title": "Sample Job", "locations": [],
         "workplace_type": "ONSITE", "is_published": True, "is_sample": True},
    ]

    def test_parses_published_jobs_only(self):
        jobs = parse_dover_jobs(self.RESULTS, "Ulysses Inc.")
        self.assertEqual([j["title"] for j in jobs], ["Technical Operations", "Program Manager"])

    def test_fields(self):
        j = parse_dover_jobs(self.RESULTS, "Ulysses Inc.")[0]
        self.assertEqual(j["id"], "c3f96b3f-da3d-41da-93e9-cf5b645f161c")
        self.assertEqual(j["location"], "San Francisco, CA")
        self.assertEqual(j["_platform"], "dover")
        self.assertEqual(j["url"], "https://app.dover.com/apply/Ulysses%20Inc./"
                                   "c3f96b3f-da3d-41da-93e9-cf5b645f161c")

    def test_remote_workplace_without_locations(self):
        self.assertEqual(parse_dover_jobs(self.RESULTS, "Ulysses Inc.")[1]["location"], "Remote")


if __name__ == "__main__":
    unittest.main()


class TestBrassRingTitle(unittest.TestCase):
    def test_posting_name_with_grade(self):
        from scraper import brassring_title
        self.assertEqual(brassring_title({"jobtitle": "Project Manager II", "formtext8": "Project Manager - Belgium"}),
                         "Project Manager - Belgium (Project Manager II)")

    def test_grade_already_in_name_or_missing(self):
        from scraper import brassring_title
        self.assertEqual(brassring_title({"jobtitle": "UAV Pilot IV", "formtext8": "GA-F Deployable UAV Pilot IV"}),
                         "GA-F Deployable UAV Pilot IV")
        self.assertEqual(brassring_title({"jobtitle": "Program Manager III", "formtext8": ""}), "Program Manager III")
        self.assertEqual(brassring_title({"jobtitle": "Project Manager", "formtext8": "project manager"}), "Project Manager")
        self.assertEqual(brassring_title({"jobtitle": "Program Planning &amp; OPS Manager II",
                                          "formtext8": "Business Operations &amp; Administration Manager"}),
                         "Business Operations & Administration Manager (Program Planning & OPS Manager II)")


class TestBrassRingDetail(unittest.TestCase):
    PAGE = ('<input id="preLoadJSON" type="hidden" value="{&quot;JobDetailQuestions&quot;:['
            '{&quot;QuestionName&quot;:&quot;Job Qualifications&quot;,&quot;AnswerValue&quot;:'
            '&quot;\\u003cul\\u003e\\u003cli\\u003eTypically requires nine\\u0026nbsp;or more years'
            ' of program administration experience.\\u003c/li\\u003e\\u003c/ul\\u003e&quot;},'
            '{&quot;QuestionName&quot;:&quot;Pay Range Low&quot;,&quot;AnswerValue&quot;:&quot;99,500&quot;},'
            '{&quot;QuestionName&quot;:&quot;Pay Range High&quot;,&quot;AnswerValue&quot;:&quot;170,750&quot;},'
            '{&quot;QuestionName&quot;:&quot;Travel Percentage Required&quot;,&quot;AnswerValue&quot;:&quot;0% - 25%&quot;}'
            ']}">')

    def test_fields_and_description(self):
        from scraper import brassring_description, brassring_detail_fields
        fields = brassring_detail_fields(self.PAGE)
        self.assertIn("nine", fields["job qualifications"])
        self.assertEqual((fields["pay range low"], fields["pay range high"]), ("99,500", "170,750"))
        text = brassring_description("<p>Manage the Army program.</p>", fields)
        self.assertIn("Manage the Army program.", text)
        self.assertIn("Job Qualifications:", text)
        self.assertIn("nine or more years", text.replace("\xa0", " "))
        self.assertIn("$99,500 - $170,750", text)
        self.assertIn("Travel required: 0% - 25%", text)


class TestEscapedHtmlAndPay(unittest.TestCase):
    def test_greenhouse_escaped_body_and_em_dash_pay(self):
        from scraper import html_to_text
        from app.scraper_runner import _parse_salary_range
        body = ('&lt;div class=&quot;pay-range&quot;&gt;&lt;span&gt;$147,000&lt;/span&gt;'
                '&lt;span class=&quot;divider&quot;&gt;&amp;mdash;&lt;/span&gt;&lt;span&gt;$196,000 USD&lt;/span&gt;&lt;/div&gt;')
        text = html_to_text(body)
        self.assertNotIn("<span", text)
        self.assertEqual(_parse_salary_range(text), (147000, 196000))

    def test_plain_html_unchanged(self):
        from scraper import html_to_text
        self.assertEqual(html_to_text("<p>Lead <b>deployments</b>.</p>"), "Lead deployments .")
