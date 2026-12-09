"""Tests for audit.py. Run: python3 -m unittest discover -s tests/ad-account-audit

The fixtures are example data for Harbour Dental, a made-up clinic: Google Ads campaigns, keywords,
search terms and ads reports in the US English CSV export format; the campaigns and keywords reports
again as European UTF-16 TSV exports with decimal commas and as API/connector pulls with GAQL field
names and cost in micros; and a Meta Ads Manager export at ad level, broken down by week.

Expected amounts are worked out by hand from the fixture rows, not copied from the script's output.
"""

import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "..", "plugins", "ad-account-audit", "skills", "ad-account-audit", "scripts")
sys.path.insert(0, SCRIPTS)
import audit  # noqa: E402

FIX = os.path.join(HERE, "fixtures")
GOOGLE = ["harbour-campaigns.csv", "harbour-keywords.csv", "harbour-search-terms.csv", "harbour-ads.csv"]
META = "harbour-meta-ads-weekly.csv"
FORMATS = [("harbour-campaigns.csv", "harbour-keywords.csv"),
           ("harbour-campaigns-eu-utf16.tsv", "harbour-keywords-eu-utf16.tsv"),
           ("harbour-campaigns-api.csv", "harbour-keywords-api.csv")]


def read(*names):
    return [audit.read_file(os.path.join(FIX, n)) for n in names]


def run(*names, **kw):
    return audit.audit(read(*names), **kw)


def finding(res, fid):
    found = [f for f in res["findings"] if f["id"] == fid]
    return found[0] if found else None


def score(res, platform, area):
    return [a for a in res["areas"] if a["platform"] == platform and a["area"] == area][0]["score"]


def write(text, encoding="utf-8", suffix=".csv"):
    f = tempfile.NamedTemporaryFile("wb", suffix=suffix, delete=False)
    f.write(text.encode(encoding))
    f.close()
    return f.name


class Detection(unittest.TestCase):
    def test_kinds(self):
        kinds = {n: audit.read_file(os.path.join(FIX, n))["kind"] for n in os.listdir(FIX)}
        self.assertEqual(kinds["harbour-campaigns.csv"], "campaigns")
        self.assertEqual(kinds["harbour-campaigns-eu-utf16.tsv"], "campaigns")
        self.assertEqual(kinds["harbour-campaigns-api.csv"], "campaigns")
        self.assertEqual(kinds["harbour-keywords.csv"], "keywords")
        self.assertEqual(kinds["harbour-keywords-api.csv"], "keywords")
        self.assertEqual(kinds["harbour-search-terms.csv"], "search_terms")
        self.assertEqual(kinds["harbour-ads.csv"], "ads")
        self.assertEqual(kinds[META], "meta")

    def test_preamble_period_currency_and_decimals(self):
        us, eu, api = read("harbour-campaigns.csv", "harbour-campaigns-eu-utf16.tsv", "harbour-campaigns-api.csv")
        self.assertEqual(us["period"], {"start": "2026-09-09", "end": "2026-12-07", "days": 90})
        self.assertEqual(eu["period"], us["period"])
        self.assertIsNone(api["period"])
        self.assertEqual((us["decimal"], eu["decimal"]), ("point", "comma"))
        self.assertEqual(us["currency"], "USD")
        self.assertEqual(us["total_rows_skipped"], 2)
        meta = read(META)[0]
        self.assertEqual(meta["currency"], "USD")  # from "Amount spent (USD)"
        self.assertEqual(meta["period"], {"start": "2026-11-09", "end": "2026-12-06", "days": 28})

    def test_headlines_counted_from_columns(self):
        ads = read("harbour-ads.csv")[0]["rows"]
        self.assertEqual([a["headlines"] for a in ads], [12, 10, 5, 15, 9, 6, 11, 8, 7])

    def test_excluded_search_terms_kept_out_but_their_cost_noted(self):
        st = read("harbour-search-terms.csv")[0]
        self.assertEqual(len(st["rows"]), 18)
        self.assertAlmostEqual(st["excluded_cost"], 35.00)

    def test_all_formats_agree(self):
        results = [run(*names, days=90) for names in FORMATS]
        for r in results[1:]:
            self.assertEqual([(f["id"], f["money"]) for f in r["findings"]],
                             [(f["id"], f["money"]) for f in results[0]["findings"]])
            self.assertEqual([a["score"] for a in r["areas"]], [a["score"] for a in results[0]["areas"]])


