"""Tests for sales_drop.py. Run: python3 -m unittest discover -s tests/sales-drop

The fixture is Wick & Ember, a made-up candle shop that sold 60 fewer orders in one week, with
made-up Google Analytics, Google Ads and change history numbers in the JSON shape the skill tells the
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
sys.path.insert(0, os.path.join(HERE, "..", "..", "plugins", "sales-drop", "skills", "sales-drop", "scripts"))
import sales_drop as sd  # noqa: E402

with open(os.path.join(HERE, "fixtures", "wick-and-ember-candles.json"), encoding="utf-8") as f:
    DRAFT = json.load(f)


def draft():
    return copy.deepcopy(DRAFT)


def errors(d):
    return sd.check(d)[0].errors


def warnings(d):
    return sd.check(d)[0].warnings


def has(items, text):
    return any(text in i for i in items)


class WhereTheOrdersWent(unittest.TestCase):
    def test_all_sixty_came_from_paid_search(self):
        r, c = sd.find(draft())
        self.assertEqual(c.errors, [])
        self.assertEqual((r["before"], r["after"], r["drop"]), (200, 140, 60))
        self.assertEqual(r["where"]["channel"], "Paid Search")
        self.assertEqual(r["verdict"], "google-ads")
        self.assertEqual(sd.headline(r).split(".")[0], "All 60 missing orders came from Paid Search")

    def test_flat_channels_are_named(self):
        r, _ = sd.find(draft())
        self.assertIn("Organic Search, Organic Social and Direct held steady", sd.headline(r))

    def test_the_campaign_is_the_one_that_lost_conversions(self):
        r, _ = sd.find(draft())
        self.assertEqual(r["campaign"]["name"], "Search | Candles")
        self.assertEqual(r["campaign"]["change"], -57)

    def test_part_of_the_drop(self):
        d = draft()
        d["analytics"]["channels"][1]["after"] = 30  # Organic Social loses 8 of the 68
        r, _ = sd.find(d)
        self.assertEqual(r["drop"], 68)
        self.assertTrue(sd.headline(r).startswith("Paid Search lost 60 of the 68 missing orders"))

    def test_spread_drop_points_at_the_site_not_the_ads(self):
        d = draft()
        for ch, after in zip(d["analytics"]["channels"], [40, 28, 74, 12, 2]):
            ch["after"] = after
        r, c = sd.find(d)
        self.assertEqual(r["verdict"], "spread")
        self.assertTrue(has(c.warnings, "check the site, the checkout and the tracking"))
        self.assertIsNone(r["campaign"])

    def test_no_drop_is_said_plainly(self):
        d = draft()
        d["analytics"]["channels"][2]["after"] = 84
        r, c = sd.find(d)
        self.assertEqual(r["verdict"], "no-drop")
        self.assertTrue(has(c.warnings, "didn't drop"))

    def test_a_meta_drop_is_not_sent_to_google_change_history(self):
        d = draft()
        d["analytics"]["channels"].append({"channel": "Paid Social", "before": 70, "after": 10})
        d["analytics"]["channels"][2]["after"] = 84
        r, c = sd.find(d)
        self.assertEqual(r["verdict"], "meta")
        self.assertTrue(has(c.warnings, "for Google Ads"))
        self.assertIsNone(r["campaign"])

    def test_google_drop_needs_campaigns(self):
        d = draft()
        del d["google_ads"]
        self.assertTrue(has(errors(d), "list its campaigns"))

    def test_channel_listed_twice(self):
        d = draft()
        d["analytics"]["channels"].append({"channel": "paid search", "before": 1, "after": 1})
        self.assertTrue(has(errors(d), "listed twice"))

    def test_counts_must_be_numbers(self):
        d = draft()
        d["analytics"]["channels"][0]["after"] = "52"
        self.assertTrue(has(errors(d), "must be counts"))


class Periods(unittest.TestCase):
    def test_periods_must_match_in_length(self):
        d = draft()
        d["periods"]["before"]["start"] = "2026-11-22"
        self.assertTrue(has(errors(d), "same length"))

    def test_periods_must_not_overlap(self):
        d = draft()
        d["periods"]["before"] = {"start": "2026-11-24", "end": "2026-11-30"}
        self.assertTrue(has(errors(d), "must end before"))

    def test_whole_weeks(self):
        d = draft()
        d["periods"] = {"before": {"start": "2026-11-25", "end": "2026-11-29"},
                        "after": {"start": "2026-11-30", "end": "2026-12-04"}}
        self.assertTrue(has(warnings(d), "whole weeks"))

    def test_today_is_not_over(self):
        d = draft()
        d["as_of"] = "2026-12-06"
        self.assertTrue(has(warnings(d), "isn't over"))

    def test_older_than_thirty_days_points_at_the_change_history_page(self):
        d = draft()
        d["as_of"] = "2026-12-30"
        self.assertTrue(has(warnings(d), "only goes back 30 days"))


class WhatChanged(unittest.TestCase):
    def test_budget_edit_comes_first(self):
        c, r, edits, _ = sd.check(draft())
        self.assertEqual(c.errors, [])
        self.assertEqual(edits[0]["type"], "CAMPAIGN_BUDGET")
        self.assertEqual(len(edits), 2)  # the gift-set edit is on another campaign

    def test_budget_first_even_when_older(self):
        d = draft()
        d["changes"][1]["time"] = "2026-12-03 11:00:00"
        _, _, edits, _ = sd.check(d)
        self.assertEqual(edits[0]["type"], "CAMPAIGN_BUDGET")

    def test_who_and_amounts_only_from_the_change_history_page(self):
        for key in ("user", "user_email", "old_value", "new_value", "before", "after"):
            d = draft()
            d["changes"][0][key] = "x"
            self.assertTrue(has(errors(d), "doesn't return who made a change"), key)

    def test_without_the_page_the_brief_says_where_to_look(self):
        d = draft()
        del d["changes"][0]["from_page"]
        c, r, edits, plan = sd.check(d)
        self.assertTrue(has(c.warnings, "read its old and new amount"))
        brief = sd.write_brief(d, r, edits, plan)
        self.assertIn("open Google Ads, Campaigns, Change history", brief)
        self.assertNotIn("owner@", brief)
        self.assertNotIn("$60 to $6", brief)

    def test_with_the_page_the_brief_says_who_and_how_much(self):
        brief = sd.write_brief(draft(), *sd.check(draft())[1:])
        self.assertIn("Tue 1 Dec, 4:12 PM: the daily budget changed, $60 to $6, from the Google Ads mobile app", brief)
        self.assertIn("by owner@wickandember.example", brief)

    def test_change_outside_the_periods(self):
        d = draft()
        d["changes"][1]["time"] = "2026-11-01 08:00:00"
        c, _, edits, _ = sd.check(d)
        self.assertTrue(has(c.warnings, "outside the two periods"))
        self.assertEqual(len(edits), 1)

    def test_bad_time(self):
        d = draft()
        d["changes"][0]["time"] = "1 Dec 4:12 PM"
        self.assertTrue(has(errors(d), "time must be"))

    def test_changes_must_be_read(self):
        d = draft()
        del d["changes"]
        self.assertTrue(has(errors(d), "read the change history"))

    def test_nothing_changed(self):
        d = draft()
        d["changes"] = []
        d.pop("fix")
        c, r, edits, plan = sd.check(d)
        self.assertEqual(c.errors, [])
        self.assertTrue(has(c.warnings, "nothing changed on Search | Candles"))
        self.assertIn("Nothing changed on this campaign", sd.write_brief(d, r, edits, plan))


class TheFix(unittest.TestCase):
    def test_putting_it_back_is_a_preview(self):
        _, _, _, plan = sd.check(draft())
        self.assertEqual(plan["status"], "PREVIEW")
        self.assertEqual(plan["change"], {"type": "campaign_budget", "campaign": "Search | Candles",
                                          "currency": "USD", "from": 6, "to": 60})
        self.assertIn("two times", plan["note"])

    def test_more_than_before_is_a_new_decision(self):
        d = draft()
        d["fix"]["daily_budget"] = 150
        self.assertTrue(has(warnings(d), "new spending decision"))

    def test_fix_must_change_the_budget(self):
        d = draft()
        d["fix"]["daily_budget"] = 6
        self.assertTrue(has(errors(d), "the budget it has now"))

    def test_fix_must_be_the_campaign_that_lost_the_orders(self):
        d = draft()
        d["fix"]["campaign"] = "Shopping | Gift sets"
        self.assertTrue(has(errors(d), "isn't the campaign"))

    def test_no_fix_without_a_google_drop(self):
        d = draft()
        for ch, after in zip(d["analytics"]["channels"], [40, 28, 74, 12, 2]):
            ch["after"] = after
        self.assertTrue(has(errors(d), "no budget to put back"))

    def test_status_and_lost_share_in_the_brief(self):
        brief = sd.write_brief(draft(), *sd.check(draft())[1:])
        self.assertIn("It spent about $59.77 a day before; its daily budget is now $6.", brief)
        self.assertIn("Limited by budget", brief)
        self.assertIn("lost to budget: 84%", brief)
        self.assertIn("## Check the next day", brief)


class Outputs(unittest.TestCase):
    def test_build_writes_brief_and_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "d.json")
            with open(src, "w", encoding="utf-8") as f:
                json.dump(draft(), f)
            out = io.StringIO()
            with redirect_stdout(out):
                code = sd.main(["build", src, "--brief", os.path.join(tmp, "b.md"), "--plan", os.path.join(tmp, "p.json")])
            self.assertEqual(code, 0, out.getvalue())
            self.assertIn("Draft passes", out.getvalue())
            with open(os.path.join(tmp, "p.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["change"]["to"], 60)
            with open(os.path.join(tmp, "b.md"), encoding="utf-8") as f:
                self.assertTrue(f.read().startswith("# Why sales dropped: Wick & Ember"))

    def test_errors_exit_one(self):
        d = draft()
        d["changes"][0]["user"] = "someone"
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "d.json")
            with open(src, "w", encoding="utf-8") as f:
                json.dump(d, f)
            out = io.StringIO()
            with redirect_stdout(out):
                code = sd.main(["build", src])
            self.assertEqual(code, 1)
            self.assertIn("error(s)", out.getvalue())

    def test_example_matches_fixture(self):
        with open(os.path.join(HERE, "..", "..", "plugins", "sales-drop", "skills", "sales-drop", "examples",
                               "wick-and-ember-candles.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), DRAFT)


if __name__ == "__main__":
    unittest.main()
