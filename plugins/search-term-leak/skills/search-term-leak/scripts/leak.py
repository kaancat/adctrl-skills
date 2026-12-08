#!/usr/bin/env python3
"""Search-term leak finder: the arithmetic behind the search-term-leak skill.

Reads a Google Ads search terms report (CSV or TSV, as exported from Google Ads, or a
file with the same columns pulled through an API or connector) and prints what the
skill needs to judge the leak: totals, the cut-off, terms past it with no conversion,
words that keep showing up in searches that never convert, the keywords letting them
in, and draft negatives checked against your own keywords and converting searches.

It only counts. Deciding what is junk for this business is the model's job (SKILL.md).

    python3 leak.py report.csv --target-cpa 40 --protect "acme,acme shoes"
    python3 leak.py report.csv --json

Standard library only, Python 3.8+. MIT licence, see ../LICENSE.
"""

import argparse
import csv
import io
import json
import re
import sys

COLUMNS = {
    "term": ["search term", "search terms", "query", "search_term_view.search_term", "search_term"],
    "keyword": ["keyword", "matched keyword", "keyword text", "segments.keyword.info.text", "keyword_text"],
    "match": ["match type", "search term match type", "keyword match type",
              "segments.keyword.info.match_type", "match_type"],
    "status": ["added/excluded", "search term status", "status", "search_term_view.status"],
    "campaign": ["campaign", "campaign name", "campaign.name"],
    "ad_group": ["ad group", "ad group name", "ad_group.name"],
    "cost": ["cost", "spend", "metrics.cost"],
    "cost_micros": ["metrics.cost_micros", "cost_micros", "cost (micros)"],
    "conversions": ["conversions", "conv.", "metrics.conversions"],
    "clicks": ["clicks", "metrics.clicks"],
    "impressions": ["impr.", "impressions", "metrics.impressions"],
    "conv_value": ["conv. value", "conversion value", "conversions value", "metrics.conversions_value"],
    "currency": ["currency code", "currency", "customer.currency_code"],
}

# Words never proposed as negatives on their own: they carry no intent, or they carry
# intent you usually want ("near me"). The model can still propose them inside a phrase.
STOPWORDS = set("""
a an the of and or to in on at for with by from is are be my me your you i it this that
near nearby best top cheap good new online buy price prices cost near-me de la le el en
how what why where when who which can does do should
""".split())

EMPTY = {"", "--", "-", " --", "n/a", "na", "null", "none"}


class ReportError(Exception):
    pass


def decode(raw):
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8")
    # UTF-16 without BOM: every other byte is zero in mostly-ASCII text.
    if len(raw) > 8 and raw[1:40:2].count(0) > 15:
        return raw.decode("utf-16-le")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252")


def norm_header(cell):
    return re.sub(r"\s+", " ", cell.replace("﻿", "").strip().strip('"').lower())


def find_header(lines):
    """Return (index, delimiter) of the header row: the first line naming a search term column."""
    names = set(COLUMNS["term"])
    for i, line in enumerate(lines[:50]):
        counts = {d: line.count(d) for d in ("\t", ",", ";")}
        delim = max(counts, key=counts.get)
        if counts[delim] == 0:
            continue
        cells = next(csv.reader([line], delimiter=delim))
        if any(norm_header(c) in names for c in cells):
            return i, delim
    raise ReportError(
        "No 'Search term' column found in the first 50 lines. Export the search terms report "
        "from Google Ads (Insights and reports > Search terms > Download > .csv).")


def map_columns(header):
    found = {}
    normed = [norm_header(h) for h in header]
    for key, aliases in COLUMNS.items():
        for alias in aliases:
            if alias in normed:
                found[key] = normed.index(alias)
                break
    return found


def detect_decimal_comma(raw_values):
    comma = point = 0
    for v in raw_values:
        v = v.strip()
        if re.search(r",\d{1,2}$", v):
            comma += 1
        elif re.search(r"\.\d{1,2}$", v) or re.search(r"\.\d{3,}$", v):
            point += 1
    return comma > point


def to_number(value, decimal_comma):
    v = (value or "").strip().replace(" ", "").replace(" ", "").replace(" ", "").replace("'", "")
    if v.lower() in EMPTY:
        return 0.0
    v = re.sub(r"[^\d,.\-]", "", v)
    if not v or v in {"-", ".", ","}:
        return 0.0
    if decimal_comma:
        v = v.replace(".", "").replace(",", ".")
    else:
        v = v.replace(",", "")
    try:
        return float(v)
    except ValueError:
        raise ReportError("Could not read the number %r." % value)


