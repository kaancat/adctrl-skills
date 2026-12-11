"""Tests for win_back.py. Run: python3 -m unittest discover -s tests/win-back

The fixture is Harbour Light Weddings, a made-up wedding photographer, with 30 days of made-up
Google Analytics numbers and the audience, campaign and ad in the JSON shape the skill tells the
model to write.
"""

import copy
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "plugins", "win-back", "skills", "win-back", "scripts"))
import win_back as wb  # noqa: E402

with open(os.path.join(HERE, "fixtures", "harbour-light-weddings.json"), encoding="utf-8") as f:
    DRAFT = json.load(f)


def draft():
    return copy.deepcopy(DRAFT)


def errors(d):
    return wb.check(d)[0].errors


def warnings(d):
    return wb.check(d)[0].warnings


def has(items, text):
    return any(text in i for i in items)


class FindThePage(unittest.TestCase):
    def test_picks_the_packages_page(self):
        ranked, c = wb.find(draft())
        self.assertEqual(c.errors, [])
        page = wb.chosen(draft(), ranked)
        self.assertEqual(page["path"], "/packages/")
        self.assertEqual((page["users"], page["enquiries"], page["left"]), (900, 11, 889))
        self.assertTrue(page["exact"])

    def test_price_pages_rank_before_busier_pages(self):
        ranked, _ = wb.find(draft())
        self.assertEqual(ranked[0]["path"], "/packages/")
        self.assertEqual(ranked[1]["path"], "/")

    def test_without_a_funnel_number_left_is_a_floor(self):
        d = draft()
        del d["pages"][1]["enquiries_after"]
        ranked, c = wb.find(d)
        page = wb.chosen(d, ranked)
        self.assertEqual((page["enquiries"], page["left"]), (14, 886))
        self.assertFalse(page["exact"])
        self.assertTrue(has(c.warnings, "at least"))

    def test_the_most_people_who_left_wins_among_price_pages(self):
        d = draft()
        d["page"] = ""
        d["pages"].append({"path": "/pricing/elopements/", "users": 1500, "enquiries_after": 2})
        ranked, _ = wb.find(d)
        self.assertEqual(wb.chosen(d, ranked)["path"], "/pricing/elopements/")

    def test_price_words_in_other_languages_and_titles(self):
        for row in ({"path": "/priser/"}, {"path": "/x/", "title": "Rates"}, {"path": "/investment/"}):
            self.assertTrue(wb.is_price_page(row), row)
        self.assertFalse(wb.is_price_page({"path": "/blog/"}))
        self.assertTrue(wb.is_price_page({"path": "/what-it-takes/", "price_page": True}))

    def test_no_price_page_asks_the_user(self):
        d = draft()
        d["pages"] = [p for p in d["pages"] if p["path"] != "/packages/"]
        d["page"] = ""
        _, c = wb.find(d)
        self.assertTrue(has(c.errors, "ask the user which page"))

    def test_more_enquiries_than_people_is_refused(self):
        d = draft()
        d["pages"][1]["enquiries_after"] = 901
        self.assertTrue(has(wb.find(d)[1].errors, "more enquiries"))

    def test_a_small_page_gets_a_warning(self):
        d = draft()
        d["pages"][1]["users"] = 120
        d["pages"][1]["enquiries_after"] = 3
        self.assertTrue(has(wb.find(d)[1].warnings, "list will stay small"))

    def test_missing_period_and_event(self):
        d = draft()
        d["analytics"] = {}
        errs = wb.find(d)[1].errors
        self.assertTrue(has(errs, "analytics.days"))
        self.assertTrue(has(errs, "analytics.enquiry_event"))
        self.assertTrue(has(errs, "analytics.enquiries"))

    def test_page_must_be_listed(self):
        d = draft()
        d["page"] = "/rates/"
        self.assertTrue(has(wb.find(d)[1].errors, "not one of the pages"))


class Audience(unittest.TestCase):
    def test_the_example_passes(self):
        self.assertEqual(errors(draft()), [])

    def test_pixel_must_be_on_the_site(self):
        d = draft()
        d["audience"]["pixel_on_site"] = False
        self.assertTrue(has(errors(d), "pixel must be on the site"))
        del d["audience"]["pixel_on_site"]
        self.assertTrue(has(errors(d), "pixel must be on the site"))

    def test_retention_is_1_to_180_days(self):
        for bad in (0, 181, 30.5, "30", True):
            d = draft()
            d["audience"]["retention_days"] = bad
            self.assertTrue(has(errors(d), "retention_days"), bad)
        for good in (1, 180):
            d = draft()
            d["audience"]["retention_days"] = good
            self.assertEqual(errors(d), [], good)

    def test_no_backfill(self):
        d = draft()
        d["audience"]["prefill"] = True
        self.assertTrue(has(errors(d), "fills from the day it is made"))

    def test_the_rule_cannot_exclude(self):
        d = draft()
        d["audience"]["exclude"] = ["https://harbourlight.example/thank-you"]
        self.assertTrue(has(errors(d), "only includes people"))

    def test_homepage_rule_would_match_everything(self):
        d = draft()
        d["audience"]["url_contains"] = ["https://harbourlight.example/"]
        self.assertTrue(has(errors(d), "match every page"))

    def test_rule_must_be_https_on_the_users_site_without_query(self):
        cases = {
            "http://harbourlight.example/packages": "https://",
            "https://harbourlight.example/packages?utm_source=ig": "no ?query",
            "https://harbourlight.example/packages#prices": "no ?query",
            "https://otherphotographer.example/packages": "not on the user's website",
            "https://localhost/packages": "not a public website",
            "/packages": "https://",
        }
        for url, msg in cases.items():
            d = draft()
            d["audience"]["url_contains"] = [url]
            self.assertTrue(has(errors(d), msg), url)

    def test_subdomain_counts_as_the_users_site(self):
        d = draft()
        d["audience"]["url_contains"] = ["https://www.harbourlight.example/packages"]
        self.assertEqual(errors(d), [])

    def test_up_to_20_addresses_no_duplicates(self):
        d = draft()
        d["audience"]["url_contains"] = ["https://harbourlight.example/packages/%d" % i for i in range(21)]
        self.assertTrue(has(errors(d), "at most 20"))
        d["audience"]["url_contains"] = ["https://harbourlight.example/packages", "https://harbourlight.example/PACKAGES"]
        self.assertTrue(has(errors(d), "listed twice"))

    def test_a_string_rule_is_accepted(self):
        d = draft()
        d["audience"]["url_contains"] = "https://harbourlight.example/packages"
        self.assertEqual(errors(d), [])

    def test_warns_when_rule_misses_the_page(self):
        d = draft()
        d["audience"]["url_contains"] = ["https://harbourlight.example/portfolio"]
        self.assertTrue(has(warnings(d), "none of the addresses contains /packages/"))


