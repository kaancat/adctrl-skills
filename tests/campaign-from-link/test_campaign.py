"""Tests for campaign.py. Run: python3 -m unittest discover -s tests/campaign-from-link

The fixture is a drafted campaign for Harbor Dental, a made-up clinic, in the JSON shape the
skill tells the model to write.
"""

import copy
import csv
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "plugins", "campaign-from-link", "skills", "campaign-from-link",
                                "scripts"))
import campaign  # noqa: E402

with open(os.path.join(HERE, "fixtures", "harbor-dental.json"), encoding="utf-8") as f:
    DRAFT = json.load(f)


def errors(draft):
    return campaign.check(draft)[0].errors


class CleanDraft(unittest.TestCase):
    def test_fixture_passes(self):
        c, budget, strategy = campaign.check(DRAFT)
        self.assertEqual(c.errors, [])
        self.assertEqual(budget, 55.0)
        self.assertEqual(strategy, "Maximize clicks")

    def test_csv_rows(self):
        text = campaign.write_csv(DRAFT, "Maximize clicks")
        rows = list(csv.DictReader(io.StringIO(text)))
        kinds = {"campaign": 0, "group": 0, "keyword": 0, "ad": 0, "negative": 0, "sitelink": 0, "callout": 0}
        for r in rows:
            if r["Campaign type"]:
                kinds["campaign"] += 1
                self.assertEqual(r["Campaign status"], "Paused")
                self.assertEqual(r["Budget"], "55.00")
            elif r["Ad group status"]:
                kinds["group"] += 1
                self.assertEqual(r["Ad group status"], "Paused")
            elif r["Criterion Type"].startswith("Campaign Negative"):
                kinds["negative"] += 1
                self.assertEqual(r["Ad group"], "")
            elif r["Keyword"]:
                kinds["keyword"] += 1
                self.assertIn(r["Criterion Type"], ("Exact", "Phrase", "Broad"))
                self.assertEqual(r["Status"], "Paused")
            elif r["Ad type"]:
                kinds["ad"] += 1
                self.assertEqual(r["Headline 1"], "Harbor Dental Portland")
                self.assertEqual(r["Headline 1 position"], "1")
                self.assertTrue(r["Headline 15"])
                self.assertTrue(r["Description 4"])
                self.assertEqual(r["Status"], "Paused")
            elif r["Link text"]:
                kinds["sitelink"] += 1
            elif r["Callout text"]:
                kinds["callout"] += 1
        self.assertEqual(kinds, {"campaign": 1, "group": 3, "keyword": 15, "ad": 3, "negative": 7,
                                 "sitelink": 4, "callout": 5})
        self.assertEqual(len(rows), 38)

    def test_shipped_example_matches_fixture(self):
        with open(os.path.join(HERE, "..", "..", "plugins", "campaign-from-link", "skills", "campaign-from-link",
                               "examples", "harbor-dental.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), DRAFT)

    def test_budget_math(self):
        m = campaign.budget_math(DRAFT)
        self.assertEqual(m["clicks_per_month"], 250)
        self.assertEqual(m["daily_low"], round(250 * 4 / 30.4, 2))
        self.assertEqual(m["daily_high"], round(250 * 7 / 30.4, 2))
        self.assertEqual(m["cost_per_lead_low"], 50.0)
        self.assertEqual(m["cost_per_lead_high"], 87.5)

    def test_summary_mentions_paused_and_estimate(self):
        c, _, strategy = campaign.check(DRAFT)
        text = campaign.summary(DRAFT, strategy, campaign.budget_math(DRAFT), c.warnings)
        self.assertIn("**paused**", text)
        self.assertIn("Estimate, not a quote", text)
        self.assertIn("[pinned 1]", text)
        self.assertIn("Portland, Maine", text)

    def test_budget_outside_estimate_warns(self):
        d = copy.deepcopy(DRAFT)
        d["campaign"]["budget_daily"] = 150
        tmp = tempfile.mkdtemp()
        src = os.path.join(tmp, "d.json")
        with open(src, "w", encoding="utf-8") as f:
            json.dump(d, f)
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(campaign.main([src, "--check"]), 0)
        self.assertIn("outside the estimated range", buf.getvalue())

    def test_cli_writes_files(self):
        d = tempfile.mkdtemp()
        out_csv, out_md = os.path.join(d, "c.csv"), os.path.join(d, "s.md")
        code = campaign.main([os.path.join(HERE, "fixtures", "harbor-dental.json"), "--csv", out_csv,
                              "--summary", out_md])
        self.assertEqual(code, 0)
        self.assertTrue(os.path.getsize(out_csv) > 1000 and os.path.getsize(out_md) > 1000)

    def test_one_page_site_and_thin_budget_warn(self):
        d = copy.deepcopy(DRAFT)
        for g in d["ad_groups"]:
            g["final_url"] = "https://www.harbordental.example/"
        for i, sl in enumerate(d["sitelinks"]):
            sl["final_url"] = "https://www.harbordental.example/#s%d" % i
        d["campaign"]["budget_daily"] = 20
        c = campaign.check(d)[0]
        self.assertEqual(c.errors, [])
        joined = " ".join(c.warnings)
        self.assertIn("same page", joined)
        self.assertIn("sitelinks go to the same page", joined)
        self.assertIn("clicks a day across 3 ad groups", joined)
        self.assertEqual(campaign.check(DRAFT)[0].warnings, [])

    def test_summary_carries_cpc_cap(self):
        c, _, strategy = campaign.check(DRAFT)
        text = campaign.summary(DRAFT, strategy, campaign.budget_math(DRAFT), c.warnings)
        self.assertIn("maximum CPC bid limit to USD 6.50", text)
        self.assertIn("ad_groups[0] (Emergency dentist)", " ".join(errors(dict(DRAFT, ad_groups=[dict(
            DRAFT["ad_groups"][0], keywords=[{"text": "[x]", "match": "exact"}])]))))


class Rejections(unittest.TestCase):
    def mutate(self, fn):
        d = copy.deepcopy(DRAFT)
        fn(d)
        return errors(d)

    def test_long_headline_names_length(self):
        e = self.mutate(lambda d: d["ad_groups"][0]["ads"][0]["headlines"].__setitem__(
            3, {"text": "Toothache? Call Our Clinic Right Now"}))
        self.assertTrue(any("36 characters, limit 30" in x for x in e), e)

    def test_long_description(self):
        e = self.mutate(lambda d: d["ad_groups"][1]["ads"][0]["descriptions"].__setitem__(0, "x " * 46))
        self.assertTrue(any("limit 90" in x for x in e), e)

    def test_missing_pin(self):
        def unpin(d):
            d["ad_groups"][2]["ads"][0]["headlines"][0] = {"text": "Harbor Dental Portland"}
        self.assertTrue(any("pin the brand" in x for x in self.mutate(unpin)))

    def test_exclamation_in_headline(self):
        e = self.mutate(lambda d: d["ad_groups"][0]["ads"][0]["headlines"].__setitem__(1, {"text": "Call Now!"}))
        self.assertTrue(any("can't contain '!'" in x for x in e), e)

    def test_shouting(self):
        e = self.mutate(lambda d: d["ad_groups"][0]["ads"][0]["headlines"].__setitem__(1, {"text": "FREE Exam Today"}))
        self.assertEqual(e, [])
        e = self.mutate(lambda d: d["ad_groups"][0]["ads"][0]["headlines"].__setitem__(1, {"text": "URGENT Care"}))
        self.assertTrue(any("capital letters" in x for x in e), e)

    def test_duplicate_headline(self):
        e = self.mutate(lambda d: d["ad_groups"][0]["ads"][0]["headlines"].__setitem__(2, {"text": "emergency dentist today"}))
        self.assertTrue(any("duplicate headline" in x for x in e), e)

    def test_negative_blocking_own_keyword(self):
        e = self.mutate(lambda d: d["negatives"].append({"text": "cost", "match": "phrase"}))
        self.assertTrue(any("would block your own keyword 'tooth implant cost portland'" in x for x in e), e)
        e = self.mutate(lambda d: d["negatives"].append({"text": "emergency dentist", "match": "exact"}))
        self.assertTrue(any("would block your own keyword 'emergency dentist'" in x for x in e), e)
        e = self.mutate(lambda d: d["negatives"].append({"text": "portland cheap", "match": "broad"}))
        self.assertEqual(e, [])

    def test_keyword_rules(self):
        e = self.mutate(lambda d: d["ad_groups"][0]["keywords"].append({"text": "[dentist]", "match": "exact"}))
        self.assertTrue(any("without brackets" in x for x in e), e)
        e = self.mutate(lambda d: d["ad_groups"][0]["keywords"].append({"text": "dentist!", "match": "exact"}))
        self.assertTrue(any("Google rejects in keywords" in x for x in e), e)
        e = self.mutate(lambda d: d["ad_groups"][1]["keywords"].append({"text": "emergency dentist", "match": "phrase"}))
        self.assertTrue(any("one keyword, one ad group" in x for x in e), e)
        e = self.mutate(lambda d: d["ad_groups"][0]["keywords"].append({"text": "dentist", "match": "modified"}))
        self.assertTrue(any("exact, phrase or broad" in x for x in e), e)

    def test_paths_and_assets(self):
        e = self.mutate(lambda d: d["ad_groups"][0]["ads"][0].__setitem__("path1", "emergency care"))
        self.assertTrue(any("no spaces" in x for x in e), e)
        e = self.mutate(lambda d: d["sitelinks"][0].__setitem__("description2", ""))
        self.assertTrue(any("both sitelink descriptions" in x for x in e), e)
        e = self.mutate(lambda d: d["callouts"].append("Gentle Care From Our Whole Team"))
        self.assertTrue(any("limit 25" in x for x in e), e)

    def test_wide_characters_count_double(self):
        self.assertEqual(campaign.width("歯医者"), 6)
        self.assertEqual(campaign.width("Dentist"), 7)

    def test_bad_strategy_and_budget(self):
        e = self.mutate(lambda d: d["campaign"].update(bid_strategy="Enhanced CPC", budget_daily=0))
        self.assertTrue(any("bid_strategy" in x for x in e) and any("budget_daily" in x for x in e), e)

    def test_cli_refuses_to_write_on_error(self):
        d = copy.deepcopy(DRAFT)
        d["ad_groups"][0]["ads"][0]["headlines"][1] = {"text": "Emergency Dentist Today In Portland ME"}
        tmp = tempfile.mkdtemp()
        src = os.path.join(tmp, "d.json")
        with open(src, "w", encoding="utf-8") as f:
            json.dump(d, f)
        out = os.path.join(tmp, "c.csv")
        self.assertEqual(campaign.main([src, "--csv", out]), 1)
        self.assertFalse(os.path.exists(out))


if __name__ == "__main__":
    unittest.main()
