#!/usr/bin/env python3
"""Campaign from one link: the checks and file-writing behind the campaign-from-link skill.

The model reads the website and drafts the campaign as JSON (schema in SKILL.md). This
script holds the draft to Google Ads' limits, refuses anything that would be rejected or
would undercut itself, works out the budget arithmetic, and writes:

  * a Google Ads Editor import file (CSV, one row per campaign, ad group, keyword,
    negative, ad, sitelink and callout), every entity paused, and
  * a readable summary in Markdown.

    python3 campaign.py draft.json --csv campaign.csv --summary summary.md
    python3 campaign.py draft.json --check      # only the checks

Exit code 0 when the draft passes (warnings allowed), 1 when it has errors. Every error
names the line and its length, so the model can rewrite and run it again.

Standard library only, Python 3.8+. MIT licence, see ../LICENSE.
"""

import argparse
import csv
import io
import json
import re
import sys
import unicodedata
from urllib.parse import urlparse

LIMITS = {
    "headline": 30, "description": 90, "path": 15, "keyword_chars": 80, "keyword_words": 10,
    "sitelink_text": 25, "sitelink_desc": 35, "callout": 25,
}
MATCH_TYPES = {"exact": "Exact", "phrase": "Phrase", "broad": "Broad"}
BID_STRATEGIES = {
    "maximize clicks": "Maximize clicks", "manual cpc": "Manual CPC",
    "maximize conversions": "Maximize conversions", "target cpa": "Target CPA",
    "maximize conversion value": "Maximize conversion value", "target roas": "Target ROAS",
}
# Characters Google rejects in keywords.
BAD_KEYWORD_CHARS = set("!@%^*()={};~`<>?\\|,")
DAYS_PER_MONTH = 30.4


class DraftError(Exception):
    pass


def width(text):
    """Characters as Google Ads counts them: full-width (CJK) characters count twice."""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def words(text):
    return re.findall(r"[^\W_]+(?:['\-][^\W_]+)*", text.lower())


def norm(text):
    return re.sub(r"\s+", " ", (text or "").strip())


def domain(url):
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def negative_blocks(neg_words, match, kw_words):
    """Would a negative keyword stop ads showing for a search equal to this keyword?"""
    if not neg_words:
        return False
    if match == "exact":
        return neg_words == kw_words
    if match == "phrase":
        n = len(neg_words)
        return any(kw_words[i:i + n] == neg_words for i in range(len(kw_words) - n + 1))
    return set(neg_words) <= set(kw_words)


class Checker:
    def __init__(self):
        self.errors = []
        self.warnings = []

    def error(self, where, msg):
        self.errors.append("%s: %s" % (where, msg))

    def warn(self, where, msg):
        self.warnings.append("%s: %s" % (where, msg))

    def text(self, where, value, limit_key, kind):
        value = norm(value)
        if not value:
            self.error(where, "empty %s" % kind)
            return value
        w = width(value)
        if w > LIMITS[limit_key]:
            self.error(where, "%s is %d characters, limit %d: %r" % (kind, w, LIMITS[limit_key], value))
        if re.search(r"([!?.])\1", value):
            self.error(where, "repeated punctuation in %r (Google rejects it)" % value)
        if "{" in value or "}" in value:
            self.error(where, "braces in %r: keyword insertion isn't supported here" % value)
        shouty = [t for t in re.findall(r"[A-Z]{5,}", value)]
        if shouty:
            self.error(where, "capital letters used for emphasis in %r (Google rejects it)" % value)
        return value