def plain_keyword(text):
    """Keyword text without match-type marks: [shoes] / "shoes" / +shoes -> shoes."""
    return re.sub(r"\s+", " ", re.sub(r'[\[\]"+]', " ", text or "")).strip().lower()


def tokens(text):
    return re.findall(r"[^\W_]+(?:['\-][^\W_]+)*", text.lower())


def ngrams(words, n):
    return [" ".join(words[i:i + n]) for i in range(len(words) - n + 1)]


def contains_phrase(text_words, phrase_words):
    n = len(phrase_words)
    return any(text_words[i:i + n] == phrase_words for i in range(len(text_words) - n + 1))


def read_report(path, decimal=None):
    with open(path, "rb") as f:
        text = decode(f.read())
    lines = text.splitlines()
    start, delim = find_header(lines)
    preamble = [l.strip().strip(",\t;").strip('"') for l in lines[:start] if l.strip().strip(",\t;")]
    reader = csv.reader(io.StringIO("\n".join(lines[start:])), delimiter=delim)
    header = next(reader)
    cols = map_columns(header)
    for need in ("term", "conversions"):
        if need not in cols:
            raise ReportError("The report has no %r column. Header found: %s" % (need, header))
    if "cost" not in cols and "cost_micros" not in cols:
        raise ReportError("The report has no Cost column. Header found: %s" % header)

    rows = [r for r in reader if any(c.strip() for c in r)]

    def cell(r, key):
        i = cols.get(key)
        return r[i] if i is not None and i < len(r) else ""

    total_row = re.compile(r"^total\s*[:\-\u2013]", re.I)

    def is_total(r):
        # Google's exports end with rows like "Total: Search terms" and "Total: Account".
        first = next((c for c in r if c.strip()), "")
        return bool(total_row.match(first.strip()) or total_row.match(cell(r, "term").strip()))

    rows = [r for r in rows if not is_total(r)]
    numeric_keys = [k for k in ("cost", "conversions", "clicks", "impressions", "conv_value") if k in cols]
    if decimal is None:
        sample = [cell(r, k) for r in rows for k in numeric_keys]
        decimal_comma = detect_decimal_comma(sample)
    else:
        decimal_comma = decimal == "comma"

    out, skipped_excluded = [], 0
    for r in rows:
        term = cell(r, "term").strip()
        if not term:
            continue
        status = cell(r, "status").strip().lower()
        if "excluded" in status:  # already a negative somewhere: nothing left to decide
            skipped_excluded += 1
            continue
        if "cost" in cols:
            cost = to_number(cell(r, "cost"), decimal_comma)
        else:
            cost = to_number(cell(r, "cost_micros"), False) / 1_000_000
        out.append({
            "term": term,
            "keyword": cell(r, "keyword").strip(),
            "match": cell(r, "match").strip(),
            "campaign": cell(r, "campaign").strip(),
            "ad_group": cell(r, "ad_group").strip(),
            "cost": cost,
            "conversions": to_number(cell(r, "conversions"), decimal_comma),
            "clicks": to_number(cell(r, "clicks"), decimal_comma) if "clicks" in cols else None,
        })
    currency = ""
    if "currency" in cols:
        currency = next((cell(r, "currency").strip() for r in rows if cell(r, "currency").strip()), "")
    if not out:
        raise ReportError("The report has a header but no search term rows.")
    return {
        "rows": out,
        "preamble": preamble,
        "has_keyword": "keyword" in cols,
        "has_campaign": "campaign" in cols,
        "currency": currency,
        "decimal_comma": decimal_comma,
        "skipped_excluded": skipped_excluded,
    }


