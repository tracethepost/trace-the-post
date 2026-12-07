"""Logic tests for the Trace the Post scoring engine (v4 checklist,
v5 engine, Dec 7, 2026).

These test the SCORING LOGIC only — thresholds, detectors, the A4/A7
rule, A8 date math, the C-signal fold, claim ranking and query
normalization, the B1 2+ auto-fire rule, and the screenshot OCR path
(stubbed — no live OCR service is touched). They use synthetic inputs,
not real posts. The engine has NOT been validated against the 40
hand-scored posts: the test dataset build was stopped Nov 30, 2026.
"""

import unittest

from trace_the_post import (
    build_factcheck_section,
    build_how_checked,
    build_report,
    check_claims,
    detect_a1,
    detect_a2,
    detect_a4,
    detect_a7_auto,
    detect_a8,
    detect_b1_preflag,
    detect_c1,
    detect_c2,
    detect_c3,
    enrich_links_with_rdap,
    extract_claims,
    extract_urls,
    factcheck_api_key,
    factcheck_explorer_link,
    label,
    months_between,
    normalize_factcheck_query,
    ocr_extract_text,
    prepare_image_for_ocr,
    score_post,
    search_fact_checks,
    _split_sentences,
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


class TestExtractUrls(unittest.TestCase):
    def test_full_url_extracted(self):
        self.assertEqual(
            extract_urls("Read more at https://www.sputnik.by/news/123"),
            ["sputnik.by"])

    def test_bare_domain_extracted(self):
        self.assertEqual(
            extract_urls("Source: sputnik.by and rt.com"),
            ["sputnik.by", "rt.com"])

    def test_www_bare_domain_extracted(self):
        self.assertEqual(
            extract_urls("See www.maineaudubon.org for details"),
            ["maineaudubon.org"])

    def test_dedupe_and_order(self):
        self.assertEqual(
            extract_urls("rt.com and again https://rt.com/x and rt.com"),
            ["rt.com"])

    def test_email_not_a_link(self):
        self.assertEqual(
            extract_urls("Write to news@example.com for more"),
            [])

    def test_file_name_not_a_link(self):
        self.assertEqual(extract_urls("See my report.pdf for details"), [])

    def test_no_urls(self):
        self.assertEqual(extract_urls("A plain post with no links."), [])


class TestA7Auto(unittest.TestCase):
    def test_embassy_match(self):
        match = detect_a7_auto("Russian Embassy in London")
        self.assertIsNotNone(match)
        self.assertEqual(match[0], "embassy")
        self.assertIn("embassy", match[2])

    def test_embassy_handle_with_at(self):
        match = detect_a7_auto("@RussianEmbassy")
        self.assertIsNotNone(match)
        self.assertEqual(match[0], "embassy")

    def test_outlet_match_rt(self):
        match = detect_a7_auto("RT")
        self.assertIsNotNone(match)
        self.assertEqual(match[0], "state_media_outlet")
        self.assertEqual(match[1], "rt")

    def test_outlet_match_sputnik(self):
        match = detect_a7_auto("Sputnik News")
        self.assertIsNotNone(match)
        self.assertEqual(match[1], "sputnik")

    def test_outlet_match_xinhua(self):
        match = detect_a7_auto("Xinhua News Agency")
        self.assertIsNotNone(match)
        self.assertEqual(match[1], "xinhua")

    def test_outlet_match_cgtn(self):
        match = detect_a7_auto("CGTN")
        self.assertIsNotNone(match)
        self.assertEqual(match[1], "cgtn")

    def test_outlet_match_press_tv(self):
        match = detect_a7_auto("Press TV")
        self.assertIsNotNone(match)
        self.assertEqual(match[1], "press tv")

    def test_outlet_match_tass(self):
        match = detect_a7_auto("TASS")
        self.assertIsNotNone(match)
        self.assertEqual(match[1], "tass")

    def test_outlet_match_ria(self):
        match = detect_a7_auto("RIA Novosti")
        self.assertIsNotNone(match)
        self.assertEqual(match[1], "ria novosti")

    def test_ordinary_name_no_match(self):
        self.assertIsNone(detect_a7_auto("Maine Audubon"))
        self.assertIsNone(detect_a7_auto("John Smith"))
        self.assertIsNone(detect_a7_auto(""))

    def test_no_false_match_inside_word(self):
        # "Art Daily" contains "rt" as letters, not as a word.
        self.assertIsNone(detect_a7_auto("Art Daily"))
        self.assertIsNone(detect_a7_auto("Heartland News"))


class TestA7AutoScoring(unittest.TestCase):
    def test_embassy_name_fires_a7(self):
        post = base_post(account={"name": "Russian Embassy in London"})
        result = score_post(post)
        self.assertIn("A7", result["fired"])
        self.assertEqual(result["layer_a_total"], 3)

    def test_outlet_name_fires_a7(self):
        post = base_post(account={"name": "RT"})
        result = score_post(post)
        self.assertIn("A7", result["fired"])

    def test_outlet_name_plus_own_link_suppresses_a7(self):
        # One fact cannot fire both A4 and A7: an RT account linking to
        # rt.com is the same outlet on both sides.
        post = base_post(
            text="Read this: https://rt.com/news",
            account={"name": "RT"})
        result = score_post(post)
        self.assertIn("A4", result["fired"])
        self.assertNotIn("A7", result["fired"])
        self.assertTrue(any("A7" in n and "one fact" in n
                            for n in result["notes"]))

    def test_embassy_name_plus_state_media_link_fires_both(self):
        # Two distinct facts: the embassy account, and the link.
        post = base_post(
            text="Read this: https://rt.com/news",
            account={"name": "Russian Embassy in London"})
        result = score_post(post)
        self.assertIn("A4", result["fired"])
        self.assertIn("A7", result["fired"])
        self.assertEqual(result["layer_a_total"], 6)

    def test_outlet_name_plus_other_outlet_link_fires_both(self):
        post = base_post(
            text="Read this: https://sputnik.by/news",
            account={"name": "RT"})
        result = score_post(post)
        self.assertIn("A4", result["fired"])
        self.assertIn("A7", result["fired"])


class TestRdap(unittest.TestCase):
    def _stub_response(self, payload):
        import io
        import trace_the_post as engine

        class _Resp:
            def __enter__(self):
                return io.StringIO(payload)

            def __exit__(self, *exc):
                return False

        def fake_urlopen(request, timeout=None):
            return _Resp()

        return engine, fake_urlopen

    def test_rdap_returns_registration_date(self):
        import trace_the_post as engine
        _, fake = self._stub_response(
            '{"events": [{"eventAction": "registration", '
            '"eventDate": "2024-08-20T00:00:00Z"}]}')
        self.assertEqual(
            engine.rdap_registration_date("example.test", urlopen=fake),
            "2024-08-20")

    def test_rdap_no_registration_event(self):
        import trace_the_post as engine
        _, fake = self._stub_response('{"events": []}')
        self.assertIsNone(
            engine.rdap_registration_date("example.test", urlopen=fake))

    def test_rdap_failure_is_none(self):
        import trace_the_post as engine
        import urllib.error

        def failing(request, timeout=None):
            raise urllib.error.URLError("no network")

        self.assertIsNone(
            engine.rdap_registration_date("example.test", urlopen=failing))

    def test_rdap_bad_json_is_none(self):
        import trace_the_post as engine
        _, fake = self._stub_response('not json at all')
        self.assertIsNone(
            engine.rdap_registration_date("example.test", urlopen=fake))

    def test_enrich_fills_missing_dates(self):
        links = enrich_links_with_rdap(
            [{"domain": "new-outlet.test", "registered": None}],
            "2026-11-30",
            lookup=lambda d: "2026-10-01")
        self.assertEqual(links[0]["registered"], "2026-10-01")

    def test_enrich_keeps_supplied_dates(self):
        links = enrich_links_with_rdap(
            [{"domain": "old.test", "registered": "2010-01-01"}],
            "2026-11-30",
            lookup=lambda d: "2026-10-01")
        self.assertEqual(links[0]["registered"], "2010-01-01")

    def test_enrich_failed_lookup_stays_none(self):
        links = enrich_links_with_rdap(
            [{"domain": "unknown.test", "registered": None}],
            "2026-11-30",
            lookup=lambda d: None)
        self.assertIsNone(links[0]["registered"])

    def test_enrich_skips_platform_domains(self):
        links = enrich_links_with_rdap(
            [{"domain": "facebook.com", "registered": None}],
            "2026-11-30",
            lookup=lambda d: "2026-10-01")
        self.assertIsNone(links[0]["registered"])

    def test_enrich_needs_post_date(self):
        links = enrich_links_with_rdap(
            [{"domain": "new-outlet.test", "registered": None}],
            None,
            lookup=lambda d: "2026-10-01")
        self.assertIsNone(links[0]["registered"])

    def test_a8_fires_from_rdap_date(self):
        post = base_post(
            text="See new-outlet.com for the story",
            post_date="2026-11-30")
        result = score_post(post, resolve_dates=True,
                            rdap_lookup=lambda d: "2026-10-01")
        self.assertIn("A8", result["fired"])
        self.assertEqual(result["layer_a_total"], 2)

    def test_a8_not_verifiable_when_rdap_fails(self):
        post = base_post(
            text="See unknown-news.com for the story",
            post_date="2026-11-30")
        result = score_post(post, resolve_dates=True,
                            rdap_lookup=lambda d: None)
        self.assertNotIn("A8", result["fired"])
        self.assertTrue(any("not verifiable" in n
                            for n in result["notes"]))


class TestB1Preflag(unittest.TestCase):
    def test_loaded_words_found(self):
        words = detect_b1_preflag("This is a total hoax, wake up, traitors!")
        self.assertIn("hoax", words)
        self.assertIn("wake up", words)
        self.assertIn("traitor", words)

    def test_case_insensitive(self):
        words = detect_b1_preflag("RIGGED and a SCAM")
        self.assertIn("rigged", words)
        self.assertIn("scam", words)

    def test_ordinary_text_no_match(self):
        self.assertEqual(
            detect_b1_preflag("The library book sale is on Saturday."),
            [])

    def test_single_match_preflag_never_fires_b1(self):
        # One distinct loaded word is only a pre-flag: it never fires
        # B1 on its own. (Two or more distinct matches DO auto-fire —
        # see test_two_distinct_matches_autofire_b1 below. This test
        # was updated for the v5 B1 rule; it previously used two
        # matches, which now fire.)
        post = base_post(text="This is a total hoax!")
        result = score_post(post)
        self.assertNotIn("B1", result["fired"])
        self.assertEqual(result["layer_b_total"], 0)
        self.assertIn("hoax", result["auto"]["b1_preflag"])
        self.assertTrue(any("pre-flag" in n for n in result["notes"]))

    def test_two_distinct_matches_autofire_b1(self):
        post = base_post(text="This is a total hoax, wake up!")
        result = score_post(post)
        self.assertIn("B1", result["fired"])
        self.assertEqual(result["layer_b_total"], 3)
        self.assertEqual(result["layer_b_label"], "Medium")
        self.assertIn("hoax", result["fired"]["B1"]["reason"])
        self.assertIn("wake up", result["fired"]["B1"]["reason"])

    def test_same_word_twice_is_one_match(self):
        self.assertEqual(
            detect_b1_preflag("hoax, hoax, what a hoax!"), ["hoax"])
        post = base_post(text="hoax, hoax, what a hoax!")
        self.assertNotIn("B1", score_post(post)["fired"])

    def test_new_loaded_words_found(self):
        words = detect_b1_preflag(
            "BREAKING: bombshell data — explosive and shocking. "
            "They're hiding it. How long can they ignore this?")
        self.assertIn("bombshell", words)
        self.assertIn("explosive", words)
        self.assertIn("shocking", words)
        self.assertIn("they're hiding", words)
        self.assertIn("ignore this", words)

    def test_harris_post_autofires_b1(self):
        post = base_post(
            text="BREAKING: Nicolas Hulscher just dropped bombshell "
                 "vaccine harm data on the record at a Michigan House "
                 "Oversight Hearing that Henry Ford refused to attend. "
                 "How long can they ignore this?")
        result = score_post(post)
        self.assertIn("B1", result["fired"])
        self.assertEqual(result["layer_b_total"], 3)
        self.assertIn("bombshell", result["auto"]["b1_preflag"])
        self.assertIn("ignore this", result["auto"]["b1_preflag"])

    def test_b1_override_suppresses_autofire(self):
        post = base_post(text="This is a total hoax, wake up!",
                         b1_override=True)
        result = score_post(post)
        self.assertNotIn("B1", result["fired"])
        self.assertEqual(result["layer_b_total"], 0)
        self.assertTrue(any("unchecked" in n for n in result["notes"]))

    def test_how_checked_names_autofire(self):
        post = base_post(text="This is a total hoax, wake up!")
        checked = build_how_checked(post, score_post(post))
        self.assertIn("fired on its own", checked)
        self.assertIn("hoax", checked)

    def test_how_checked_names_override(self):
        post = base_post(text="This is a total hoax, wake up!",
                         b1_override=True)
        checked = build_how_checked(post, score_post(post))
        self.assertIn("unchecked", checked)

    def test_how_checked_single_match_does_not_count(self):
        post = base_post(text="This is a total hoax!")
        checked = build_how_checked(post, score_post(post))
        self.assertIn("does not count on its own", checked)

    def test_confirmed_b1_fires(self):
        post = base_post(
            text="This is a total hoax, wake up!",
            manual={"B1": {"fired": True, "evidence": "confirmed loaded framing"}})
        result = score_post(post)
        self.assertIn("B1", result["fired"])
        self.assertEqual(result["layer_b_total"], 3)


class TestSentenceSplitting(unittest.TestCase):
    def test_vs_does_not_split(self):
        pieces = _split_sentences(
            "This is the STRONGEST, most COMPREHENSIVE, and LARGEST "
            "vaccinated vs. unvaccinated birth cohort study ever conducted. "
            "The numbers were striking.")
        self.assertEqual(len(pieces), 2)
        self.assertIn("vaccinated vs. unvaccinated", pieces[0])

    def test_quote_with_vs_stays_whole_claim(self):
        claims = extract_claims(
            '"This is the STRONGEST, most COMPREHENSIVE, and LARGEST '
            "vaccinated vs. unvaccinated birth cohort study looking at "
            'chronic disease outcomes EVER conducted."')
        self.assertEqual(len(claims), 1)
        self.assertIn("vaccinated vs. unvaccinated", claims[0])

    def test_dr_does_not_split(self):
        claims = extract_claims(
            "Dr. Marcus Zervos said the study was flawed in 2024.")
        self.assertEqual(len(claims), 1)
        self.assertIn("Dr. Marcus Zervos", claims[0])

    def test_us_does_not_split(self):
        claims = extract_claims(
            "The U.S. Senate held a hearing in September 2025.")
        self.assertEqual(len(claims), 1)
        self.assertIn("U.S. Senate", claims[0])

    def test_eg_does_not_split(self):
        claims = extract_claims(
            "Vaccines, e.g. measles shots, were given to 500 children "
            "in 2024.")
        self.assertEqual(len(claims), 1)

    def test_initial_does_not_split(self):
        claims = extract_claims(
            "J. Smith reported the results in 2024.")
        self.assertEqual(len(claims), 1)

    def test_ordinary_split_still_works(self):
        claims = extract_claims(
            "The mayor resigned in 2024. The council voted 9 to 2.")
        self.assertEqual(len(claims), 2)

    def test_newline_still_splits(self):
        claims = extract_claims(
            "- Asthma: 553% higher in vaccinated\n"
            "- Autism: 180% higher in vaccinated")
        self.assertEqual(len(claims), 2)


class TestClaimRanking(unittest.TestCase):
    HARRIS_TEXT = (
        "BREAKING: Nicolas Hulscher just dropped bombshell vaccine harm "
        "data on the record at a Michigan House Oversight Hearing that "
        "Henry Ford refused to attend.\n"
        '"ALL 22 chronic disease categories were proportionally HIGHER '
        'in these vaccinated children."\n'
        '"This is the STRONGEST, most COMPREHENSIVE, and LARGEST '
        "vaccinated vs. unvaccinated birth cohort study looking at "
        'chronic disease outcomes EVER conducted."\n'
        "- Any chronic condition: 250% higher in vaccinated\n"
        "- Asthma: 553% higher in vaccinated\n"
        "- Atopic disease: 386% higher in vaccinated\n"
        "- Autoimmune disease: 1,120% higher in vaccinated\n"
        "- Neurodevelopmental disorders: 1,254% higher in vaccinated\n"
        "- Autism: 180% higher in vaccinated\n"
        "- Speech disorders: 803% higher in vaccinated\n"
        "- Mental health disorders: 696% higher in vaccinated")

    def test_numeric_claims_win_over_headline_and_quote(self):
        claims = extract_claims(self.HARRIS_TEXT)
        joined = " ".join(claims)
        self.assertEqual(len(claims), 5)
        self.assertIn("553%", joined)
        self.assertIn("250%", joined)
        self.assertIn("22 chronic disease", joined)
        # The headline and the hype quote are less checkable than the
        # numbers, so they do not take slots.
        self.assertNotIn("BREAKING", joined)
        self.assertNotIn("STRONGEST", joined)

    def test_kept_claims_in_original_order(self):
        claims = extract_claims(self.HARRIS_TEXT)
        positions = [self.HARRIS_TEXT.index(c) for c in claims]
        self.assertEqual(positions, sorted(positions))

    def test_quote_not_split_at_vs(self):
        claims = extract_claims(self.HARRIS_TEXT)
        self.assertFalse(any(c.rstrip().endswith("vs.")
                             for c in claims))

    def test_short_numeric_list_item_kept(self):
        # A short list item is still a checkable claim when it carries
        # a number — this is the Harris-post shape ("- Asthma: 553%
        # higher"), which the old 4-word minimum dropped.
        claims = extract_claims("- Asthma: 553% higher")
        self.assertEqual(len(claims), 1)
        self.assertIn("553%", claims[0])
        claims = extract_claims("- Autism: 180% higher")
        self.assertEqual(len(claims), 1)
        self.assertIn("180%", claims[0])

    def test_short_fragment_without_number_still_dropped(self):
        self.assertEqual(extract_claims("Total disaster!"), [])
        self.assertEqual(extract_claims("100%!"), [])

    def test_real_caption_shape_keeps_numeric_claims(self):
        # The actual Harris post: short list items ("- Asthma: 553%
        # higher"), not the fuller test wording above. The numeric
        # claims must still win the slots.
        text = (
            "BREAKING: Nicolas Hulscher just dropped bombshell vaccine "
            "harm data on the record at a Michigan House Oversight "
            "Hearing that Henry Ford refused to attend.\n"
            '"ALL 22 chronic disease categories were proportionally '
            'HIGHER in these vaccinated children."\n'
            '"This is the STRONGEST, most COMPREHENSIVE, and LARGEST '
            "vaccinated vs. unvaccinated birth cohort study looking at "
            'chronic disease outcomes EVER conducted."\n'
            "- Any chronic condition: 250% higher in vaccinated\n"
            "- Asthma: 553% higher\n"
            "- Atopic disease: 386% higher\n"
            "- Autoimmune disease: 1,120% higher\n"
            "- Neurodevelopmental disorders: 1,254% higher\n"
            "- Autism: 180% higher\n"
            "- Speech disorders: 803% higher\n"
            "- Mental health disorders: 696% higher\n"
            "How long can they ignore this?")
        claims = extract_claims(text)
        joined = " ".join(claims)
        self.assertEqual(len(claims), 5)
        self.assertIn("553%", joined)
        self.assertIn("250%", joined)
        self.assertIn("22 chronic disease", joined)
        self.assertNotIn("BREAKING", joined)
        self.assertNotIn("STRONGEST", joined)

    def test_numeric_beats_year_only(self):
        text = ("The law passed in 2019. "
                "The budget rose by 1 percent in 2020. "
                "The budget rose by 2 percent in 2021. "
                "The budget rose by 3 percent in 2022. "
                "The budget rose by 4 percent in 2023. "
                "The budget rose by 5 percent in 2024.")
        claims = extract_claims(text)
        self.assertEqual(len(claims), 5)
        self.assertNotIn("The law passed in 2019.", claims)

    def test_numeric_beats_name_only(self):
        text = ("Joe Biden signed the bill on Tuesday. "
                "The budget rose by 1 percent in 2020. "
                "The budget rose by 2 percent in 2021. "
                "The budget rose by 3 percent in 2022. "
                "The budget rose by 4 percent in 2023. "
                "The budget rose by 5 percent in 2024.")
        claims = extract_claims(text)
        self.assertEqual(len(claims), 5)
        self.assertNotIn("Joe Biden signed the bill on Tuesday.", claims)


class TestQueryNormalization(unittest.TestCase):
    def test_strips_surrounding_quotes(self):
        self.assertEqual(
            normalize_factcheck_query(
                '"ALL 22 categories were higher in vaccinated children."'),
            "ALL 22 categories were higher in vaccinated children.")

    def test_strips_breaking_label(self):
        self.assertEqual(
            normalize_factcheck_query(
                "BREAKING: Nicolas Hulscher dropped bombshell data at "
                "the hearing in Michigan."),
            "Nicolas Hulscher dropped bombshell data at the hearing "
            "in Michigan.")
        self.assertEqual(
            normalize_factcheck_query("BREAKING The city library closed."),
            "The city library closed.")

    def test_strips_list_markers(self):
        self.assertEqual(
            normalize_factcheck_query(
                "- Any chronic condition: 250% higher in vaccinated"),
            "Any chronic condition: 250% higher in vaccinated")
        self.assertEqual(
            normalize_factcheck_query(
                "• Asthma: 553% higher in vaccinated"),
            "Asthma: 553% higher in vaccinated")
        self.assertEqual(
            normalize_factcheck_query(
                "1. Autism: 180% higher in vaccinated"),
            "Autism: 180% higher in vaccinated")

    def test_truncates_long_query_at_word_boundary(self):
        long_claim = ("Nicolas Hulscher just dropped bombshell vaccine "
                      "harm data on the record at a Michigan House "
                      "Oversight Hearing that Henry Ford refused to attend "
                      "while presenting the reanalysis numbers.")
        query = normalize_factcheck_query(long_claim)
        self.assertLessEqual(len(query), 120)
        self.assertTrue(long_claim.startswith(query))
        # Cut at a word boundary, not mid-word.
        self.assertNotEqual(query[-1], " ")
        self.assertTrue(query == long_claim[:len(query)])

    def test_empty_claim_is_empty_query(self):
        self.assertEqual(normalize_factcheck_query(""), "")
        self.assertEqual(normalize_factcheck_query("BREAKING:"), "")

    def test_search_sends_normalized_query(self):
        record = []

        def _stub(payload):
            import io

            class _Resp:
                def __enter__(self):
                    return io.StringIO(payload)

                def __exit__(self, *exc):
                    return False

            def fake_urlopen(request, timeout=None):
                record.append(request.full_url)
                return _Resp()

            return fake_urlopen

        found = search_fact_checks(
            '"BREAKING: The city library closed in 2020"',
            "test-key", urlopen=_stub('{"claims": []}'))
        self.assertEqual(found["claim"],
                         '"BREAKING: The city library closed in 2020"')
        self.assertEqual(found["query"],
                         "The city library closed in 2020")
        self.assertIn("query=The+city+library+closed+in+2020", record[0])
        self.assertNotIn("BREAKING", record[0])


class TestAutoIntegration(unittest.TestCase):
    def test_text_link_fires_a4_without_supplied_links(self):
        post = base_post(
            text="Breaking: https://sputnik.by/news/story")
        result = score_post(post)
        self.assertIn("A4", result["fired"])
        self.assertEqual(result["layer_a_total"], 3)
        self.assertIn("sputnik.by", result["auto"]["extracted_domains"])

    def test_plain_text_no_false_fires(self):
        post = base_post(
            text="The library book sale is on Saturday, 10am to 2pm.")
        result = score_post(post)
        self.assertEqual(result["layer_a_total"], 0)
        self.assertEqual(result["layer_b_total"], 0)
        self.assertEqual(result["auto"]["extracted_domains"], [])


class TestHowChecked(unittest.TestCase):
    def test_how_checked_names_the_checks(self):
        post = base_post(
            text="Read https://sputnik.by/news — a total hoax!",
            account={"name": "RT"})
        result = score_post(post)
        checked = build_how_checked(post, result)
        self.assertIn("sputnik.by", checked)
        self.assertIn("RT", checked)
        self.assertIn("hoax", checked)
        self.assertIn("0–2 points is Low", checked)
        self.assertIn("What the app could not check", checked)

    def test_how_checked_in_report(self):
        result = score_post(base_post())
        report = build_report(base_post(), result)
        self.assertIn("HOW THIS WAS CHECKED", report)
        self.assertNotIn("flat yes", report.lower())
        self.assertLess(report.index("PROPAGANDA"), report.index("ORIGIN"))
        self.assertLess(report.index("ORIGIN"),
                        report.index("HOW THIS WAS CHECKED"))


class TestOcrExtract(unittest.TestCase):
    def _stub_response(self, payload):
        import io
        import trace_the_post as engine

        class _Resp:
            def __enter__(self):
                return io.StringIO(payload)

            def __exit__(self, *exc):
                return False

        def fake_urlopen(request, timeout=None):
            return _Resp()

        return engine, fake_urlopen

    def test_ocr_returns_text(self):
        _, fake = self._stub_response(
            '{"ParsedResults": [{"ParsedText": "Hello world\\nSecond line"}], '
            '"OCRExitCode": 1, "IsErroredOnProcessing": false}')
        text, error = ocr_extract_text(b"fake-bytes", "shot.png", urlopen=fake)
        self.assertEqual(text, "Hello world\nSecond line")
        self.assertIsNone(error)

    def test_ocr_error_flag_is_plain_error(self):
        _, fake = self._stub_response(
            '{"ParsedResults": [], "OCRExitCode": 3, '
            '"IsErroredOnProcessing": true, '
            '"ErrorMessage": "Unable to recognize the file type"}')
        text, error = ocr_extract_text(b"fake-bytes", "shot.png", urlopen=fake)
        self.assertEqual(text, "")
        self.assertIn("could not read that image", error)

    def test_ocr_no_text_is_plain_error(self):
        _, fake = self._stub_response(
            '{"ParsedResults": [{"ParsedText": "   "}], "OCRExitCode": 1, '
            '"IsErroredOnProcessing": false}')
        text, error = ocr_extract_text(b"fake-bytes", "shot.png", urlopen=fake)
        self.assertEqual(text, "")
        self.assertIn("No readable text", error)

    def test_ocr_network_failure_is_plain_error(self):
        import urllib.error

        def failing(request, timeout=None):
            raise urllib.error.URLError("no network")

        text, error = ocr_extract_text(b"fake-bytes", "shot.png", urlopen=failing)
        self.assertEqual(text, "")
        self.assertIn("could not be reached", error)

    def test_ocr_bad_json_is_plain_error(self):
        _, fake = self._stub_response('not json at all')
        text, error = ocr_extract_text(b"fake-bytes", "shot.png", urlopen=fake)
        self.assertEqual(text, "")
        self.assertIsNotNone(error)

    def test_ocr_env_key_wins(self):
        import os
        import trace_the_post as engine
        old = os.environ.get("OCR_SPACE_API_KEY")
        os.environ["OCR_SPACE_API_KEY"] = "test-key-123"
        try:
            self.assertEqual(engine.ocr_api_key(), "test-key-123")
        finally:
            if old is None:
                del os.environ["OCR_SPACE_API_KEY"]
            else:
                os.environ["OCR_SPACE_API_KEY"] = old

    def test_ocr_demo_key_is_default(self):
        import os
        import trace_the_post as engine
        old = os.environ.pop("OCR_SPACE_API_KEY", None)
        try:
            self.assertEqual(engine.ocr_api_key(), "helloworld")
        finally:
            if old is not None:
                os.environ["OCR_SPACE_API_KEY"] = old


class TestPrepareImage(unittest.TestCase):
    def _make_png(self, width, height, noise=False):
        import io
        import os
        from PIL import Image
        if noise:
            img = Image.frombytes(
                "RGB", (width, height), os.urandom(width * height * 3))
        else:
            img = Image.new("RGB", (width, height), (255, 255, 255))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    def test_small_image_unchanged(self):
        data = self._make_png(200, 100)
        out, name, note = prepare_image_for_ocr(data, "shot.png")
        self.assertEqual(out, data)
        self.assertEqual(name, "shot.png")
        self.assertEqual(note, "")

    def test_large_image_shrunk_under_limit(self):
        data = self._make_png(3000, 2000, noise=True)
        self.assertGreater(len(data), 1_000_000)
        out, name, note = prepare_image_for_ocr(data, "shot.png")
        self.assertLessEqual(len(out), 950_000)
        self.assertTrue(out[:3] == b"\xff\xd8\xff")
        self.assertTrue(name.endswith(".jpg"))
        self.assertIn("1 MB", note)

    def test_non_image_raises(self):
        with self.assertRaises(ValueError):
            prepare_image_for_ocr(b"x" * 2_000_000, "shot.png")


class TestHowCheckedOcr(unittest.TestCase):
    def test_ocr_bullet_names_screenshot_and_text(self):
        post = base_post(text="words from the picture",
                         ocr_text="words from the picture",
                         text_source="screenshot")
        result = score_post(post)
        checked = build_how_checked(post, result)
        self.assertIn("read the words out of the screenshot", checked)
        self.assertIn("words from the picture", checked)

    def test_ocr_note_shown(self):
        post = base_post(
            text="typed words",
            ocr_note="The OCR service could not be reached. Only the text "
                     "you pasted was scored.",
            text_source="typed")
        checked = build_how_checked(post, score_post(post))
        self.assertIn("could not be reached", checked)

    def test_no_ocr_no_screenshot_line(self):
        checked = build_how_checked(base_post(), score_post(base_post()))
        self.assertNotIn("screenshot", checked)

    def test_text_source_both_line(self):
        post = base_post(text="typed and pictured",
                         ocr_text="pictured words",
                         text_source="both")
        checked = build_how_checked(post, score_post(post))
        self.assertIn("pasted the post text and uploaded a screenshot", checked)

    def test_ocr_shown_in_report(self):
        post = base_post(text="words from the picture",
                         ocr_text="words from the picture",
                         text_source="screenshot")
        report = build_report(post, score_post(post))
        self.assertIn("read the words out of the screenshot", report)


class TestScreenshotUpload(unittest.TestCase):
    """App-level upload handling (app.py), with the OCR call stubbed —
    no live OCR service is touched here."""

    def _png_bytes(self, extra=b"x" * 100):
        return b"\x89PNG\r\n\x1a\n" + extra

    def test_ocr_text_flows_into_scoring(self):
        import app as webapp
        shot = webapp.process_screenshot(
            self._png_bytes(), "image/png", "shot.png",
            ocr_fn=lambda d, f: ("See the full story at sputniknews.com", None))
        self.assertIsNone(shot["error"])
        self.assertIn("sputniknews.com", shot["ocr_text"])
        post = base_post(text=shot["ocr_text"])
        result = score_post(post)
        self.assertIn("A4", result["fired"])

    def test_ocr_failure_is_plain_message(self):
        import app as webapp
        shot = webapp.process_screenshot(
            self._png_bytes(), "image/png", "shot.png",
            ocr_fn=lambda d, f: ("", "The OCR service could not be reached."))
        self.assertEqual(shot["ocr_text"], "")
        self.assertEqual(shot["kind"], "ocr")
        self.assertIn("could not be reached", shot["error"])

    def test_ocr_no_text_is_plain_message(self):
        import app as webapp
        shot = webapp.process_screenshot(
            self._png_bytes(), "image/png", "shot.png",
            ocr_fn=lambda d, f: ("", "No readable text was found in the image."))
        self.assertEqual(shot["kind"], "ocr")
        self.assertIn("No readable text", shot["error"])

    def test_oversized_upload_rejected(self):
        import app as webapp
        big = b"\x89PNG\r\n\x1a\n" + b"x" * (5 * 1024 * 1024)
        shot = webapp.process_screenshot(big, "image/png", "shot.png")
        self.assertEqual(shot["kind"], "validation")
        self.assertIn("5 MB", shot["error"])

    def test_non_image_rejected(self):
        import app as webapp
        shot = webapp.process_screenshot(b"hello world", "text/plain", "notes.txt")
        self.assertEqual(shot["kind"], "validation")
        self.assertIn("not an image", shot["error"])

    def test_wrong_magic_bytes_rejected(self):
        import app as webapp
        shot = webapp.process_screenshot(b"garbage-bytes-here", "image/png", "shot.png")
        self.assertEqual(shot["kind"], "validation")
        self.assertIn("could not be read as an image", shot["error"])

    def test_check_page_shows_correction_box(self):
        import app as webapp
        post = base_post(text="words from the picture",
                         ocr_text="words from the picture",
                         text_source="screenshot")
        result = score_post(post)
        html = webapp.check_page(post, result, result["links"],
                                 ocr_text="words from the picture")
        self.assertIn('name="ocr_text"', html)
        self.assertIn("words from the picture", html)
        self.assertIn("Correct anything it misread", html)

    def test_check_page_shows_ocr_error(self):
        import app as webapp
        post = base_post(text="typed words")
        result = score_post(post)
        html = webapp.check_page(post, result, result["links"],
                                 ocr_error="The OCR service could not be reached.")
        self.assertIn("could not read the words out of your screenshot", html)
        self.assertIn("The OCR service could not be reached.", html)

    def test_form_page_prefills_text(self):
        import app as webapp
        html = webapp.form_page(error="try again", text="my pasted words",
                                account_name="Some Account")
        self.assertIn("my pasted words", html)
        self.assertIn("Some Account", html)
        self.assertIn("try again", html)

    def test_final_post_merges_corrected_ocr(self):
        import app as webapp
        form = {
            "text": "pasted words",
            "ocr_text": "corrected screenshot words",
            "text_source": "both",
            "ocr_note": "",
            "account_name": "",
            "account_type": "ordinary",
            "post_date": "",
            "post_url": "",
            "age_months": "",
            "has_photo": "",
            "followers": "",
            "following": "",
            "generic_name": "",
            "links_json": "[]",
        }
        post = webapp._final_post(form)
        self.assertIn("pasted words", post["text"])
        self.assertIn("corrected screenshot words", post["text"])
        self.assertEqual(post["ocr_text"], "corrected screenshot words")
        self.assertEqual(post["text_source"], "both")


class TestExtractClaims(unittest.TestCase):
    def test_keeps_number_claim(self):
        claims = extract_claims("Unemployment rose to 12% last year.")
        self.assertEqual(len(claims), 1)
        self.assertIn("12%", claims[0])

    def test_keeps_year_claim(self):
        claims = extract_claims("The law passed in 2019.")
        self.assertEqual(len(claims), 1)

    def test_keeps_quote_and_speech_claim(self):
        claims = extract_claims(
            "'We will close the library,' the mayor announced.")
        self.assertEqual(len(claims), 1)
        self.assertIn("announced", claims[0])

    def test_keeps_causal_claim(self):
        claims = extract_claims("Smoking causes lung cancer.")
        self.assertEqual(len(claims), 1)

    def test_keeps_named_entity_claim(self):
        claims = extract_claims("Joe Biden signed the bill on Tuesday.")
        self.assertEqual(len(claims), 1)

    def test_drops_question(self):
        self.assertEqual(
            extract_claims("Did you know the election was stolen?"), [])

    def test_drops_opinion_only(self):
        self.assertEqual(extract_claims("I think this is terrible."), [])
        self.assertEqual(extract_claims("In my opinion, this is a disgrace."), [])

    def test_drops_slogan(self):
        self.assertEqual(extract_claims("Wake up, America!"), [])
        self.assertEqual(extract_claims("This is disgusting!"), [])

    def test_drops_call_to_action(self):
        self.assertEqual(
            extract_claims("Share this before they delete it!"), [])

    def test_caps_at_five(self):
        text = " ".join(
            "The budget rose by %d percent in 202%d." % (n, n)
            for n in range(7))
        self.assertEqual(len(extract_claims(text)), 5)

    def test_dedupes(self):
        text = ("The budget rose by 2 percent in 2020. "
                "The budget rose by 2 percent in 2020.")
        self.assertEqual(len(extract_claims(text)), 1)

    def test_empty_text(self):
        self.assertEqual(extract_claims(""), [])
        self.assertEqual(extract_claims(None), [])

    def test_links_stripped_not_claims(self):
        claims = extract_claims(
            "Read more at https://example.com — the mayor resigned in 2024.")
        self.assertEqual(len(claims), 1)
        self.assertIn("resigned in 2024", claims[0])
        self.assertNotIn("example.com", claims[0])

    def test_mixed_post_keeps_only_claims(self):
        text = ("Wake up! Did you know the truth? The mayor said the "
                "library will cost $4 million and open in 2027. I think "
                "this is terrible. Share this now!")
        claims = extract_claims(text)
        self.assertEqual(len(claims), 1)
        self.assertIn("$4 million", claims[0])


class TestSearchFactChecks(unittest.TestCase):
    SAMPLE_JSON = (
        '{"claims": [{"text": "The city library closed in 2020", '
        '"claimant": "A social media post", '
        '"claimDate": "2024-01-15T00:00:00Z", "claimReview": ['
        '{"publisher": {"name": "Maine Fact Check", '
        '"site": "mainefactcheck.example"}, '
        '"url": "https://example.com/factcheck/library", '
        '"title": "No, the city library did not close in 2020", '
        '"textualRating": "False", '
        '"reviewDate": "2024-02-01T00:00:00Z"}]}]}')

    def _stub(self, payload, record=None):
        import io

        class _Resp:
            def __enter__(self):
                return io.StringIO(payload)

            def __exit__(self, *exc):
                return False

        def fake_urlopen(request, timeout=None):
            if record is not None:
                record.append(request.full_url)
            return _Resp()

        return fake_urlopen

    def test_parses_review(self):
        found = search_fact_checks(
            "The city library closed in 2020", "test-key",
            urlopen=self._stub(self.SAMPLE_JSON))
        self.assertIsNone(found["error"])
        self.assertEqual(found["claimant"], "A social media post")
        self.assertEqual(found["claim_date"], "2024-01-15T00:00:00Z")
        self.assertEqual(len(found["reviews"]), 1)
        review = found["reviews"][0]
        self.assertEqual(review["publisher"], "Maine Fact Check")
        self.assertEqual(review["title"],
                         "No, the city library did not close in 2020")
        self.assertEqual(review["textualRating"], "False")
        self.assertEqual(review["url"],
                         "https://example.com/factcheck/library")

    def test_request_url_has_params(self):
        record = []
        search_fact_checks("The city library closed in 2020", "test-key",
                           urlopen=self._stub(self.SAMPLE_JSON, record))
        self.assertEqual(len(record), 1)
        self.assertIn("claims:search", record[0])
        self.assertIn("pageSize=3", record[0])
        self.assertIn("languageCode=en", record[0])
        self.assertIn("key=test-key", record[0])

    def test_no_claims_is_empty_not_error(self):
        found = search_fact_checks("An obscure claim nobody checked",
                                   "test-key",
                                   urlopen=self._stub('{"claims": []}'))
        self.assertIsNone(found["error"])
        self.assertEqual(found["reviews"], [])

    def test_reviews_capped_at_three(self):
        import json
        payload = json.dumps({"claims": [
            {"text": "claim one", "claimant": "a post",
             "claimReview": [
                 {"publisher": {"name": "Checker One"},
                  "url": "https://example.com/1", "title": "t1",
                  "textualRating": "False"},
                 {"publisher": {"name": "Checker Two"},
                  "url": "https://example.com/2", "title": "t2",
                  "textualRating": "False"}]},
            {"text": "claim two", "claimant": "a post",
             "claimReview": [
                 {"publisher": {"name": "Checker Three"},
                  "url": "https://example.com/3", "title": "t3",
                  "textualRating": "False"},
                 {"publisher": {"name": "Checker Four"},
                  "url": "https://example.com/4", "title": "t4",
                  "textualRating": "False"}]},
        ]})
        found = search_fact_checks("claim one", "test-key",
                                   urlopen=self._stub(payload))
        self.assertEqual(len(found["reviews"]), 3)
        self.assertEqual(found["reviews"][2]["publisher"], "Checker Three")

    def test_network_failure_is_plain_error(self):
        import urllib.error

        def failing(request, timeout=None):
            raise urllib.error.URLError("no network")

        found = search_fact_checks("The city library closed in 2020",
                                   "test-key", urlopen=failing)
        self.assertEqual(found["reviews"], [])
        self.assertIn("could not be reached", found["error"])

    def test_bad_json_is_plain_error(self):
        found = search_fact_checks("The city library closed in 2020",
                                   "test-key",
                                   urlopen=self._stub('not json at all'))
        self.assertEqual(found["reviews"], [])
        self.assertIsNotNone(found["error"])


class TestCheckClaims(unittest.TestCase):
    TEXT = ("The mayor said the library will cost $4 million and open in "
            "2027. The city council voted 9 to 2 to approve it.")

    def _review_search(self, claim, api_key):
        return {"claim": claim, "claimant": "A post",
                "claim_date": "2024-01-15",
                "reviews": [{"publisher": "Maine Fact Check", "site": "",
                             "title": "No, the city library did not close",
                             "textualRating": "False",
                             "url": "https://example.com/factcheck/library",
                             "reviewDate": "2024-02-01"}],
                "error": None}

    def _no_match_search(self, claim, api_key):
        return {"claim": claim, "claimant": None, "claim_date": None,
                "reviews": [], "error": None}

    def _failing_search(self, claim, api_key):
        return {"claim": claim, "claimant": None, "claim_date": None,
                "reviews": [],
                "error": "The fact-check service could not be reached."}

    def test_no_key_means_not_checked_with_search_link(self):
        result = check_claims(self.TEXT)
        self.assertFalse(result["checked_live"])
        self.assertEqual(len(result["claims"]), 2)
        for entry in result["claims"]:
            self.assertEqual(entry["status"], "not checked")
            self.assertIn("toolbox.google.com/factcheck/explorer/search/",
                          entry["search_url"])
            # The link carries the claim itself, URL-encoded.
            self.assertIn("%20", entry["search_url"])

    def test_checked_status_with_review(self):
        result = check_claims(self.TEXT, api_key="test-key",
                              search_fn=self._review_search)
        self.assertTrue(result["checked_live"])
        for entry in result["claims"]:
            self.assertEqual(entry["status"], "checked")
            self.assertEqual(entry["reviews"][0]["publisher"],
                             "Maine Fact Check")
            self.assertEqual(entry["reviews"][0]["textualRating"], "False")

    def test_no_match_status(self):
        result = check_claims(self.TEXT, api_key="test-key",
                              search_fn=self._no_match_search)
        for entry in result["claims"]:
            self.assertEqual(entry["status"], "no fact-check found")
            self.assertEqual(entry["reviews"], [])

    def test_lookup_error_status_keeps_link(self):
        result = check_claims(self.TEXT, api_key="test-key",
                              search_fn=self._failing_search)
        for entry in result["claims"]:
            self.assertEqual(entry["status"], "error")
            self.assertIn("could not be reached", entry["note"])
            self.assertIn("toolbox.google.com", entry["search_url"])

    def test_no_claims_means_empty(self):
        result = check_claims("Wake up! Share this now!")
        self.assertEqual(result["claims"], [])
        self.assertFalse(result["checked_live"])

    def test_explorer_link_encodes_claim(self):
        link = factcheck_explorer_link("The library closed in 2020")
        self.assertTrue(link.startswith(
            "https://toolbox.google.com/factcheck/explorer/search/"))
        self.assertIn("The%20library%20closed%20in%202020", link)


class TestFactcheckSection(unittest.TestCase):
    def test_checked_shows_publisher_rating_and_link(self):
        factcheck = {"claims": [{
            "claim": "The city library closed in 2020",
            "status": "checked",
            "reviews": [{"publisher": "Maine Fact Check",
                         "title": "No, the city library did not close",
                         "textualRating": "False",
                         "url": "https://example.com/factcheck/library"}],
            "search_url": "https://toolbox.google.com/factcheck/explorer/search/x",
            "note": ""}], "checked_live": True}
        section = build_factcheck_section(factcheck)
        self.assertIn("WHAT THE SOURCES SAY", section)
        self.assertIn("Maine Fact Check", section)
        self.assertIn('"False"', section)
        self.assertIn("https://example.com/factcheck/library", section)
        self.assertIn("never calls a post true or false", section)

    def test_no_match_says_so_plainly(self):
        factcheck = {"claims": [{
            "claim": "The city council voted 9 to 2",
            "status": "no fact-check found", "reviews": [],
            "search_url": "https://toolbox.google.com/x", "note": ""}],
            "checked_live": True}
        section = build_factcheck_section(factcheck)
        self.assertIn("No fact-check found", section)
        self.assertIn("does not mean it is true or false", section)

    def test_not_checked_has_search_link(self):
        factcheck = {"claims": [{
            "claim": "The city council voted 9 to 2",
            "status": "not checked", "reviews": [],
            "search_url": "https://toolbox.google.com/factcheck/explorer/search/y",
            "note": ""}], "checked_live": False}
        section = build_factcheck_section(factcheck)
        self.assertIn("Not checked", section)
        self.assertIn("toolbox.google.com", section)

    def test_error_shows_failure_and_link(self):
        factcheck = {"claims": [{
            "claim": "The city council voted 9 to 2",
            "status": "error", "reviews": [],
            "search_url": "https://toolbox.google.com/factcheck/explorer/search/y",
            "note": "The fact-check service could not be reached."}],
            "checked_live": True}
        section = build_factcheck_section(factcheck)
        self.assertIn("lookup failed", section)
        self.assertIn("could not be reached", section)

    def test_no_claims_says_nothing_to_look_up(self):
        section = build_factcheck_section({"claims": [], "checked_live": False})
        self.assertIn("No checkable claims were found", section)


class TestFactcheckReport(unittest.TestCase):
    def test_report_includes_section_by_default_no_key(self):
        post = base_post(
            text="The mayor said the library will cost $4 million and open in 2027.")
        report = build_report(post, score_post(post))
        self.assertIn("WHAT THE SOURCES SAY", report)
        self.assertIn('Claim: "The mayor said the library will cost $4 million and open in 2027."', report)
        self.assertIn("Not checked", report)
        self.assertLess(report.index("WHAT THE SOURCES SAY"),
                        report.index("HOW THIS WAS CHECKED"))
        self.assertLess(report.index("ORIGIN"),
                        report.index("WHAT THE SOURCES SAY"))

    def test_report_with_checked_factcheck(self):
        post = base_post(
            text="The city library closed in 2020.")
        factcheck = {"claims": [{
            "claim": "The city library closed in 2020",
            "status": "checked",
            "reviews": [{"publisher": "Maine Fact Check",
                         "title": "No, the city library did not close",
                         "textualRating": "False",
                         "url": "https://example.com/factcheck/library"}],
            "search_url": "https://toolbox.google.com/x", "note": ""}],
            "checked_live": True}
        report = build_report(post, score_post(post), factcheck=factcheck)
        self.assertIn("Maine Fact Check", report)
        self.assertIn('"False"', report)

    def test_how_checked_names_factcheck_step(self):
        post = base_post(
            text="The mayor said the library will cost $4 million.")
        result = score_post(post)
        checked = build_how_checked(
            post, result,
            factcheck={"claims": [{
                "claim": "The mayor said the library will cost $4 million.",
                "status": "not checked", "reviews": [],
                "search_url": "https://toolbox.google.com/x", "note": ""}],
                "checked_live": False})
        self.assertIn("Fact-checking:", checked)
        self.assertIn("no fact-check key is set up", checked)

    def test_how_checked_live_factcheck(self):
        post = base_post(text="The city library closed in 2020.")
        result = score_post(post)
        checked = build_how_checked(
            post, result,
            factcheck={"claims": [{
                "claim": "The city library closed in 2020",
                "status": "checked",
                "reviews": [{"publisher": "Maine Fact Check"}],
                "search_url": "https://toolbox.google.com/x", "note": ""}],
                "checked_live": True})
        self.assertIn("1 of them had already been fact-checked", checked)

    def test_report_without_claims_says_so(self):
        post = base_post(text="The library book sale is on Saturday.")
        report = build_report(post, score_post(post))
        self.assertIn("No checkable claims were found", report)


class TestFactcheckApiKey(unittest.TestCase):
    def test_env_key_wins(self):
        import os
        old = os.environ.get("FACTCHECK_API_KEY")
        os.environ["FACTCHECK_API_KEY"] = "fc-test-key"
        try:
            self.assertEqual(factcheck_api_key(), "fc-test-key")
        finally:
            if old is None:
                del os.environ["FACTCHECK_API_KEY"]
            else:
                os.environ["FACTCHECK_API_KEY"] = old

    def test_no_key_is_none(self):
        import os
        old = os.environ.pop("FACTCHECK_API_KEY", None)
        try:
            self.assertIsNone(factcheck_api_key())
        finally:
            if old is not None:
                os.environ["FACTCHECK_API_KEY"] = old


class TestFactcheckWeb(unittest.TestCase):
    def test_form_page_mentions_fact_checking(self):
        import app as webapp
        html = webapp.form_page()
        self.assertIn("fact-check", html.lower())
        self.assertIn("published fact-checkers", html)

    def test_final_post_text_feeds_claims(self):
        import app as webapp
        form = {
            "text": "The mayor said the library will cost $4 million.",
            "ocr_text": "",
            "text_source": "typed",
            "ocr_note": "",
            "account_name": "",
            "account_type": "ordinary",
            "post_date": "",
            "post_url": "",
            "age_months": "",
            "has_photo": "",
            "followers": "",
            "following": "",
            "generic_name": "",
            "links_json": "[]",
        }
        post = webapp._final_post(form)
        claims = extract_claims(post["text"])
        self.assertEqual(len(claims), 1)
        self.assertIn("$4 million", claims[0])


class TestOrdinaryPostsRegression(unittest.TestCase):
    """The 20 ordinary Maine posts from the Nov 30 hand tests must NOT
    auto-fire B1 under the v5 rule (2+ distinct loaded words). The
    texts are read from the hand-test files, not copied here, so the
    guard tracks the files as they stand."""

    FILES = ("Hand_Test_Posts.md", "Hand_Test_Posts_Round2.md")

    def _ordinary_posts(self, filename):
        import os
        here = os.path.dirname(os.path.abspath(__file__))
        path = os.path.join(here, "..", filename)
        if not os.path.exists(path):
            self.skipTest("hand-test file not present: %s" % filename)
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        part2 = lines[lines.index("## PART 2 — Ordinary, non-propaganda posts (11–20)") + 1:]
        posts = []
        current = None
        for line in part2:
            if line.startswith("### "):
                if current:
                    posts.append(" ".join(current))
                current = []
            elif line.startswith("> ") and current is not None:
                current.append(line[2:].strip().strip('"'))
        if current:
            posts.append(" ".join(current))
        return posts

    def test_all_twenty_ordinary_posts_do_not_autofire_b1(self):
        for filename in self.FILES:
            posts = self._ordinary_posts(filename)
            self.assertEqual(len(posts), 10, filename)
            for text in posts:
                words = detect_b1_preflag(text)
                self.assertLess(
                    len(words), 2,
                    "%s: %r matched %s" % (filename, text[:60], words))
                result = score_post(base_post(text=text))
                self.assertNotIn("B1", result["fired"],
                                 "%s: %r" % (filename, text[:60]))


class TestB1WebOverride(unittest.TestCase):
    def _form(self, text, **extra):
        form = {
            "text": text,
            "ocr_text": "",
            "text_source": "typed",
            "ocr_note": "",
            "account_name": "",
            "account_type": "ordinary",
            "post_date": "",
            "post_url": "",
            "age_months": "",
            "has_photo": "",
            "followers": "",
            "following": "",
            "generic_name": "",
            "links_json": "[]",
        }
        form.update(extra)
        return form

    def test_check_page_preticks_b1_when_autofired(self):
        import app as webapp
        post = base_post(text="This is a total hoax, wake up!")
        result = score_post(post)
        html = webapp.check_page(post, result, [])
        self.assertIn(
            '<input type="checkbox" name="c_B1" value="yes" checked>',
            html)
        self.assertIn('name="b1_auto" value="yes"', html)

    def test_check_page_single_match_not_preticked(self):
        import app as webapp
        post = base_post(text="This is a total hoax!")
        result = score_post(post)
        html = webapp.check_page(post, result, [])
        self.assertIn(
            '<input type="checkbox" name="c_B1" value="yes">', html)
        self.assertNotIn('name="b1_auto"', html)

    def test_final_post_override_flag_when_unticked(self):
        import app as webapp
        post = webapp._final_post(
            self._form("This is a total hoax, wake up!",
                       b1_auto="yes"))
        self.assertTrue(post.get("b1_override"))

    def test_final_post_no_override_when_left_ticked(self):
        import app as webapp
        post = webapp._final_post(
            self._form("This is a total hoax, wake up!",
                       b1_auto="yes", c_B1="yes"))
        self.assertNotIn("b1_override", post)
        self.assertTrue(post["manual"]["B1"]["fired"])

    def test_override_roundtrip_suppresses_b1(self):
        import app as webapp
        post = webapp._final_post(
            self._form("This is a total hoax, wake up!",
                       b1_auto="yes"))
        result = score_post(post)
        self.assertNotIn("B1", result["fired"])


if __name__ == "__main__":
    unittest.main()