def check(draft):
    c = Checker()
    if not isinstance(draft, dict):
        raise DraftError("The draft must be a JSON object.")
    biz = draft.get("business") or {}
    site = norm(biz.get("url"))
    if not site.startswith(("http://", "https://")):
        c.error("business.url", "the website address must start with https://")
    site_domain = domain(site)

    camp = draft.get("campaign") or {}
    camp_name = norm(camp.get("name"))
    if not camp_name:
        c.error("campaign.name", "missing")
    try:
        budget = float(camp.get("budget_daily"))
        if budget <= 0:
            raise ValueError
    except (TypeError, ValueError):
        c.error("campaign.budget_daily", "must be a number above 0")
        budget = None
    strategy = BID_STRATEGIES.get(norm(camp.get("bid_strategy")).lower())
    if not strategy:
        c.error("campaign.bid_strategy", "use one of: %s" % ", ".join(BID_STRATEGIES.values()))
    langs = camp.get("languages") or []
    if not langs:
        c.warn("campaign.languages", "no language set; Editor will use the account default")

    def check_url(where, url):
        url = norm(url)
        if not url.startswith("https://") and not url.startswith("http://"):
            c.error(where, "final URL must start with https://")
        elif site_domain and domain(url) != site_domain and not domain(url).endswith("." + site_domain):
            c.warn(where, "final URL %s is not on %s" % (url, site_domain))
        return url

    groups = draft.get("ad_groups") or []
    if not groups:
        c.error("ad_groups", "at least one ad group is needed")
    seen_kw = {}
    positives = []
    group_names = set()
    for gi, g in enumerate(groups):
        gw = "ad_groups[%d] (%s)" % (gi, norm(g.get("name")) or "unnamed")
        name = norm(g.get("name"))
        if not name:
            c.error(gw + ".name", "missing")
        elif name.lower() in group_names:
            c.error(gw + ".name", "two ad groups are called %r" % name)
        group_names.add(name.lower())
        g_url = check_url(gw + ".final_url", g.get("final_url"))
        kws = g.get("keywords") or []
        if len(kws) < 3:
            c.warn(gw, "only %d keywords; 5 to 20 close variants of one theme work best" % len(kws))
        if len(kws) > 30:
            c.warn(gw, "%d keywords; split the theme into two ad groups" % len(kws))
        for ki, k in enumerate(kws):
            kw = "%s.keywords[%d]" % (gw, ki)
            text = norm(k.get("text")).lower()
            match = norm(k.get("match")).lower()
            if match not in MATCH_TYPES:
                c.error(kw, "match must be exact, phrase or broad")
            if not text:
                c.error(kw, "empty keyword")
                continue
            if re.search(r'[\[\]"+]', text):
                c.error(kw, "write %r without brackets, quotes or +; the match type goes in 'match'" % text)
            bad = sorted(set(text) & BAD_KEYWORD_CHARS)
            if bad:
                c.error(kw, "%r contains %s, which Google rejects in keywords" % (text, " ".join(bad)))
            if width(text) > LIMITS["keyword_chars"]:
                c.error(kw, "%r is longer than 80 characters" % text)
            if len(text.split()) > LIMITS["keyword_words"]:
                c.error(kw, "%r has more than 10 words" % text)
            key = (text, match)
            if key in seen_kw:
                c.error(kw, "%r (%s) is also in %s; one keyword, one ad group" % (text, match, seen_kw[key]))
            seen_kw[key] = name
            positives.append((text, name))
        ads = g.get("ads") or []
        if not ads:
            c.error(gw + ".ads", "each ad group needs a responsive search ad")
        for ai, ad in enumerate(ads):
            aw = "%s.ads[%d]" % (gw, ai)
            heads = ad.get("headlines") or []
            if len(heads) < 3 or len(heads) > 15:
                c.error(aw + ".headlines", "%d headlines; Google takes 3 to 15 (aim for 15)" % len(heads))
            elif len(heads) < 15:
                c.warn(aw + ".headlines", "%d headlines; 15 gives Google the most to test" % len(heads))
            seen_h = set()
            pinned_1 = 0
            for hi, h in enumerate(heads):
                hw = "%s.headlines[%d]" % (aw, hi)
                h = h if isinstance(h, dict) else {"text": h}
                t = c.text(hw, h.get("text"), "headline", "headline")
                if "!" in t:
                    c.error(hw, "headlines can't contain '!': %r" % t)
                if t.lower() in seen_h:
                    c.error(hw, "duplicate headline %r" % t)
                seen_h.add(t.lower())
                pin = h.get("pin")
                if pin not in (None, 1, 2, 3):
                    c.error(hw, "pin must be 1, 2 or 3")
                if pin == 1:
                    pinned_1 += 1
            if heads and pinned_1 == 0:
                c.error(aw + ".headlines", "pin the brand or positioning line to position 1")
            if pinned_1 > 3:
                c.warn(aw + ".headlines", "%d headlines pinned to position 1; 1 to 3 is enough" % pinned_1)
            descs = ad.get("descriptions") or []
            if len(descs) < 2 or len(descs) > 4:
                c.error(aw + ".descriptions", "%d descriptions; Google takes 2 to 4" % len(descs))
            seen_d = set()
            for di, d in enumerate(descs):
                t = c.text("%s.descriptions[%d]" % (aw, di), d, "description", "description")
                if t.count("!") > 1:
                    c.error("%s.descriptions[%d]" % (aw, di), "at most one '!' per description")
                if t.lower() in seen_d:
                    c.error("%s.descriptions[%d]" % (aw, di), "duplicate description")
                seen_d.add(t.lower())
            for p in ("path1", "path2"):
                v = norm(ad.get(p))
                if v and (width(v) > LIMITS["path"] or " " in v):
                    c.error("%s.%s" % (aw, p), "path %r: up to 15 characters, no spaces" % v)
            if ad.get("final_url"):
                check_url(aw + ".final_url", ad.get("final_url"))
            elif not g_url:
                c.error(aw + ".final_url", "no final URL on the ad or its ad group")

    negs = draft.get("negatives") or []
    if not negs:
        c.warn("negatives", "no starter negatives; most accounts need jobs, free, DIY and the like")
    seen_neg = set()
    for ni, n in enumerate(negs):
        nw = "negatives[%d]" % ni
        text = norm(n.get("text")).lower()
        match = norm(n.get("match")).lower()
        if match not in MATCH_TYPES:
            c.error(nw, "match must be exact, phrase or broad")
            continue
        if not text:
            c.error(nw, "empty negative")
            continue
        if (text, match) in seen_neg:
            c.warn(nw, "duplicate negative %r" % text)
        seen_neg.add((text, match))
        for kw_text, group in positives:
            if negative_blocks(words(text), match, words(kw_text)):
                c.error(nw, "%s negative %r would block your own keyword %r in %s"
                        % (match, text, kw_text, group))

    links = draft.get("sitelinks") or []
    if len(links) < 4:
        c.warn("sitelinks", "%d sitelinks; 4 or more lets Google show the full set" % len(links))
    for si, s in enumerate(links):
        sw = "sitelinks[%d]" % si
        c.text(sw + ".text", s.get("text"), "sitelink_text", "sitelink text")
        d1, d2 = norm(s.get("description1")), norm(s.get("description2"))
        if bool(d1) != bool(d2):
            c.error(sw, "give both sitelink descriptions or neither")
        if d1:
            c.text(sw + ".description1", d1, "sitelink_desc", "sitelink description")
            c.text(sw + ".description2", d2, "sitelink_desc", "sitelink description")
        check_url(sw + ".final_url", s.get("final_url"))
    page = lambda u: norm(u).split("#")[0].rstrip("/")
    g_pages = {page(g.get("final_url")) for g in groups if g.get("final_url")}
    if len(groups) > 1 and len(g_pages) == 1:
        c.warn("ad_groups", "every ad group lands on the same page; on a one-page site use 2 or 3 ad groups, "
                            "and link to deeper pages if the site has them")
    l_pages = [page(s.get("final_url")) for s in links if s.get("final_url")]
    if len(l_pages) > 1 and len(set(l_pages)) == 1:
        c.warn("sitelinks", "all sitelinks go to the same page (only # sections differ); Google often disapproves "
                            "sitelinks without distinct pages, so leave them out on a one-page site")

    cpcs = [float(x) for x in ((draft.get("budget_math") or {}).get("cpc_low"),
                               (draft.get("budget_math") or {}).get("cpc_high")) if x]
    avg_cpc = sum(cpcs) / len(cpcs) if cpcs else (float(camp.get("max_cpc") or 0) or None)
    if budget and avg_cpc and groups:
        clicks = budget / avg_cpc
        if clicks < 3 * len(groups):
            c.warn("ad_groups", "the budget buys about %.0f clicks a day across %d ad groups; with under ~3 a day "
                                "per group they learn slowly, so merge into fewer" % (clicks, len(groups)))

    callouts = draft.get("callouts") or []
    if len(callouts) < 4:
        c.warn("callouts", "%d callouts; 4 or more is usual" % len(callouts))
    for ci, t in enumerate(callouts):
        c.text("callouts[%d]" % ci, t, "callout", "callout")

    return c, budget, strategy


