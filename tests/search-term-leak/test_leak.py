"""Tests for leak.py. Run: python3 -m unittest discover -s socials/skills/search-term-leak/test

The fixtures are example data for Linden Plumbing, a made-up business, in the three shapes the
script must read: Google Ads' US CSV export, a European UTF-16 TSV export with decimal commas,
and an API/connector pull with GAQL field names and cost in micros.
"""

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "plugins", "search-term-leak", "skills", "search-term-leak", "scripts"))
import leak  # noqa: E402

FIX = os.path.join(HERE, "fixtures")
FORMATS = ["plumber-ui-export.csv", "plumber-eu-utf16.tsv", "plumber-api.csv"]


def run(name, **kw):
    kw.setdefault("protect", ["linden plumbing"])
    kw.setdefault("target_cpa", 60)
    return leak.analyse(leak.read_report(os.path.join(FIX, name)), **kw)


def write(text, encoding="utf-8"):
    f = tempfile.NamedTemporaryFile("wb", suffix=".csv", delete=False)
    f.write(text.encode(encoding))
    f.close()
    return f.name


class Formats(unittest.TestCase):
    def test_all_formats_agree(self):
        results = [run(n) for n in FORMATS]
        for r in results[1:]:
            self.assertEqual(r["totals"], results[0]["totals"])
            self.assertEqual([w["phrase"] for w in r["leak_words"]], [w["phrase"] for w in results[0]["leak_words"]])
            self.assertEqual([d["text"] for d in r["draft_negatives"]], [d["text"] for d in results[0]["draft_negatives"]])

    def test_totals_skip_total_rows_and_excluded(self):
        r = run(FORMATS[0])
        self.assertEqual(r["source"]["rows"], 19)
        self.assertEqual(r["source"]["already_excluded_rows_skipped"], 1)
        self.assertAlmostEqual(r["totals"]["cost"], 4614.25)
        self.assertAlmostEqual(r["totals"]["zero_conversion_cost"], 760.00)

    def test_period_and_currency_read(self):
        r = run(FORMATS[0])
        self.assertIn("November 9, 2026 - December 7, 2026", r["source"]["report_lines"])
        self.assertEqual(r["source"]["currency"], "USD")
        self.assertEqual(run(FORMATS[1])["source"]["decimal"], "comma")


class Judgement(unittest.TestCase):
    def test_same_search_in_two_ad_groups_is_one_search(self):
        r = run(FORMATS[0])
        jobs = [p for p in r["past_cutoff"] if p["term"] == "plumber jobs"][0]
        self.assertAlmostEqual(jobs["cost"], 83.30)

    def test_leak_words_never_include_converting_or_stop_words(self):
        phrases = [w["phrase"] for w in run(FORMATS[0])["leak_words"]]
        self.assertEqual(phrases, ["salary", "unclog", "jobs"])
        self.assertNotIn("how", phrases)
        self.assertNotIn("plumber", phrases)  # "plumber" converted

    def test_brand_protected_everywhere(self):
        r = run(FORMATS[0])
        texts = [d["text"] for d in r["draft_negatives"]]
        self.assertNotIn("linden", texts)
        self.assertNotIn("linden plumbing", texts)
        self.assertEqual({p["term"] for p in r["protected_left_alone"]}, {"linden plumbing", "linden plumbing reviews"})

    def test_word_that_would_block_own_keyword_is_not_proposed(self):
        r = run(FORMATS[0], protect=[])
        self.assertIn("plumbing", [c["phrase"] for c in r["would_block_your_keywords"]])
        self.assertNotIn("plumbing", [d["text"] for d in r["draft_negatives"]])

    def test_door_keyword_found(self):
        doors = run(FORMATS[0])["keywords_letting_junk_in"]
        self.assertEqual(doors[0]["keyword"], "plumber")
        self.assertAlmostEqual(doors[0]["zero_conversion_cost"], 332.05)

    def test_drafts_cover_each_search_once(self):
        drafts = run(FORMATS[0])["draft_negatives"]
        self.assertEqual([(d["text"], d["match"]) for d in drafts],
                         [("salary", "phrase"), ("unclog", "phrase"), ("jobs", "phrase"),
                          ("water heater repair diy", "exact")])
        self.assertEqual(drafts[2]["other_forms"], ["job"])

    def test_average_used_when_no_target(self):
        r = run(FORMATS[0], target_cpa=None)
        self.assertIn("average", r["cutoff"]["source"])
        self.assertAlmostEqual(r["cutoff"]["value"], round(4614.25 / 61, 2))


class Failures(unittest.TestCase):
    def test_no_conversions_and_no_target_fails_loudly(self):
        p = write("Search term,Cost,Conversions\nfoo jobs,50,0\nbar jobs,40,0\n")
        with self.assertRaises(leak.ReportError):
            leak.analyse(leak.read_report(p))
        os.unlink(p)

    def test_wrong_file_fails_loudly(self):
        p = write("Campaign,Cost\nA,10\n")
        with self.assertRaises(leak.ReportError):
            leak.read_report(p)
        os.unlink(p)

    def test_missing_keyword_column_is_reported(self):
        p = write("Search term,Cost,Conversions\nplumber,100,2\nplumber jobs,70,0\nplumbing jobs,30,0\n")
        r = leak.analyse(leak.read_report(p), target_cpa=50)
        self.assertFalse(r["source"]["keyword_column"])
        self.assertIn("Keyword column is missing", leak.markdown(r))
        self.assertEqual([w["phrase"] for w in r["leak_words"]], ["jobs"])
        os.unlink(p)

    def test_search_term_starting_with_total_is_kept(self):
        p = write("Search term,Cost,Conversions\ntotal gym repair,80,0\ntotal gym parts,90,1\nTotal: Account,170,1\n")
        r = leak.analyse(leak.read_report(p), target_cpa=50)
        self.assertEqual(r["source"]["distinct_search_terms"], 2)
        os.unlink(p)


class Numbers(unittest.TestCase):
    def test_number_formats(self):
        self.assertEqual(leak.to_number("1,184.20", False), 1184.20)
        self.assertEqual(leak.to_number("1.184,20", True), 1184.20)
        self.assertEqual(leak.to_number("US$ 1 184.20", False), 1184.20)
        self.assertEqual(leak.to_number("--", False), 0.0)
        self.assertEqual(leak.to_number("", True), 0.0)

    def test_other_forms(self):
        self.assertEqual(leak.other_forms("jobs"), ["job"])
        self.assertEqual(leak.other_forms("salary"), ["salaries"])
        self.assertEqual(leak.other_forms("plumber apprenticeship"), ["plumber apprenticeships"])
        self.assertEqual(leak.other_forms("diy"), [])


if __name__ == "__main__":
    unittest.main()
