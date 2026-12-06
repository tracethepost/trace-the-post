"""Logic tests for the Trace the Post v4 scoring engine.

These test the SCORING LOGIC only — thresholds, detectors, the A4/A7
rule, A8 date math, and the C-signal fold. They use synthetic inputs,
not real posts. The engine has NOT been validated against the 40
hand-scored posts: the test dataset build was stopped Nov 30, 2026.
"""

import unittest

from trace_the_post import (
    build_report,
    detect_a1,
    detect_a2,
    detect_a4,
    detect_a8,
    detect_c1,
    detect_c2,
    detect_c3,
    label,
    months_between,
    score_post,
)


def base_post(**overrides):
    post = {
        "text": "A plain ordinary post about a library book sale.",
        "original_language": "en",
        "bio": "",
        "links": [],
        "post_date": "2026-11-30",
        "posting_history_available": True,
        "account": {
            "type": "ordinary",
            "age_months": None,
            "has_profile_photo": None,
            "followers": None,
            "following": None,
            "generic_name": False,
        },
        "manual": {
            "A3": {"fired": False, "evidence": ""},
            "A5": {"fired": False, "evidence": ""},
            "A6": {"fired": False, "evidence": ""},
            "A7": {"fired": False, "evidence": "", "distinct_fact": False},
            "B1": {"fired": False, "evidence": ""},
            "B2": {"fired": False, "evidence": ""},
            "B3": {"fired": False, "evidence": ""},
            "B4": {"fired": False, "evidence": ""},
            "B5": {"fired": False, "evidence": ""},
            "B6": {"fired": False, "evidence": ""},
        },
    }
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(post.get(key), dict):
            post[key].update(value)
        else:
            post[key] = value
    return post