def budget_math(draft):
    """Daily budget a lead goal needs at a CPC range. Labelled an estimate wherever shown."""
    m = draft.get("budget_math")
    if not m:
        return None
    try:
        leads = float(m["leads_per_month"])
        rate = float(m["conversion_rate"])
        lo, hi = float(m["cpc_low"]), float(m["cpc_high"])
    except (KeyError, TypeError, ValueError):
        raise DraftError("budget_math needs leads_per_month, conversion_rate (e.g. 0.05), cpc_low and cpc_high.")
    if not (0 < rate < 1) or leads <= 0 or lo <= 0 or hi < lo:
        raise DraftError("budget_math: conversion_rate between 0 and 1, leads and CPCs above 0, cpc_high >= cpc_low.")
    clicks = leads / rate
    return {
        "leads_per_month": leads, "conversion_rate": rate, "cpc_low": lo, "cpc_high": hi,
        "clicks_per_month": round(clicks),
        "daily_low": round(clicks * lo / DAYS_PER_MONTH, 2),
        "daily_high": round(clicks * hi / DAYS_PER_MONTH, 2),
        "cost_per_lead_low": round(lo / rate, 2), "cost_per_lead_high": round(hi / rate, 2),
    }


HEADER = (["Campaign", "Campaign type", "Campaign status", "Budget", "Bid strategy type", "Networks", "Languages",
           "Ad group", "Ad group status", "Max CPC", "Keyword", "Criterion Type", "Status", "Ad type"]
          + [f for i in range(1, 16) for f in ("Headline %d" % i, "Headline %d position" % i)]
          + [f for i in range(1, 5) for f in ("Description %d" % i, "Description %d position" % i)]
          + ["Path 1", "Path 2", "Final URL", "Link text", "Description line 1", "Description line 2",
             "Callout text"])


