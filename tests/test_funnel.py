"""Application funnel: stage stamping, conversion counts by channel and score
band, and the 'enough data to judge the AI score' flag. Also the new-jobs-only
email filter."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.funnel import (  # noqa: E402
    stage_reached, score_band, funnel_by, readiness, stamp_columns, CHANNELS, is_application,
)
from notifier import new_only  # noqa: E402


def app(status, channel="", score=None, **dates):
    row = {"app_status": status, "app_channel": channel, "ai_score": score,
           "applied_at": None, "screen_at": None, "interview_at": None,
           "offer_at": None, "rejected_at": None}
    row.update(dates)
    return row


class TestStageReached(unittest.TestCase):
    def test_current_status(self):
        self.assertEqual(stage_reached(app("applied", applied_at="2026-11-01")), 1)
        self.assertEqual(stage_reached(app("screening")), 2)
        self.assertEqual(stage_reached(app("interviewing")), 3)
        self.assertEqual(stage_reached(app("offer")), 4)

    def test_rejected_keeps_furthest_stamped_stage(self):
        r = app("rejected", applied_at="2026-10-01", screen_at="2026-10-08",
                rejected_at="2026-10-20")
        self.assertEqual(stage_reached(r), 2)

    def test_rejected_without_dates_still_counts_as_applied(self):
        self.assertEqual(stage_reached(app("rejected")), 1)

    def test_interest_only_is_not_an_application(self):
        self.assertEqual(stage_reached(app("interested")), 0)

    def test_cleared_status_with_stale_date_is_not_an_application(self):
        # Marked Applied by mistake, then cleared: the old date must not count
        self.assertEqual(stage_reached(app("", applied_at="2026-06-18")), 0)
        self.assertEqual(stage_reached(app("interested", applied_at="2026-06-18")), 0)

    def test_withdrawn_after_applying_still_counts(self):
        self.assertEqual(stage_reached(app("passed", applied_at="2026-06-18")), 1)
        self.assertEqual(stage_reached(app("passed")), 0)

    def test_is_application_status(self):
        self.assertTrue(is_application("screening"))
        self.assertFalse(is_application("interested"))
        self.assertFalse(is_application(""))


class TestStampColumns(unittest.TestCase):
    def test_columns_per_status(self):
        self.assertEqual(stamp_columns("applied"), ["applied_at"])
        self.assertEqual(stamp_columns("screening"), ["applied_at", "screen_at"])
        self.assertEqual(stamp_columns("interviewing"),
                         ["applied_at", "screen_at", "interview_at"])
        self.assertEqual(stamp_columns("rejected"), ["applied_at", "rejected_at"])
        self.assertEqual(stamp_columns("interested"), [])
        self.assertEqual(stamp_columns(""), [])


class TestFunnel(unittest.TestCase):
    ROWS = [
        app("rejected", "cold", 84, applied_at="2026-06-18", rejected_at="2026-07-08"),
        app("applied", "cold", 60, applied_at="2026-05-26"),
        app("screening", "referral", 72, applied_at="2026-11-01", screen_at="2026-11-05"),
        app("interviewing", "referral", 40, applied_at="2026-11-02"),
        app("applied", "", 55, applied_at="2026-11-03"),
        app("interested", "referral", 90),
    ]

    def test_by_channel(self):
        f = funnel_by(self.ROWS, lambda r: r["app_channel"] or "unknown")
        self.assertEqual(f["cold"], {"applied": 2, "screen": 0, "interview": 0, "offer": 0})
        self.assertEqual(f["referral"], {"applied": 2, "screen": 2, "interview": 1, "offer": 0})
        self.assertEqual(f["unknown"]["applied"], 1)
        self.assertNotIn("interested", str(f))

    def test_by_score_band(self):
        f = funnel_by(self.ROWS, lambda r: score_band(r["ai_score"]))
        self.assertEqual(f["80+"]["applied"], 1)
        self.assertEqual(f["65–79"], {"applied": 1, "screen": 1, "interview": 0, "offer": 0})
        self.assertEqual(f["<50"]["screen"], 1)

    def test_score_band_edges(self):
        self.assertEqual(score_band(None), "unscored")
        self.assertEqual(score_band(49), "<50")
        self.assertEqual(score_band(50), "50–64")
        self.assertEqual(score_band(65), "65–79")
        self.assertEqual(score_band(80), "80+")

    def test_readiness(self):
        r = readiness(self.ROWS)
        self.assertFalse(r["ready"])
        self.assertEqual((r["applications"], r["screens"]), (5, 2))
        many = [app("applied", applied_at="2026-11-01") for _ in range(13)] + \
               [app("screening", applied_at="2026-11-01") for _ in range(3)]
        self.assertTrue(readiness(many)["ready"])

    def test_channels_defined(self):
        self.assertEqual([c for c, _ in CHANNELS],
                         ["", "referral", "cold", "skillbridge"])


class TestNewOnlyDigest(unittest.TestCase):
    def test_keeps_only_new_and_drops_empty_companies(self):
        digest = {
            "Anduril": [{"title": "A", "is_new": True}, {"title": "B", "is_new": False}],
            "Saronic": [{"title": "C", "is_new": False}],
        }
        self.assertEqual(new_only(digest), {"Anduril": [{"title": "A", "is_new": True}]})

    def test_empty(self):
        self.assertEqual(new_only({}), {})


if __name__ == "__main__":
    unittest.main()