def analyse(report, target_cpa=None, protect=(), min_terms=2, top=25):
    rows = report["rows"]
    protect = [p.strip().lower() for p in protect if p.strip()]
    total_cost = sum(r["cost"] for r in rows)
    total_conv = sum(r["conversions"] for r in rows)

    if target_cpa:
        cutoff, cutoff_source = float(target_cpa), "your target cost per conversion"
    elif total_conv > 0:
        cutoff, cutoff_source = total_cost / total_conv, "this report's average cost per conversion (no target given)"
    else:
        raise ReportError(
            "Nothing in this report converted, so there is no cost per conversion to use as the cut-off. "
            "Run again with --target-cpa <what one conversion may cost you>.")

    # One entry per distinct search term, across ad groups and campaigns.
    terms = {}
    for r in rows:
        key = r["term"].lower()
        t = terms.setdefault(key, {"term": r["term"], "cost": 0.0, "conversions": 0.0, "clicks": 0.0,
                                   "keywords": {}, "campaigns": set()})
        t["cost"] += r["cost"]
        t["conversions"] += r["conversions"]
        t["clicks"] += r["clicks"] or 0
        if r["keyword"]:
            k = (r["keyword"], r["match"])
            t["keywords"][k] = t["keywords"].get(k, 0.0) + r["cost"]
        if r["campaign"]:
            t["campaigns"].add(r["campaign"])

    def is_protected(text, overlap=False):
        """A search is protected when it contains a protected phrase. A word or phrase used as a
        negative is protected when it overlaps one, since "linden" alone would block "linden plumbing"."""
        words = tokens(text)
        for p in protect:
            pw = tokens(p)
            if pw and (contains_phrase(words, pw) or (overlap and contains_phrase(pw, words))):
                return True
        return False

    keyword_texts = sorted({plain_keyword(r["keyword"]) for r in rows if r["keyword"]})
    keyword_words = [tokens(k) for k in keyword_texts]
    converting = [t for t in terms.values() if t["conversions"] > 0]

    def blocks_keyword(phrase):
        pw = tokens(phrase)
        return [k for k, kw in zip(keyword_texts, keyword_words) if contains_phrase(kw, pw)]

    def blocks_converting(phrase, exact=False):
        pw = tokens(phrase)
        if exact:
            return [t["term"] for t in converting if tokens(t["term"]) == pw]
        return [t["term"] for t in converting if contains_phrase(tokens(t["term"]), pw)]

    zero = [t for t in terms.values() if t["conversions"] == 0 and t["cost"] > 0]
    zero_cost = sum(t["cost"] for t in zero)

    past, protected_terms = [], []
    for t in sorted(zero, key=lambda t: -t["cost"]):
        if t["cost"] < cutoff:
            continue
        (protected_terms if is_protected(t["term"]) else past).append(t)
    below = [t for t in zero if t["cost"] < cutoff]

    # Words and two-word phrases that keep showing up in searches that never convert.
    grams = {}
    for t in terms.values():
        words = tokens(t["term"])
        seen = set()
        for n in (1, 2):
            for g in ngrams(words, n):
                if g in seen:
                    continue
                seen.add(g)
                e = grams.setdefault(g, {"phrase": g, "n": n, "cost": 0.0, "conversions": 0.0, "terms": []})
                e["cost"] += t["cost"]
                e["conversions"] += t["conversions"]
                e["terms"].append(t["term"])

    def gram_ok(e):
        if e["conversions"] > 0 or len(e["terms"]) < min_terms or e["cost"] < cutoff:
            return False
        ws = e["phrase"].split()
        if e["n"] == 1 and (ws[0] in STOPWORDS or len(ws[0]) < 3 or ws[0].isdigit()):
            return False
        if all(w in STOPWORDS for w in ws):
            return False
        return not is_protected(e["phrase"], overlap=True)

    leak, conflicts = [], []
    for e in sorted(grams.values(), key=lambda e: (-e["cost"], e["n"])):
        if not gram_ok(e):
            continue
        hit = blocks_keyword(e["phrase"])
        if hit:
            conflicts.append({"phrase": e["phrase"], "cost": e["cost"], "terms": len(e["terms"]), "your_keywords": hit[:5]})
        else:
            leak.append(e)
    # Drop a two-word phrase that covers exactly the same searches as one of its words.
    single = {e["phrase"]: set(e["terms"]) for e in leak if e["n"] == 1}
    leak = [e for e in leak if not (e["n"] == 2 and any(set(e["terms"]) == single.get(w) for w in e["phrase"].split()))]

    # Keywords that keep letting non-converting searches in.
    by_kw = {}
    for r in rows:
        if not r["keyword"]:
            continue
        k = (r["keyword"], r["match"])
        e = by_kw.setdefault(k, {"keyword": r["keyword"], "match": r["match"], "cost": 0.0, "conversions": 0.0,
                                 "zero_cost": 0.0, "zero_terms": set()})
        e["cost"] += r["cost"]
        e["conversions"] += r["conversions"]
        if terms[r["term"].lower()]["conversions"] == 0 and r["cost"] > 0:
            e["zero_cost"] += r["cost"]
            e["zero_terms"].add(r["term"])
    doors = [e for e in by_kw.values() if len(e["zero_terms"]) >= 3 and e["zero_cost"] >= cutoff]
    doors.sort(key=lambda e: -e["zero_cost"])

    # Draft negatives: phrase for each leak word, exact for terms past the cut-off that no word covers.
    drafts, covered = [], set()
    for e in leak[:top]:
        if any(contains_phrase(tokens(e["phrase"]), tokens(d["text"])) for d in drafts if d["match"] == "phrase"):
            continue
        if all(t.lower() in covered for t in e["terms"]):
            continue  # an earlier negative already blocks every one of these searches
        drafts.append({"text": e["phrase"], "match": "phrase", "cost": e["cost"], "searches": len(e["terms"]),
                       "campaigns": sorted({c for t in e["terms"] for c in terms[t.lower()]["campaigns"]}),
                       "blocks_converting": blocks_converting(e["phrase"]),
                       "other_forms": other_forms(e["phrase"])})
        covered.update(t.lower() for t in e["terms"])
    for t in past:
        if t["term"].lower() in covered:
            continue
        drafts.append({"text": t["term"], "match": "exact", "cost": t["cost"], "searches": 1,
                       "campaigns": sorted(t["campaigns"]), "blocks_keyword": blocks_keyword_exact(t["term"], keyword_texts),
                       "blocks_converting": blocks_converting(t["term"], exact=True), "other_forms": []})

    def term_out(t):
        top_kw = sorted(t["keywords"].items(), key=lambda kv: -kv[1])
        return {"term": t["term"], "cost": round(t["cost"], 2), "conversions": t["conversions"],
                "clicks": t["clicks"], "matched_keywords": ["%s (%s)" % (k, m) if m else k for (k, m), _ in top_kw[:3]],
                "campaigns": sorted(t["campaigns"])}

    return {
        "source": {
            "report_lines": report["preamble"],
            "rows": len(rows),
            "distinct_search_terms": len(terms),
            "already_excluded_rows_skipped": report["skipped_excluded"],
            "keyword_column": report["has_keyword"],
            "currency": report["currency"],
            "decimal": "comma" if report["decimal_comma"] else "point",
        },
        "cutoff": {"value": round(cutoff, 2), "source": cutoff_source},
        "totals": {
            "cost": round(total_cost, 2),
            "conversions": round(total_conv, 2),
            "zero_conversion_cost": round(zero_cost, 2),
            "zero_conversion_share": round(zero_cost / total_cost, 3) if total_cost else 0,
            "past_cutoff_cost": round(sum(t["cost"] for t in past), 2),
            "past_cutoff_terms": len(past),
            "below_cutoff_terms": len(below),
            "below_cutoff_cost": round(sum(t["cost"] for t in below), 2),
        },
        "past_cutoff": [term_out(t) for t in past[:top]],
        "protected_left_alone": [term_out(t) for t in protected_terms[:top]],
        "leak_words": [{"phrase": e["phrase"], "cost": round(e["cost"], 2), "searches": len(e["terms"]),
                        "examples": e["terms"][:5]} for e in leak[:top]],
        "would_block_your_keywords": conflicts[:top],
        "keywords_letting_junk_in": [{"keyword": e["keyword"], "match": e["match"], "cost": round(e["cost"], 2),
                                      "conversions": e["conversions"], "zero_conversion_cost": round(e["zero_cost"], 2),
                                      "zero_conversion_searches": len(e["zero_terms"]),
                                      "examples": sorted(e["zero_terms"])[:5]} for e in doors[:top]],
        "draft_negatives": [dict(d, cost=round(d["cost"], 2)) for d in drafts],
    }