class GoogleMoney(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = run(*GOOGLE)

    def test_totals_and_benchmark_leave_brand_out(self):
        g = self.r["context"]["google"]
        self.assertAlmostEqual(g["spend"], 13550.00)
        self.assertAlmostEqual(g["conversions"], 141)
        # (13,550.00 - 412.30 brand) / (141 - 41 brand conversions)
        self.assertAlmostEqual(g["benchmark"], 131.38, places=2)
        self.assertEqual(g["brand_campaigns_left_out_of_benchmark"], ["Search - Brand"])

    def test_zero_conversion_campaign(self):
        f = finding(self.r, "G-WASTE-CAMPAIGNS")
        self.assertAlmostEqual(f["money"], 1815.20)
        self.assertEqual(f["money_type"], "wasted")

    def test_zero_conversion_keywords_past_cutoff(self):
        f = finding(self.r, "G-WASTE-KEYWORDS")
        # invisalign 1,190.40 + tooth implant 690 + invisalign cost 512.80 + all on 4 160 + teeth cleaning 150
        self.assertAlmostEqual(f["money"], 2703.20)
        self.assertEqual(len(f["items"]), 5)
        self.assertIn("1 more keyword, $112", f["evidence"][-1])  # clear aligners, below the cut-off

    def test_target_cpa_moves_the_cutoff(self):
        r = run(*GOOGLE, target_cpa=90)
        self.assertAlmostEqual(finding(r, "G-WASTE-KEYWORDS")["money"], 2815.20)  # clear aligners now counts
        self.assertEqual(r["context"]["google"]["benchmark_source"], "your target cost per conversion")

    def test_search_terms(self):
        f = finding(self.r, "G-SEARCH-PAST")
        # implant jobs (151.20 + 17.60 in two ad groups) + free implants 247.50 + invisalign 640
        # + invisalign vs braces 198.40 + tooth implant price turkey 288
        self.assertAlmostEqual(f["money"], 1542.70)
        self.assertIn("$1,894 of the $6,651", f["title"])
        words = finding(self.r, "G-SEARCH-WORDS")
        self.assertEqual([i["word"] for i in words["items"]], ["free", "jobs"])
        self.assertAlmostEqual(words["money"], 689.10)
        # "implant", "tooth" and "invisalign" are in the clinic's own keywords; "dental" converts.
        self.assertTrue(all(i["word"] not in ("implant", "tooth", "invisalign", "dental") for i in words["items"]))
        self.assertIn('"dental implants cost"', finding(self.r, "G-SEARCH-NEW")["title"])

    def test_visible_share_of_search_spend(self):
        notes = [a for a in self.r["areas"] if a["area"] == "Search terms"][0]["notes"]
        self.assertTrue(any("$6,686 of the $12,148" in n and "(55%)" in n for n in notes))

    def test_estimates_show_their_formula(self):
        cpa = finding(self.r, "G-BID-CPA")
        self.assertEqual(cpa["money_type"], "estimate")
        # Implants 4,860 - 18 x 131.377 = 2,495.21; PMax 1,402 - 7 x 131.377 = 482.36
        self.assertAlmostEqual(cpa["money"], 2977.58, delta=0.01)
        self.assertIn("$4,860.00 - 18 x $131.38 = $2,495.21", cpa["formula"])
        self.assertIn('"Search - Emergency Dentist"', cpa["fix"])  # budget-limited, below benchmark
        broad = finding(self.r, "G-BROAD")
        # broad 5,836.90 / 21 conv vs non-brand phrase+exact 5,898.80 / 72 conv
        self.assertAlmostEqual(broad["money"], 4116.42, delta=0.01)
        for f in self.r["findings"]:
            if f["money_type"] == "estimate":
                self.assertTrue(f["formula"], f["id"])

    def test_smart_bidding_volume(self):
        f = finding(self.r, "G-BID-VOLUME")
        self.assertAlmostEqual(f["money"], 8077.20)  # Implants + Invisalign + PMax, under 15 a month
        self.assertEqual(f["money_type"], "exposed")

    def test_structure_and_creative(self):
        self.assertAlmostEqual(finding(self.r, "G-STRUCT-ONE-AD")["money"], 2377.50)
        self.assertAlmostEqual(finding(self.r, "G-STRUCT-DUPLICATES")["money"], 640.00)
        self.assertAlmostEqual(finding(self.r, "G-AD-DEAD")["money"], 1510.00)
        self.assertAlmostEqual(finding(self.r, "G-AD-STRENGTH")["money"], 3475.20)
        self.assertAlmostEqual(finding(self.r, "G-AD-HEADLINES")["money"], 3475.20)
        self.assertAlmostEqual(finding(self.r, "G-AD-CTR")["money"], 1510.00)
        self.assertAlmostEqual(finding(self.r, "G-AD-QS")["money"], 962.00)

    def test_scores(self):
        # Wasted spend: keywords 2,703.20 / 12,148 = 22.3% of keyword spend -> -80 x 0.223/0.30 = -59;
        # the campaign check sees the same money and counts once.
        self.assertEqual(score(self.r, "google", "Wasted spend"), 41)
        self.assertEqual(score(self.r, "google", "Tracking"), 100)
        self.assertEqual(score(self.r, "google", "Search terms"), 24)  # -46 searches, -30 broad
        self.assertEqual(score(self.r, "google", "Structure"), 90)

    def test_headline_never_adds_overlapping_checks(self):
        h = self.r["verdict"]["headline"]["google"]
        self.assertAlmostEqual(h["counted_wasted"], 2703.20)
        self.assertEqual(h["counted_from"], ["G-WASTE-KEYWORDS"])

    def test_fixes_ranked_by_money(self):
        fmap = {f["id"]: f for f in self.r["findings"]}
        fixes = [fmap[i] for i in self.r["fixes"]]
        self.assertEqual(fixes[0]["money_type"], "wasted")  # counted money before estimates
        self.assertLess(min(i for i, f in enumerate(fixes) if f["money_type"] == "estimate"),
                        len(fixes))
        self.assertIn("G-BROAD", self.r["fixes"])
        for a, b in zip(fixes, fixes[1:]):
            self.assertLessEqual((a["tier"], -a["money"]), (b["tier"], -b["money"]))
        self.assertNotIn("G-SEARCH-NEW", self.r["fixes"])  # no money on it


class MetaMoney(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = run(META)

    def test_totals_and_per_type_benchmarks(self):
        m = self.r["context"]["meta"]
        self.assertAlmostEqual(m["spend"], 2720.00)
        self.assertEqual((m["level"], m["weekly"]), ("ad", True))
        b = {x["label"]: x["benchmark"] for x in m["benchmarks"]}
        self.assertAlmostEqual(b["Meta form leads"], 47.06, places=2)  # 1,600 / 34
        self.assertAlmostEqual(b["website leads"], 67.69, places=2)  # 880 / 13

    def test_goal_and_waste(self):
        self.assertAlmostEqual(finding(self.r, "M-TRACK-GOAL")["money"], 240.00)  # traffic campaign
        f = finding(self.r, "M-WASTE-SETS")
        self.assertAlmostEqual(f["money"], 480.00)  # lookalike ad set, blank result indicator rows
        self.assertEqual(f["items"][0]["name"], "Leads - Whitening offer > Whitening - lookalike 1%")
        self.assertAlmostEqual(finding(self.r, "M-AD-DEAD")["money"], 200.00)
        self.assertAlmostEqual(self.r["verdict"]["headline"]["meta"]["counted_wasted"], 680.00)

    def test_fatigue_estimate(self):
        f = finding(self.r, "M-FATIGUE")
        # weeks 3-4: $200 for 3 leads; weeks 1-2 cost $20 a lead -> 200 - 3 x 20
        self.assertAlmostEqual(f["money"], 140.00)
        self.assertIn("frequency 2.5 -> 4", f["evidence"][0])
        self.assertIsNone(finding(self.r, "M-FREQUENCY"))

    def test_spread_structure_creative(self):
        self.assertAlmostEqual(finding(self.r, "M-BID-CPA")["money"], 329.41, delta=0.01)  # 800 - 10 x 47.06
        self.assertAlmostEqual(finding(self.r, "M-STRUCT-SPLIT")["money"], 2480.00)
        self.assertAlmostEqual(finding(self.r, "M-AD-ONE")["money"], 640.00)
        self.assertAlmostEqual(finding(self.r, "M-AD-CTR")["money"], 300.00)

    def test_scores(self):
        self.assertEqual(score(self.r, "meta", "Wasted spend"), 48)  # 480/2,480 = 19.4% -> -52
        self.assertEqual(score(self.r, "meta", "Tracking & goals"), 93)
        self.assertEqual(score(self.r, "meta", "Creative"), 77)

    def test_export_without_weekly_breakdown_flags_frequency_only(self):
        p = write("Campaign name,Ad set name,Ad name,Results,Result indicator,Reach,Frequency,Impressions,"
                  "Amount spent (EUR)\n"
                  "Leads,Retarget,Ad A,3,actions:offsite_conversion.fb_pixel_lead,1000,\"4,20\",4200,\"150,00\"\n"
                  "Leads,Broad,Ad B,9,actions:offsite_conversion.fb_pixel_lead,9000,\"1,30\",11700,\"300,00\"\n")
        r = audit.audit([audit.read_file(p)])
        f = finding(r, "M-FREQUENCY")
        self.assertAlmostEqual(f["money"], 150.00)
        self.assertIn("Breakdown > By time > Week", f["fix"])
        self.assertIsNone(finding(r, "M-FATIGUE"))
        self.assertEqual(r["context"]["meta"]["currency"], "EUR")
        os.unlink(p)


class Combined(unittest.TestCase):
    def test_both_platforms_score_and_render(self):
        r = run(*(GOOGLE + [META]))
        self.assertEqual(len([a for a in r["areas"] if a["score"] is not None]), 12)
        self.assertEqual(r["verdict"]["score"], 67)
        md = audit.markdown(r)
        for text in ("## Verdict: 67/100", "## Top fixes, ranked by money", "Couldn't check",
                     "Formula: broad cost - broad conversions", "Meta spend $2,720 at ad level, by week"):
            self.assertIn(text, md)

    def test_missing_reports_say_what_to_add(self):
        r = run("harbour-campaigns.csv")
        a = {x["area"]: x for x in r["areas"] if x["platform"] == "google"}
        self.assertIsNone(a["Search terms"]["score"])
        self.assertIn("search terms report", a["Search terms"]["needs"])
        self.assertIn("keywords report and ads report", a["Structure"]["needs"])
        self.assertIsNotNone(a["Wasted spend"]["score"])  # campaign-level check still runs
        self.assertIn("Not scored without: search terms report", audit.markdown(r))

    def test_search_terms_alone_do_not_compare_campaign_costs(self):
        r = run("harbour-search-terms.csv")
        a = {x["area"]: x for x in r["areas"] if x["platform"] == "google"}
        self.assertIsNone(a["Bidding & budget"]["score"])
        self.assertIn("campaigns report", a["Bidding & budget"]["needs"][0])
        self.assertIsNotNone(a["Search terms"]["score"])
        self.assertTrue(any("rebuilt from the Google Ads search terms report" in n for n in r["notes"]))

    def test_cli_markdown_and_json(self):
        out = subprocess.run([sys.executable, os.path.join(SCRIPTS, "audit.py")] +
                             [os.path.join(FIX, n) for n in GOOGLE] + ["--json"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('"G-WASTE-KEYWORDS"', out.stdout)
        out = subprocess.run([sys.executable, os.path.join(SCRIPTS, "audit.py"), os.path.join(FIX, META)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(out.stdout.startswith("# Ad account audit"))


class Tracking(unittest.TestCase):
    def test_no_conversions_caps_overall_and_ranks_first(self):
        p = write("Campaign,Campaign type,Clicks,Impr.,Cost,Conversions\n"
                  "Search A,Search,300,4000,\"1,200.00\",0\nSearch B,Search,100,2000,400.00,0\n")
        r = audit.audit([audit.read_file(p)])
        self.assertEqual(r["fixes"][0], "G-TRACK-NONE")
        self.assertAlmostEqual(finding(r, "G-TRACK-NONE")["money"], 1600.00)
        self.assertEqual(r["verdict"]["label"], "fix tracking first")
        self.assertLessEqual(r["verdict"]["score"], 30)
        os.unlink(p)

    def test_more_conversions_than_clicks(self):
        p = write("Campaign,Clicks,Impr.,Cost,Conversions\nLeads,40,900,500.00,95\nOther,200,3000,800.00,10\n")
        r = audit.audit([audit.read_file(p)])
        self.assertAlmostEqual(finding(r, "G-TRACK-OVERCOUNT")["money"], 500.00)
        os.unlink(p)

    def test_meta_no_results(self):
        p = write("Campaign name,Ad set name,Results,Result indicator,Amount spent (USD)\n"
                  "Leads,Set A,,,300.00\nLeads,Set B,0,actions:offsite_conversion.fb_pixel_lead,200.00\n")
        r = audit.audit([audit.read_file(p)])
        self.assertAlmostEqual(finding(r, "M-TRACK-NONE")["money"], 500.00)
        self.assertEqual(r["verdict"]["label"], "fix tracking first")
        os.unlink(p)


class Failures(unittest.TestCase):
    def test_unknown_file(self):
        p = write("Name,Email\nAnn,ann@example.com\n")
        with self.assertRaises(audit.ReportError) as e:
            audit.read_file(p)
        self.assertIn("Google Ads or Meta Ads column names", str(e.exception))
        os.unlink(p)

    def test_missing_conversions_column_names_the_fix(self):
        p = write("Campaign,Clicks,Cost\nA,10,50.00\n")
        with self.assertRaises(audit.ReportError) as e:
            audit.read_file(p)
        self.assertIn("no Conversions column", str(e.exception))
        self.assertIn("Columns", str(e.exception))
        os.unlink(p)

    def test_meta_without_results(self):
        p = write("Campaign name,Ad set name,Amount spent (USD),Reach\nA,B,10.00,100\n")
        with self.assertRaises(audit.ReportError) as e:
            audit.read_file(p)
        self.assertIn("no Results column", str(e.exception))
        os.unlink(p)

    def test_header_only(self):
        p = write("Search term,Cost,Conversions\nTotal: Account,0,0\n")
        with self.assertRaises(audit.ReportError):
            audit.read_file(p)
        os.unlink(p)

    def test_cli_exit_code_and_help(self):
        out = subprocess.run([sys.executable, os.path.join(SCRIPTS, "audit.py"), "/nonexistent/x.csv"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(out.returncode, 2)
        self.assertIn("Which exports to add", out.stderr)


class OddRows(unittest.TestCase):
    def test_blank_short_and_dash_rows_do_not_crash(self):
        p = write("Keyword report\n\n"
                  "Keyword,Match type,Campaign,Ad group,Clicks,Impr.,Cost,Conversions,Quality Score\n"
                  "plumber,Broad match,Search,General,10,100,120.00,0,--\n"
                  ",,,,,,,,\n"
                  "drain,Exact match,Search,Drains,--,--,--,--,\n"
                  "short row,Phrase match\n"
                  "emergency plumber,Exact match,Search,Emergency,40,300,400.00,8,7\n"
                  "Total: Account,,,,50,400,520.00,8,\n")
        r = audit.audit([audit.read_file(p)], target_cpa=60)
        self.assertAlmostEqual(r["context"]["google"]["spend"], 520.00)
        self.assertAlmostEqual(finding(r, "G-WASTE-KEYWORDS")["money"], 120.00)
        audit.markdown(r)
        os.unlink(p)

    def test_search_term_starting_with_total_is_kept(self):
        p = write("Search term,Cost,Conversions\ntotal gym repair,80,0\ntotal gym parts,90,1\nTotal: Account,170,1\n")
        self.assertEqual(len(audit.read_file(p)["rows"]), 2)
        os.unlink(p)

    def test_meta_summary_row_without_names_is_skipped(self):
        p = write("Campaign name,Ad set name,Results,Amount spent (USD)\n,,12,500.00\nLeads,Set A,12,500.00\n")
        src = audit.read_file(p)
        self.assertEqual((len(src["rows"]), src["skipped"]), (1, 1))
        audit.markdown(audit.audit([src]))
        os.unlink(p)

    def test_gaql_headlines_list(self):
        p = write('ad_group_ad.ad.id,ad_group_ad.ad.type,campaign.name,ad_group.name,'
                  'ad_group_ad.ad.responsive_search_ad.headlines,metrics.cost_micros,metrics.conversions\n'
                  '1,RESPONSIVE_SEARCH_AD,S,G,"[{""text"": ""a""}, {""text"": ""b""}, {""text"": ""c""}]",'
                  '50000000,1\n')
        self.assertEqual(audit.read_file(p)["rows"][0]["headlines"], 3)
        os.unlink(p)


class Numbers(unittest.TestCase):
    def test_number_formats(self):
        self.assertEqual(audit.to_number("1,184.20", False), 1184.20)
        self.assertEqual(audit.to_number("1.184,20", True), 1184.20)
        self.assertEqual(audit.to_number("US$ 1 184.20", False), 1184.20)
        self.assertEqual(audit.to_number("--", False), 0.0)

    def test_shares(self):
        self.assertAlmostEqual(audit.to_share("38.20%", False), 0.382)
        self.assertAlmostEqual(audit.to_share("38,20 %", True), 0.382)
        self.assertAlmostEqual(audit.to_share("0.382", False), 0.382)
        self.assertAlmostEqual(audit.to_share("< 10%", False), 0.05)
        self.assertIsNone(audit.to_share("--", False))

    def test_dates(self):
        self.assertEqual(audit.period_from_lines(["1 Nov 2026 - 30 Nov 2026"])["days"], 30)
        self.assertEqual(audit.period_from_lines(["2026-11-01 - 2026-11-07"])["days"], 7)


if __name__ == "__main__":
    unittest.main()