class AdAndCampaign(unittest.TestCase):
    def test_ad_must_not_say_they_were_tracked(self):
        for line in ("You looked at our packages last week.", "We noticed you were on our prices page",
                     "You visited our site, come back!", "Still thinking about our packages?"):
            d = draft()
            d["ad"]["primary_text"] = line
            self.assertTrue(has(errors(d), "tracked"), line)

    def test_the_reels_line_is_fine(self):
        d = draft()
        d["ad"]["primary_text"] = "Still looking for your photographer? Our 2027 dates are filling up."
        self.assertEqual(errors(d), [])

    def test_link_on_the_users_site(self):
        d = draft()
        d["ad"]["link"] = "https://instagram.com/harbourlight"
        self.assertTrue(has(errors(d), "not the user's website"))

    def test_cta_must_be_metas(self):
        d = draft()
        d["ad"]["cta"] = "Grab it"
        self.assertTrue(has(errors(d), "isn't a call to action"))
        d["ad"]["cta"] = "Get quote"
        self.assertEqual(errors(d), [])

    def test_creative_and_text_required(self):
        d = draft()
        d["ad"]["creative"] = ""
        d["ad"]["headline"] = ""
        errs = errors(d)
        self.assertTrue(has(errs, "ad.creative"))
        self.assertTrue(has(errs, "ad.headline"))

    def test_long_text_warns(self):
        d = draft()
        d["ad"]["headline"] = "Your 2027 wedding date might still be free, so check it today"
        self.assertTrue(has(warnings(d), "ad.headline"))

    def test_budget_objective_countries(self):
        d = draft()
        d["campaign"].update(daily_budget=0, objective="win", countries=["usa"])
        errs = errors(d)
        for msg in ("daily_budget", "campaign.objective", "two-letter"):
            self.assertTrue(has(errs, msg), msg)


class Outputs(unittest.TestCase):
    def test_plan_is_paused_and_targets_only_the_audience(self):
        c, page, plan = wb.check(draft())
        self.assertEqual(c.errors, [])
        self.assertEqual(plan["status"], "PAUSED")
        for part in ("campaign", "ad_set", "ad"):
            self.assertEqual(plan[part]["status"], "PAUSED")
        self.assertEqual(plan["ad_set"]["audience"], plan["audience"]["name"])
        self.assertIs(plan["audience"]["prefill"], False)
        self.assertEqual(plan["audience"]["retention_days"], 30)
        self.assertEqual(plan["campaign"]["objective"], "OUTCOME_LEADS")
        self.assertEqual(plan["ad"]["cta"], "BOOK_NOW")

    def test_brief_says_the_numbers_and_the_limits(self):
        c, page, plan = wb.check(draft())
        brief = wb.write_brief(draft(), page, plan)
        self.assertIn("900 people opened /packages/", brief)
        self.assertIn("889 left", brief)
        self.assertIn("starts empty and fills from the day you make it", brief)
        self.assertIn("only adds people", brief)
        self.assertIn("`/packages`", brief)
        self.assertIn("USD 10.00 a day", brief)

    def test_brief_says_at_least_without_funnel(self):
        d = draft()
        del d["pages"][1]["enquiries_after"]
        c, page, plan = wb.check(d)
        self.assertIn("at least 886 left", wb.write_brief(d, page, plan))

    def test_cli_build_writes_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "d.json")
            with open(src, "w", encoding="utf-8") as f:
                json.dump(draft(), f)
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = wb.main(["build", src, "--brief", os.path.join(tmp, "b.md"), "--plan", os.path.join(tmp, "p.json")])
            self.assertEqual(code, 0)
            self.assertIn("Draft passes", buf.getvalue())
            with open(os.path.join(tmp, "p.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["status"], "PAUSED")

    def test_cli_fails_with_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = draft()
            d["audience"]["pixel_on_site"] = False
            src = os.path.join(tmp, "d.json")
            with open(src, "w", encoding="utf-8") as f:
                json.dump(d, f)
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = wb.main(["build", src])
            self.assertEqual(code, 1)
            self.assertIn("error(s)", buf.getvalue())

    def test_cli_find(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "d.json")
            with open(src, "w", encoding="utf-8") as f:
                json.dump(draft(), f)
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = wb.main(["find", src])
            self.assertEqual(code, 0)
            self.assertIn("The page: /packages/", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