def rows(draft, strategy):
    camp = draft["campaign"]
    name = norm(camp["name"])
    out = []

    def row(**cells):
        r = dict.fromkeys(HEADER, "")
        r.update({k: v for k, v in cells.items() if v is not None})
        out.append(r)

    max_cpc = camp.get("max_cpc")
    row(**{"Campaign": name, "Campaign type": "Search", "Campaign status": "Paused",
           "Budget": "%.2f" % float(camp["budget_daily"]), "Bid strategy type": strategy,
           "Networks": camp.get("networks") or "Google search",
           "Languages": ";".join(camp.get("languages") or [])})
    for g in draft["ad_groups"]:
        gname = norm(g["name"])
        g_cpc = g.get("max_cpc", max_cpc)
        row(**{"Campaign": name, "Ad group": gname, "Ad group status": "Paused",
               "Max CPC": "%.2f" % float(g_cpc) if g_cpc not in (None, "") else ""})
        for k in g["keywords"]:
            row(**{"Campaign": name, "Ad group": gname, "Keyword": norm(k["text"]).lower(),
                   "Criterion Type": MATCH_TYPES[norm(k["match"]).lower()], "Status": "Paused"})
        for ad in g["ads"]:
            cells = {"Campaign": name, "Ad group": gname, "Ad type": "Responsive search ad", "Status": "Paused",
                     "Path 1": norm(ad.get("path1")), "Path 2": norm(ad.get("path2")),
                     "Final URL": norm(ad.get("final_url") or g.get("final_url"))}
            for i, h in enumerate(ad["headlines"], 1):
                h = h if isinstance(h, dict) else {"text": h}
                cells["Headline %d" % i] = norm(h["text"])
                if h.get("pin"):
                    cells["Headline %d position" % i] = str(h["pin"])
            for i, d in enumerate(ad["descriptions"], 1):
                cells["Description %d" % i] = norm(d)
            row(**cells)
    for n in draft.get("negatives") or []:
        row(**{"Campaign": name, "Keyword": norm(n["text"]).lower(),
               "Criterion Type": "Campaign Negative " + MATCH_TYPES[norm(n["match"]).lower()]})
    for s in draft.get("sitelinks") or []:
        row(**{"Campaign": name, "Link text": norm(s["text"]), "Final URL": norm(s["final_url"]),
               "Description line 1": norm(s.get("description1")),
               "Description line 2": norm(s.get("description2"))})
    for t in draft.get("callouts") or []:
        row(**{"Campaign": name, "Callout text": norm(t)})
    return out


