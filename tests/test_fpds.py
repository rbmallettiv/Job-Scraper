"""FPDS feed parser + summary tests. Offline: uses a saved page of Epirus records.

Run:  python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fpds import parse_feed, summarize, FPDS_LINE_PREFIX, merge_contracts_text  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "fpds_epirus_page.xml")


class TestParseFeed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FIXTURE, encoding="utf-8") as f:
            cls.records, cls.next_url = parse_feed(f.read())

    def test_parses_every_entry(self):
        self.assertEqual(len(self.records), 10)

    def test_next_page_link_is_unescaped(self):
        self.assertTrue(self.next_url.endswith("start=20"))
        self.assertNotIn("&amp;", self.next_url)

    def test_ota_idv_record(self):
        r = next(r for r in self.records if r["piid"] == "W50RAJ2590005")
        self.assertEqual(r["kind"], "ota_idv")
        self.assertEqual(r["signed"], "2025-11-20")
        self.assertAlmostEqual(r["obligated"], 11886343.08)
        self.assertEqual(r["agreement"], "PROTOTYPE")
        self.assertEqual(r["description"], "IFPC-HPM GEN 2 PROTOTYPES")
        self.assertEqual(r["uei"], "JJKVLHAMFJT9")
        self.assertTrue(r["agency"])

    def test_sbir_and_sttr_codes(self):
        codes = {r["piid"]: r["sbir"] for r in self.records}
        self.assertEqual(codes["FA873019P0038"], "SR1")
        self.assertEqual(codes["M6785419P6622"], "ST1")
        self.assertEqual(codes["N0001421C1115"], "")

    def test_kinds(self):
        kinds = {r["piid"]: r["kind"] for r in self.records}
        self.assertEqual(kinds["N000142290017"], "ota")
        self.assertEqual(kinds["FA873019P0038"], "contract")


class TestSummarize(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FIXTURE, encoding="utf-8") as f:
            cls.records, _ = parse_feed(f.read())

    def test_window_excludes_old_actions(self):
        s = summarize(self.records, since="2021-10-01", today="2026-10-05")
        # In-window obligations: 11,886,343.08 (IFPC-HPM) + 734,117 (DARPA OT IDV)
        self.assertIn("$12.6M obligated", s)

    def test_mentions_largest_ota(self):
        s = summarize(self.records, since="2021-10-01", today="2026-10-05")
        self.assertIn("ifpc-hpm gen 2 prototypes", s.lower())
        self.assertIn("IFPC-HPM", s)
        self.assertIn("Nov 2025", s)
        self.assertIn("prototype", s)

    def test_sbir_counts_cover_all_years(self):
        s = summarize(self.records, since="2021-10-01", today="2026-10-05")
        self.assertIn("SBIR/STTR", s)
        self.assertIn("Phase I ×2", s)

    def test_prefix_and_empty(self):
        s = summarize(self.records, since="2021-10-01", today="2026-10-05")
        self.assertTrue(s.startswith(FPDS_LINE_PREFIX))
        self.assertIn("no FPDS awards", summarize([], since="2021-10-01", today="2026-10-05"))


class TestMergeContractsText(unittest.TestCase):
    def test_appends_when_absent(self):
        out = merge_contracts_text("Announced: $99M Army IDIQ.", "FPDS since Oct 2021 (auto, Oct 5): x")
        self.assertEqual(out, "Announced: $99M Army IDIQ.\nFPDS since Oct 2021 (auto, Oct 5): x")

    def test_replaces_previous_fpds_line(self):
        old = "Announced: $99M.\nFPDS since Oct 2021 (auto, Sep 1): old numbers"
        out = merge_contracts_text(old, "FPDS since Oct 2021 (auto, Oct 5): new")
        self.assertEqual(out, "Announced: $99M.\nFPDS since Oct 2021 (auto, Oct 5): new")

    def test_empty_existing(self):
        self.assertEqual(merge_contracts_text("", "FPDS since Oct 2021 (auto, Oct 5): x"),
                         "FPDS since Oct 2021 (auto, Oct 5): x")


if __name__ == "__main__":
    unittest.main()