class TestThresholds(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(label(0), "Low")
        self.assertEqual(label(2), "Low")
        self.assertEqual(label(3), "Medium")
        self.assertEqual(label(5), "Medium")
        self.assertEqual(label(6), "High")
        self.assertEqual(label(13), "High")


class TestDetectors(unittest.TestCase):
    def test_a1_cyrillic_in_text(self):
        # Synthetic language check, not a real post.
        fired, _ = detect_a1("Привет, как дела?", "", "en")
        self.assertTrue(fired)

    def test_a1_original_language(self):
        fired, _ = detect_a1("English text only", "", "ru")
        self.assertTrue(fired)

    def test_a1_english_no_fire(self):
        fired, _ = detect_a1("A plain English post.", "", "en")
        self.assertFalse(fired)

    def test_a2_cjk_in_text(self):
        fired, _ = detect_a2("这是一个测试", "", "en")
        self.assertTrue(fired)

    def test_a2_original_language(self):
        fired, _ = detect_a2("English text only", "", "zh")
        self.assertTrue(fired)

    def test_a2_english_no_fire(self):
        fired, _ = detect_a2("A plain English post.", "", "en")
        self.assertFalse(fired)

    def test_a4_sputnik_fires(self):
        fired, matched = detect_a4([{"domain": "sputnik.by"}])
        self.assertTrue(fired)
        self.assertIn("sputnik.by", matched)

    def test_a4_subdomain_matches(self):
        fired, _ = detect_a4([{"domain": "https://www.rt.com/news"}])
        self.assertTrue(fired)

    def test_a4_infobrics_does_not_fire(self):
        # Deliberate: InfoBRICS is not on the state-media list (unresolved
        # ambiguity — the engine follows the hand scores' conservative call).
        fired, _ = detect_a4([{"domain": "infobrics.org"}])
        self.assertFalse(fired)

    def test_a4_fake_outlet_does_not_fire(self):
        fired, _ = detect_a4([{"domain": "rrn.media"}])
        self.assertFalse(fired)

    def test_a4_ordinary_domain_no_fire(self):
        fired, _ = detect_a4([{"domain": "maineaudubon.org"}])
        self.assertFalse(fired)


class TestA8(unittest.TestCase):
    def test_months_between(self):
        from datetime import date
        self.assertEqual(months_between(date(2024, 8, 20), date(2024, 9, 2)), 0)
        self.assertEqual(months_between(date(2023, 10, 1), date(2024, 6, 7)), 8)
        self.assertEqual(months_between(date(2024, 1, 31), date(2024, 7, 30)), 5)

    def test_a8_fires_under_six_months(self):
        fired, _, _ = detect_a8(
            [{"domain": "example-news.test", "registered": "2024-08-20"}],
            "2024-09-02")
        self.assertTrue(fired)

    def test_a8_no_over_six_months(self):
        fired, _, _ = detect_a8(
            [{"domain": "example-news.test", "registered": "2023-10-01"}],
            "2024-06-07")
        self.assertFalse(fired)

    def test_a8_missing_date_is_not_verifiable(self):
        fired, _, unknown = detect_a8(
            [{"domain": "foxnews.in", "registered": None}], "2023-08-01")
        self.assertFalse(fired)
        self.assertIn("foxnews.in", unknown)

    def test_a8_platform_domain_excluded(self):
        fired, _, unknown = detect_a8(
            [{"domain": "facebook.com", "registered": None}], "2026-11-30")
        self.assertFalse(fired)
        self.assertEqual(unknown, [])

    def test_a8_fires_once_per_post(self):
        fired, reason, _ = detect_a8(
            [{"domain": "a.test", "registered": "2026-11-01"},
             {"domain": "b.test", "registered": "2026-11-15"}],
            "2026-11-30")
        self.assertTrue(fired)
        self.assertIn("a.test", reason)


class TestA7Rule(unittest.TestCase):
    def test_a7_embassy_distinct_fact_fires(self):
        post = base_post(account={"type": "embassy"},
                         manual={"A7": {"fired": True, "evidence": "verified embassy account",
                                        "distinct_fact": True}})
        result = score_post(post)
        self.assertIn("A7", result["fired"])
        self.assertEqual(result["layer_a_total"], 3)

    def test_a7_suppressed_without_distinct_fact(self):
        post = base_post(account={"type": "embassy"},
                         manual={"A7": {"fired": True, "evidence": "embassy account",
                                        "distinct_fact": False}})
        result = score_post(post)
        self.assertNotIn("A7", result["fired"])
        self.assertTrue(any("A7" in n for n in result["notes"]))

    def test_a7_suppressed_for_wrong_account_type(self):
        post = base_post(account={"type": "ordinary"},
                         manual={"A7": {"fired": True, "evidence": "claims to be official",
                                        "distinct_fact": True}})
        result = score_post(post)
        self.assertNotIn("A7", result["fired"])

    def test_a7_and_a4_both_fire_on_two_distinct_facts(self):
        post = base_post(
            links=[{"domain": "sputnik.by", "registered": "2010-01-01"}],
            account={"type": "embassy"},
            manual={"A7": {"fired": True, "evidence": "verified embassy account",
                           "distinct_fact": True}})
        result = score_post(post)
        self.assertIn("A4", result["fired"])
        self.assertIn("A7", result["fired"])
        self.assertEqual(result["layer_a_total"], 6)


class TestCSignals(unittest.TestCase):
    def test_c1_under_six_months(self):
        fired, _ = detect_c1(0)
        self.assertTrue(fired)
        fired, _ = detect_c1(3)
        self.assertTrue(fired)
        fired, _ = detect_c1(6)
        self.assertFalse(fired)
        fired, _ = detect_c1(None)
        self.assertFalse(fired)

    def test_c2_no_photo(self):
        fired, _ = detect_c2(False)
        self.assertTrue(fired)
        fired, _ = detect_c2(True)
        self.assertFalse(fired)

    def test_c3_generic_name(self):
        fired, _ = detect_c3(0, 0, True)
        self.assertTrue(fired)

    def test_c3_ratio(self):
        fired, _ = detect_c3(0, 500, False)
        self.assertTrue(fired)
        fired, _ = detect_c3(1000, 100, False)
        self.assertFalse(fired)

    def test_c_fold_cap_never_binds(self):
        # C1 (2) + C2 (1) + C3 (1) = 4, which equals the cap. The cap is
        # implemented but cannot change any score; assert the contribution.
        post = base_post(account={"age_months": 2, "has_profile_photo": False,
                                  "followers": 0, "following": 500,
                                  "generic_name": True})
        result = score_post(post)
        self.assertEqual(result["c_contribution"], 4)
        self.assertEqual(result["layer_a_total"], 4)
        self.assertEqual(result["layer_a_label"], "Medium")

    def test_c_folds_into_a_not_b(self):
        post = base_post(account={"age_months": 2})
        result = score_post(post)
        self.assertEqual(result["layer_a_total"], 2)
        self.assertEqual(result["layer_b_total"], 0)


class TestScoringAndReport(unittest.TestCase):
    def test_ordinary_post_scores_zero(self):
        result = score_post(base_post())
        self.assertEqual(result["layer_a_total"], 0)
        self.assertEqual(result["layer_a_label"], "Low")
        self.assertEqual(result["layer_b_total"], 0)
        self.assertEqual(result["layer_b_label"], "Low")

    def test_manual_b_signals_sum(self):
        post = base_post(manual={
            "B1": {"fired": True, "evidence": "loaded wording"},
            "B2": {"fired": True, "evidence": "unsourced claim"},
            "B3": {"fired": True, "evidence": "fake outlet"},
            "B4": {"fired": True, "evidence": "election"},
            "B5": {"fired": True, "evidence": "stolen image"},
        })
        result = score_post(post)
        self.assertEqual(result["layer_b_total"], 13)
        self.assertEqual(result["layer_b_label"], "High")

    def test_a6_not_checkable_without_history(self):
        post = base_post(posting_history_available=False)
        result = score_post(post)
        self.assertIn("A6", result["not_checkable"])

    def test_report_leads_with_layer_b(self):
        post = base_post(manual={"B1": {"fired": True, "evidence": "loaded"}})
        result = score_post(post)
        report = build_report(post, result)
        self.assertLess(report.index("PROPAGANDA"), report.index("ORIGIN"))
        self.assertIn("B1", report)
        self.assertNotIn("flat yes", report.lower())

    def test_report_never_flat_yes_no(self):
        result = score_post(base_post())
        report = build_report(base_post(), result)
        self.assertIn("No propaganda technique was found", report)
        self.assertIn("No origin signal fired", report)


if __name__ == "__main__":
    unittest.main()