def write_csv(draft, strategy):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=HEADER, lineterminator="\n")
    w.writeheader()
    for r in rows(draft, strategy):
        w.writerow(r)
    return buf.getvalue()


def money(x, cur):
    return ("%s %s" % (cur, "{:,.2f}".format(x))).strip()


def summary(draft, strategy, math, warnings):
    camp = draft["campaign"]
    biz = draft.get("business") or {}
    cur = norm(camp.get("currency"))
    L = []
    L.append("# %s" % norm(camp["name"]))
    L.append("")
    L.append("Built from %s. Everything imports **paused**; nothing spends until you turn it on." % norm(biz.get("url")))
    if biz.get("summary"):
        L.append("")
        L.append(norm(biz["summary"]))
    n_kw = sum(len(g["keywords"]) for g in draft["ad_groups"])
    L += ["", "## At a glance", "",
          "- Search campaign, %d ad groups, %d keywords, %d negatives, %d sitelinks, %d callouts"
          % (len(draft["ad_groups"]), n_kw, len(draft.get("negatives") or []),
             len(draft.get("sitelinks") or []), len(draft.get("callouts") or [])),
          "- Daily budget: %s, bidding: %s%s" % (
              money(float(camp["budget_daily"]), cur), strategy,
              (", max CPC %s" % money(float(camp["max_cpc"]), cur)) if camp.get("max_cpc") else "")]
    if camp.get("languages"):
        L.append("- Languages: %s" % ", ".join(camp["languages"]))
    if camp.get("locations"):
        L.append("- Locations (set these in Editor after import): %s" % "; ".join(camp["locations"]))
    if camp.get("budget_reasoning") or camp.get("bidding_reasoning"):
        L += ["", "## Budget and bidding", ""]
        if camp.get("budget_reasoning"):
            L.append(norm(camp["budget_reasoning"]))
        if math:
            L += ["", "Estimate, not a quote: %d leads a month at a conversion rate of %.1f%% needs about %d clicks. "
                  "At %s to %s a click that is %s to %s a day, or %s to %s per lead."
                  % (math["leads_per_month"], math["conversion_rate"] * 100, math["clicks_per_month"],
                     money(math["cpc_low"], cur), money(math["cpc_high"], cur), money(math["daily_low"], cur),
                     money(math["daily_high"], cur), money(math["cost_per_lead_low"], cur),
                     money(math["cost_per_lead_high"], cur))]
        if camp.get("bidding_reasoning"):
            L += ["", norm(camp["bidding_reasoning"])]
    for g in draft["ad_groups"]:
        L += ["", "## Ad group: %s" % norm(g["name"]), "", "Landing page: %s" % norm(g.get("final_url")), ""]
        if g.get("why"):
            L += [norm(g["why"]), ""]
        kws = ["[%s]" % k["text"] if k["match"] == "exact" else '"%s"' % k["text"] if k["match"] == "phrase"
               else k["text"] for k in g["keywords"]]
        L.append("Keywords: " + ", ".join(kws))
        for ad in g["ads"]:
            L += ["", "Responsive search ad (headlines, pinned ones marked):", ""]
            for h in ad["headlines"]:
                h = h if isinstance(h, dict) else {"text": h}
                L.append("- %s%s (%d)" % (norm(h["text"]), "  [pinned %d]" % h["pin"] if h.get("pin") else "",
                                          width(norm(h["text"]))))
            L += ["", "Descriptions:", ""]
            L += ["- %s (%d)" % (norm(d), width(norm(d))) for d in ad["descriptions"]]
    if draft.get("negatives"):
        L += ["", "## Starter negatives (campaign level)", ""]
        L.append(", ".join('"%s"' % n["text"] if n["match"] == "phrase" else "[%s]" % n["text"]
                           if n["match"] == "exact" else n["text"] for n in draft["negatives"]))
    if draft.get("sitelinks") or draft.get("callouts"):
        L += ["", "## Assets", ""]
        for s in draft.get("sitelinks") or []:
            L.append("- Sitelink: %s -> %s" % (norm(s["text"]), norm(s["final_url"])))
        for t in draft.get("callouts") or []:
            L.append("- Callout: %s" % norm(t))
    if warnings:
        L += ["", "## Worth a look", ""] + ["- %s" % w for w in warnings]
    L += ["", "## Before you turn it on", ""]
    if strategy == "Maximize clicks" and camp.get("max_cpc"):
        L.append("- In the campaign's bidding settings, set the maximum CPC bid limit to %s. The import file "
                 "can't carry it, and without it Maximize clicks has no cap." % money(float(camp["max_cpc"]), cur))
    L += ["- Set the locations, with the location option \"Presence: people in or regularly in your locations\", "
          "and check the language in Google Ads Editor.",
          "- If Editor asks whether the campaign contains EU political advertising, answer no.",
          "- Make sure conversion tracking records your leads or sales; without it, no bidding strategy can learn.",
          "- Keyword volumes and click prices here are estimates from the website, not Google's Keyword Planner."]
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check a drafted Google Ads campaign and write the Editor file.")
    ap.add_argument("draft", help="campaign draft as JSON")
    ap.add_argument("--csv", help="write the Google Ads Editor import file here")
    ap.add_argument("--summary", help="write the Markdown summary here")
    ap.add_argument("--check", action="store_true", help="only run the checks")
    args = ap.parse_args(argv)
    try:
        with open(args.draft, encoding="utf-8") as f:
            draft = json.load(f)
        c, budget, strategy = check(draft)
        math = budget_math(draft)
        if math and budget and not (math["daily_low"] * 0.9 <= budget <= math["daily_high"] * 1.1):
            c.warn("campaign.budget_daily", "%.2f a day is outside the estimated range %.2f to %.2f; say why"
                   % (budget, math["daily_low"], math["daily_high"]))
    except (OSError, ValueError, DraftError) as e:
        print("Error: %s" % e, file=sys.stderr)
        return 1
    for w in c.warnings:
        print("warning: " + w)
    if c.errors:
        for e in c.errors:
            print("ERROR: " + e)
        print("\n%d error(s). Fix the draft and run again; nothing was written." % len(c.errors))
        return 1
    print("Draft passes: %d ad groups, %d keywords." % (
        len(draft["ad_groups"]), sum(len(g["keywords"]) for g in draft["ad_groups"])))
    if args.check:
        return 0
    if args.csv:
        with open(args.csv, "w", encoding="utf-8", newline="") as f:
            f.write(write_csv(draft, strategy))
        print("Wrote " + args.csv)
    text = summary(draft, strategy, math, c.warnings)
    if args.summary:
        with open(args.summary, "w", encoding="utf-8") as f:
            f.write(text)
        print("Wrote " + args.summary)
    elif not args.csv:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