def blocks_keyword_exact(term, keyword_texts):
    return [k for k in keyword_texts if k == term.lower().strip()]


def other_forms(phrase):
    """Negatives don't match close variants, so plural and singular need their own entry."""
    ws = phrase.split()
    last = ws[-1]
    if len(last) < 4 or not last.isalpha():
        return []
    if last.endswith("ies"):
        alt = last[:-3] + "y"
    elif last.endswith("s") and not last.endswith("ss"):
        alt = last[:-1]
    elif last.endswith("y") and last[-2:-1] not in "aeiou":
        alt = last[:-1] + "ies"
    else:
        alt = last + "s"
    return [" ".join(ws[:-1] + [alt])]


def money(v, cur):
    return ("%s %s" % (cur, format(v, ",.2f"))).strip()


def markdown(res):
    cur = res["source"]["currency"]
    t = res["totals"]
    out = []
    src = res["source"]
    out.append("# Search-term leak: the numbers")
    if src["report_lines"]:
        out.append("Report: " + " | ".join(src["report_lines"]))
    out.append("%d rows, %d distinct searches%s. Decimal %s." % (
        src["rows"], src["distinct_search_terms"],
        ", %d already-excluded rows skipped" % src["already_excluded_rows_skipped"] if src["already_excluded_rows_skipped"] else "",
        src["decimal"]))
    if not src["keyword_column"]:
        out.append("\n**The Keyword column is missing.** Without it you can't see which of your keywords let each "
                   "search in. Ask for the report again with Columns > Keyword switched on.")
    out.append("\n## Totals")
    out.append("- Spend in the report: %s, %s conversions" % (money(t["cost"], cur), t["conversions"]))
    out.append("- Spent on searches that never converted: %s (%.0f%%)" % (money(t["zero_conversion_cost"], cur), 100 * t["zero_conversion_share"]))
    out.append("- Cut-off: %s, %s" % (money(res["cutoff"]["value"], cur), res["cutoff"]["source"]))
    out.append("- Past the cut-off with zero conversions: %d searches, %s" % (t["past_cutoff_terms"], money(t["past_cutoff_cost"], cur)))
    out.append("- Below the cut-off (too early to judge one by one): %d searches, %s" % (t["below_cutoff_terms"], money(t["below_cutoff_cost"], cur)))

    def table(title, head, rows):
        if not rows:
            return
        out.append("\n## " + title)
        out.append("| " + " | ".join(head) + " |")
        out.append("|" + "---|" * len(head))
        for r in rows:
            out.append("| " + " | ".join(str(c).replace("|", "/") for c in r) + " |")

    table("Leak words (in several searches, never converted)", ["Word or phrase", "Cost", "Searches", "Examples"],
          [[w["phrase"], money(w["cost"], cur), w["searches"], "; ".join(w["examples"][:3])] for w in res["leak_words"]])
    table("Searches past the cut-off", ["Search", "Cost", "Clicks", "Matched keyword", "Campaign"],
          [[p["term"], money(p["cost"], cur), int(p["clicks"]), ", ".join(p["matched_keywords"]) or "?",
            ", ".join(p["campaigns"])] for p in res["past_cutoff"]])
    table("Keywords letting non-converting searches in", ["Keyword", "Match", "Cost", "Conv.", "Wasted", "Searches", "Examples"],
          [[k["keyword"], k["match"], money(k["cost"], cur), k["conversions"], money(k["zero_conversion_cost"], cur),
            k["zero_conversion_searches"], "; ".join(k["examples"][:3])] for k in res["keywords_letting_junk_in"]])
    table("Not proposed: would block one of your own keywords", ["Word or phrase", "Cost", "Searches", "Your keyword"],
          [[c["phrase"], money(c["cost"], cur), c["terms"], ", ".join(c["your_keywords"])] for c in res["would_block_your_keywords"]])
    table("Protected, left alone", ["Search", "Cost"], [[p["term"], money(p["cost"], cur)] for p in res["protected_left_alone"]])
    table("Draft negatives (judge each one before using it)", ["Negative", "Match", "Cost behind it", "Campaigns", "Warnings"],
          [[("\"%s\"" % d["text"]) if d["match"] == "phrase" else "[%s]" % d["text"], d["match"], money(d["cost"], cur),
            ", ".join(d["campaigns"]),
            "; ".join(filter(None, [
                ("blocks converting: " + ", ".join(d["blocks_converting"][:3])) if d.get("blocks_converting") else "",
                ("is your keyword: " + ", ".join(d["blocks_keyword"])) if d.get("blocks_keyword") else "",
                ("also add: " + ", ".join(d["other_forms"])) if d.get("other_forms") else "",
            ]))] for d in res["draft_negatives"]])
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Find the search terms and words leaking Google Ads spend.")
    ap.add_argument("report", help="search terms report, .csv or .tsv")
    ap.add_argument("--target-cpa", type=float, help="what one conversion may cost you; default: the report's average")
    ap.add_argument("--protect", default="", help="comma-separated brand or protected words, never proposed")
    ap.add_argument("--min-terms", type=int, default=2, help="a leak word must appear in at least this many searches")
    ap.add_argument("--top", type=int, default=25, help="rows per table")
    ap.add_argument("--decimal", choices=["point", "comma"], help="override number format detection")
    ap.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    a = ap.parse_args(argv)
    try:
        report = read_report(a.report, a.decimal)
        res = analyse(report, a.target_cpa, a.protect.split(","), a.min_terms, a.top)
    except (ReportError, OSError) as e:
        print("search-term-leak: %s" % e, file=sys.stderr)
        return 2
    print(json.dumps(res, indent=1, ensure_ascii=False) if a.json else markdown(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
