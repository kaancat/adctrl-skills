"""Tests for competitor_ads.py. Run: python3 -m unittest discover -s tests/competitor-ads

The fixture is Wick & Co, a made-up candle brand, as read from the Ad Library, and Northlight
Candles, a made-up shop writing its own versions, in the JSON shape the skill tells the model to write.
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
sys.path.insert(0, os.path.join(HERE, "..", "..", "plugins", "competitor-ads", "skills", "competitor-ads", "scripts"))
import competitor_ads as ca  # noqa: E402

with open(os.path.join(HERE, "fixtures", "wick-and-co.json"), encoding="utf-8") as f:
    DRAFT = json.load(f)


def draft():
    return copy.deepcopy(DRAFT)


def errors(d):
    return ca.check(d)[0].errors


def warnings(d):
    return ca.check(d)[0].warnings


def has(items, text):
    return any(text in i for i in items)


class Ranking(unittest.TestCase):
    def test_ranks_by_days_running(self):
        ranked, c = ca.rank(draft())
        self.assertEqual(c.errors, [])
        self.assertEqual([a["id"] for a in ranked[:3]], ["100000000000001", "100000000000002", "100000000000003"])
        self.assertEqual(ranked[0]["days"], 283)
        self.assertEqual([a["rank"] for a in ranked], [1, 2, 3, 4, 5])

    def test_versions_break_a_tie(self):
        d = draft()
        d["library_ads"][1]["started"] = d["library_ads"][2]["started"] = "2026-03-19"
        d["library_ads"][2]["versions"] = 9
        ranked, _ = ca.rank(d)
        self.assertEqual(ranked[1]["id"], "100000000000003")

    def test_versions_count_once_not_per_copy(self):
        # Five identical ads are one library entry with versions 5, not five entries.
        ranked, _ = ca.rank(draft())
        self.assertEqual(len(ranked), 5)
        self.assertEqual(ranked[0]["versions"], 5)

    def test_inactive_ads_left_out(self):
        d = draft()
        d["library_ads"][0]["ended"] = "2026-11-01"
        ranked, c = ca.rank(d)
        self.assertNotIn("100000000000001", [a["id"] for a in ranked])
        self.assertTrue(has(c.warnings, "stopped running"))

    def test_new_ad_in_top_three_is_flagged(self):
        d = draft()
        d["library_ads"] = d["library_ads"][3:]
        ranked, c = ca.rank(d)
        self.assertTrue(has(c.warnings, "too new"))
        self.assertTrue(has(c.warnings, "only 2 active ad"))

    def test_dates_in_library_wording(self):
        d = draft()
        d["library_ads"][0]["started"] = "2 Mar 2026"
        d["library_ads"][1]["started"] = "Mar 19, 2026"
        ranked, c = ca.rank(d)
        self.assertEqual(c.errors, [])
        self.assertEqual(ranked[0]["days"], 283)

    def test_bad_inputs(self):
        d = draft()
        d["library_ads"][0]["started"] = "last spring"
        d["library_ads"][1]["started"] = ""
        d["library_ads"][2]["started"] = "2027-01-01"
        d["library_ads"][3]["versions"] = 0
        d["library_ads"][4]["id"] = d["library_ads"][3]["id"]
        c = ca.rank(d)[1]
        self.assertTrue(has(c.errors, "can't read the date"))
        self.assertTrue(has(c.errors, "no start date"))
        self.assertTrue(has(c.errors, "starts after as_of"))
        self.assertTrue(has(c.errors, "versions must be"))
        self.assertTrue(has(c.errors, "listed twice"))

    def test_no_ads(self):
        d = draft()
        d["library_ads"] = []
        self.assertTrue(has(ca.rank(d)[1].errors, "no ads"))

    def test_rank_command_prints_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "d.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(draft(), f)
            out = io.StringIO()
            with redirect_stdout(out):
                code = ca.main(["rank", path])
        self.assertEqual(code, 0)
        self.assertIn("<- top 3", out.getvalue())
        self.assertEqual(out.getvalue().count("<- top 3"), 3)


class Build(unittest.TestCase):
    def test_fixture_passes(self):
        c, ranked, plan = ca.check(draft())
        self.assertEqual(c.errors, [])
        self.assertEqual(plan["campaign"]["objective"], "OUTCOME_SALES")
        self.assertEqual(plan["ad_set"]["daily_budget"], 30.0)
        self.assertEqual(len(plan["ads"]), 3)

    def test_everything_paused(self):
        plan = ca.check(draft())[2]
        self.assertEqual(plan["status"], "PAUSED")
        self.assertEqual(plan["campaign"]["status"], "PAUSED")
        self.assertEqual(plan["ad_set"]["status"], "PAUSED")
        self.assertTrue(all(a["status"] == "PAUSED" for a in plan["ads"]))

    def test_copied_words_rejected(self):
        d = draft()
        d["my_ads"][1]["primary_text"] = "The gift they will actually use. Four candles, all under $30."
        self.assertTrue(has(errors(d), "copies the competitor's words"))

    def test_short_shared_phrase_allowed(self):
        d = draft()
        d["my_ads"][1]["headline"] = "Gifts under $30"  # 3 words: a common phrase, not copying
        self.assertFalse(has(errors(d), "copies"))

    def test_competitor_brand_rejected(self):
        d = draft()
        d["my_ads"][0]["primary_text"] = "Better than Wick & Co, and poured in Portland."
        self.assertTrue(has(errors(d), "names the competitor"))

    def test_competitor_link_rejected(self):
        d = draft()
        d["my_ads"][0]["link"] = "https://wickandco.example/products/fig-cedar"
        self.assertTrue(has(errors(d), "not the user's website"))

    def test_user_site_cant_be_competitor(self):
        d = draft()
        d["business"]["url"] = "https://www.wickandco.example"
        self.assertTrue(has(errors(d), "competitor's website"))

    def test_subdomain_link_allowed(self):
        d = draft()
        d["my_ads"][0]["link"] = "https://shop.northlightcandles.example/sea-salt"
        self.assertEqual(errors(d), [])

    def test_competitor_creative_rejected(self):
        d = draft()
        d["my_ads"][0]["creative"] = "Their video, re-cut with our logo"
        self.assertTrue(has(errors(d), "user's own"))
        d["my_ads"][0]["creative"] = ""
        self.assertTrue(has(errors(d), "own photos or videos"))

    def test_results_claims_rejected(self):
        d = draft()
        d["analysis"]["100000000000001"]["angle"] = "Their top-performing ad, with a high ROAS."
        self.assertTrue(has(errors(d), "doesn't show for ordinary ads"))
        d = draft()
        d["analysis"]["100000000000002"]["offer"] = "They must be spending thousands on it."
        self.assertTrue(has(errors(d), "spending"))

    def test_analysis_needed_for_each_top_ad(self):
        d = draft()
        del d["analysis"]["100000000000003"]
        d["analysis"]["100000000000002"]["first_line"] = ""
        e = errors(d)
        self.assertTrue(has(e, "analysis[100000000000003]"))
        self.assertTrue(has(e, "first_line is empty"))

    def test_every_top_ad_needs_a_version(self):
        d = draft()
        d["my_ads"].pop()
        self.assertTrue(has(errors(d), "no version of top ad 100000000000003"))

    def test_unknown_based_on(self):
        d = draft()
        d["my_ads"][0]["based_on"] = "999"
        self.assertTrue(has(errors(d), "not a library ID"))

    def test_version_of_lower_ranked_ad_warns(self):
        d = draft()
        extra = copy.deepcopy(d["my_ads"][0])
        extra["based_on"] = "100000000000004"
        d["my_ads"].append(extra)
        self.assertTrue(has(warnings(d), "not in the top 3"))

    def test_cta(self):
        d = draft()
        d["my_ads"][0]["cta"] = "Buy it now please"
        self.assertTrue(has(errors(d), "isn't one Meta offers"))
        d["my_ads"][0]["cta"] = "LEARN_MORE"
        self.assertFalse(has(errors(d), "Meta offers"))
        d["my_ads"][0]["cta"] = ""
        self.assertTrue(has(errors(d), "call to action is empty"))

    def test_campaign_fields(self):
        d = draft()
        d["campaign"]["objective"] = "make money"
        d["campaign"]["daily_budget"] = 0
        d["campaign"]["countries"] = ["usa"]
        e = errors(d)
        self.assertTrue(has(e, "campaign.objective"))
        self.assertTrue(has(e, "user picks a daily budget"))
        self.assertTrue(has(e, "two-letter country code"))

    def test_long_text_warns_not_errors(self):
        d = draft()
        d["my_ads"][0]["primary_text"] = "Strike the match. " + "Sea salt and driftwood, poured by hand. " * 5
        d["my_ads"][0]["headline"] = "Sea Salt and Driftwood Soy Candle in Amber Glass"
        c = ca.check(d)[0]
        self.assertEqual(c.errors, [])
        self.assertTrue(has(c.warnings, "primary_text is"))
        self.assertTrue(has(c.warnings, "headline is"))

    def test_brief_and_plan_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "d.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(draft(), f)
            brief, plan = os.path.join(tmp, "brief.md"), os.path.join(tmp, "plan.json")
            with redirect_stdout(io.StringIO()) as out:
                code = ca.main(["build", path, "--brief", brief, "--plan", plan])
            self.assertEqual(code, 0, out.getvalue())
            self.assertIn("Draft passes: 3 ads, all paused.", out.getvalue())
            with open(brief, encoding="utf-8") as f:
                text = f.read()
            self.assertIn("no spend or sales", text)
            self.assertIn("| 1 | 2026-03-02 | 283 | 5 | video |", text)
            self.assertIn("Call to action: Shop now", text)
            self.assertNotIn("Close your eyes. Fig leaf", text.split("## Your versions")[1])
            with open(plan, encoding="utf-8") as f:
                p = json.load(f)
            self.assertEqual(p["ads"][0]["cta"], "SHOP_NOW")

    def test_build_fails_loudly(self):
        d = draft()
        d["my_ads"] = []
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "d.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(d, f)
            with redirect_stdout(io.StringIO()) as out:
                code = ca.main(["build", path])
        self.assertEqual(code, 1)
        self.assertIn("error(s)", out.getvalue())

    def test_example_matches_fixture(self):
        example = os.path.join(HERE, "..", "..", "plugins", "competitor-ads", "skills", "competitor-ads", "examples",
                               "wick-and-co.json")
        with open(example, encoding="utf-8") as f:
            self.assertEqual(json.load(f), DRAFT)


if __name__ == "__main__":
    unittest.main()
