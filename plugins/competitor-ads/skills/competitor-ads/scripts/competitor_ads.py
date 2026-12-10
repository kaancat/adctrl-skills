#!/usr/bin/env python3
"""Competitor ads: the ranking and checks behind the competitor-ads skill.

The model reads a competitor's active ads in Meta's Ad Library (or from screenshots) and writes
them down as JSON (schema in SKILL.md). This script does the parts that go wrong by hand:

  rank   works out how long each active ad has run, counts each "N ads use this creative and
         text" group once, ranks them and names the top three.

      python3 competitor_ads.py rank draft.json

  build  checks the user's own versions of the top ads (their words, not the competitor's; their
         website, not the competitor's; a real Meta call to action; no claim the library can't
         back), then writes a ready-to-paste brief in Markdown and a build plan with the campaign,
         ad set and ads, every one paused.

      python3 competitor_ads.py build draft.json --brief brief.md --plan plan.json

Exit code 0 when the draft passes (warnings allowed), 1 when it has errors. Every error names the
ad and the field, so the model can rewrite and run it again.

The Ad Library shows when an ad started and how many ads share its creative. It shows no spend,
clicks or sales for ordinary ads, so the ranking measures how long a competitor has kept paying
for an ad, not whether it sells. Nothing here claims more.

Standard library only, Python 3.8+. MIT licence, see ../LICENSE.
"""

import argparse
import datetime as dt
import json
import re
import sys
from urllib.parse import urlparse

TOP = 3
# Fewer days than this and the ad is too new to say anything about it.
MIN_DAYS = 14
# Where Meta cuts text in most feed placements before "See more" / an ellipsis. Warnings, not
# errors: Meta accepts longer text, it just isn't seen.
SOFT = {"primary_text": 125, "headline": 40, "description": 30}
# Copying this many words in a row from the competitor is copying, not writing your own.
COPY_RUN = 5
CTAS = {
    "SHOP_NOW", "LEARN_MORE", "SIGN_UP", "BOOK_NOW", "CONTACT_US", "GET_OFFER", "GET_QUOTE",
    "ORDER_NOW", "SUBSCRIBE", "APPLY_NOW", "DOWNLOAD", "CALL_NOW", "WATCH_MORE", "SEND_MESSAGE",
    "GET_DIRECTIONS", "BUY_TICKETS", "NO_BUTTON",
}
OBJECTIVES = {
    "sales": "OUTCOME_SALES", "outcome_sales": "OUTCOME_SALES",
    "leads": "OUTCOME_LEADS", "outcome_leads": "OUTCOME_LEADS",
    "traffic": "OUTCOME_TRAFFIC", "outcome_traffic": "OUTCOME_TRAFFIC",
    "engagement": "OUTCOME_ENGAGEMENT", "outcome_engagement": "OUTCOME_ENGAGEMENT",
    "awareness": "OUTCOME_AWARENESS", "outcome_awareness": "OUTCOME_AWARENESS",
}
FORMATS = {"image", "video", "carousel", "collection", "text"}
# The library can't show any of these for an ordinary ad, so the analysis must not claim them.
RESULT_CLAIMS = re.compile(
    r"\b(roas|return on ad spend|spent|spends|spending|budget of|revenue|sales of|cpa|cpc|ctr|"
    r"click-through|conversion rate|converts at|best[- ]selling ad|top[- ]performing|most profitable)\b",
    re.I,
)


class DraftError(Exception):
    pass


def norm(text):
    return re.sub(r"\s+", " ", str(text or "").strip())


def words(text):
    return re.findall(r"[^\W_]+(?:['\-][^\W_]+)*", norm(text).lower())


def domain(url):
    host = (urlparse(norm(url)).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def parse_date(value, where):
    value = norm(value)
    for fmt in ("%Y-%m-%d", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y"):
        try:
            return dt.datetime.strptime(value, fmt).date()
        except ValueError:
            pass
    raise DraftError("%s: can't read the date %r; write it as YYYY-MM-DD" % (where, value))


def cta_code(value):
    return re.sub(r"[^A-Z]+", "_", norm(value).upper()).strip("_")


def shared_run(mine, theirs, n=COPY_RUN):
    """The first run of n or more words that `mine` takes from `theirs`, or ''."""
    a, b = words(mine), words(theirs)
    if len(a) < n or len(b) < n:
        return ""
    grams = {tuple(b[i:i + n]) for i in range(len(b) - n + 1)}
    for i in range(len(a) - n + 1):
        if tuple(a[i:i + n]) in grams:
            return " ".join(a[i:i + n])
    return ""


class Checker:
    def __init__(self):
        self.errors = []
        self.warnings = []

    def error(self, where, msg):
        self.errors.append("%s: %s" % (where, msg))

    def warn(self, where, msg):
        self.warnings.append("%s: %s" % (where, msg))


# ------------------------------------------------------------------------------------- ranking

def rank(draft, c=None):
    """Active library ads ranked by days running, then by versions. Returns (ranked, checker)."""
    c = c or Checker()
    if not isinstance(draft, dict):
        raise DraftError("The draft must be a JSON object.")
    comp = draft.get("competitor") or {}
    if not norm(comp.get("name")):
        c.error("competitor.name", "name the advertiser as the Ad Library shows it")
    as_of = parse_date(draft.get("as_of") or dt.date.today().isoformat(), "as_of")
    ads = draft.get("library_ads")
    if not isinstance(ads, list) or not ads:
        c.error("library_ads", "no ads: list every active ad you read in the library")
        return [], c
    seen, ranked = {}, []
    for i, ad in enumerate(ads):
        where = "library_ads[%d]" % i
        ad_id = norm(ad.get("id")) or "ad %d" % (i + 1)
        if ad_id in seen:
            c.error(where, "library ID %s is listed twice" % ad_id)
            continue
        seen[ad_id] = True
        if ad.get("ended") or norm(ad.get("status")).lower() == "inactive":
            c.warn(where, "%s has stopped running; left out (only active ads count)" % ad_id)
            continue
        if not norm(ad.get("started")):
            c.error(where, "%s has no start date: read \"Started running on\" from the library" % ad_id)
            continue
        try:
            started = parse_date(ad.get("started"), where)
        except DraftError as e:
            c.error(where, str(e).split(": ", 1)[1])
            continue
        if started > as_of:
            c.error(where, "%s starts after as_of (%s)" % (ad_id, as_of.isoformat()))
            continue
        versions = ad.get("versions", 1)
        if not isinstance(versions, int) or versions < 1:
            c.error(where, "versions must be a whole number of 1 or more (the \"N ads use this creative and text\" count)")
            versions = 1
        fmt = norm(ad.get("format")).lower()
        if fmt and fmt not in FORMATS:
            c.warn(where, "format %r is not one of %s" % (fmt, ", ".join(sorted(FORMATS))))
        if not norm(ad.get("primary_text")) and not norm(ad.get("headline")):
            c.warn(where, "%s has no text written down; the analysis will be thin" % ad_id)
        ranked.append(dict(ad, id=ad_id, versions=versions, started=started.isoformat(),
                           days=(as_of - started).days))
    ranked.sort(key=lambda a: (-a["days"], -a["versions"], a["id"]))
    for n, ad in enumerate(ranked, 1):
        ad["rank"] = n
    top = ranked[:TOP]
    if len(ranked) < TOP:
        c.warn("library_ads", "only %d active ad(s); the top %d needs more, so say so in the answer" % (len(ranked), TOP))
    for ad in top:
        if ad["days"] < MIN_DAYS:
            c.warn("rank %d" % ad["rank"], "%s has run %d days; too new to say it sells, so say that rather than call it a winner"
                   % (ad["id"], ad["days"]))
    return ranked, c


def print_rank(ranked, c, out=None):
    out = out or sys.stdout
    out.write("Rank  Days  Versions  Started     Format    Library ID\n")
    for ad in ranked:
        out.write("%-5s %-5d %-9d %-11s %-9s %s%s\n" % (
            ad["rank"], ad["days"], ad["versions"], ad["started"], norm(ad.get("format")) or "-", ad["id"],
            "   <- top %d" % TOP if ad["rank"] <= TOP else ""))


# --------------------------------------------------------------------------------------- build

def check(draft):
    """All checks for the build step. Returns (checker, ranked, plan)."""
    ranked, c = rank(draft)
    by_id = {a["id"]: a for a in ranked}
    top_ids = [a["id"] for a in ranked[:TOP]]
    comp = draft.get("competitor") or {}
    comp_name = norm(comp.get("name"))
    comp_words = words(comp_name)
    comp_domains = {domain(a.get("landing")) for a in ranked if domain(a.get("landing"))}
    if domain(comp.get("website")):
        comp_domains.add(domain(comp.get("website")))

    # Why each top ad sells.
    analysis = draft.get("analysis") or {}
    for ad_id in top_ids:
        why = analysis.get(ad_id)
        where = "analysis[%s]" % ad_id
        if not isinstance(why, dict):
            c.error(where, "explain why this top ad sells: offer, angle, first_line, format")
            continue
        for key in ("offer", "angle", "first_line", "format"):
            if not norm(why.get(key)):
                c.error(where, "%s is empty" % key)
        for key, value in why.items():
            m = RESULT_CLAIMS.search(norm(value))
            if m:
                c.error("%s.%s" % (where, key), "claims %r, which the Ad Library doesn't show for ordinary ads; "
                        "say what the ad does, and that it has run %d days" % (m.group(0), by_id[ad_id]["days"]))

    biz = draft.get("business") or {}
    site = norm(biz.get("url"))
    site_domain = domain(site)
    if not site.startswith(("http://", "https://")):
        c.error("business.url", "the user's website must start with https://")
    if not norm(biz.get("name")):
        c.error("business.name", "the user's business name is missing")
    if site_domain and site_domain in comp_domains:
        c.error("business.url", "%s is the competitor's website, not the user's" % site_domain)

    camp = draft.get("campaign") or {}
    objective = OBJECTIVES.get(norm(camp.get("objective")).lower())
    if not objective:
        c.error("campaign.objective", "use sales, leads or traffic (or another Meta objective)")
    budget = camp.get("daily_budget")
    if not isinstance(budget, (int, float)) or budget <= 0:
        c.error("campaign.daily_budget", "the user picks a daily budget; ask for it and write the number")
        budget = 0
    countries = camp.get("countries") or []
    if not countries:
        c.error("campaign.countries", "list the countries to show the ads in (ISO codes such as US, GB, DK)")
    for code in countries:
        if not re.fullmatch(r"[A-Z]{2}", norm(code)):
            c.error("campaign.countries", "%r is not a two-letter country code" % code)
    currency = norm(camp.get("currency")) or "USD"

    mine = draft.get("my_ads")
    if not isinstance(mine, list) or not mine:
        c.error("my_ads", "write the user's own version of each top ad")
        mine = []
    covered = set()
    for i, ad in enumerate(mine):
        where = "my_ads[%d]" % i
        src = norm(ad.get("based_on"))
        if src not in by_id:
            c.error(where, "based_on %r is not a library ID from library_ads" % src)
            continue
        if src not in top_ids:
            c.warn(where, "based on %s, which is not in the top %d" % (src, TOP))
        covered.add(src)
        theirs = by_id[src]
        for field in ("primary_text", "headline"):
            if not norm(ad.get(field)):
                c.error(where, "%s is empty" % field)
        for field, limit in SOFT.items():
            text = norm(ad.get(field))
            if text and len(text) > limit:
                c.warn(where, "%s is %d characters; feeds cut it near %d, so put the point first"
                       % (field, len(text), limit))
        for field in ("primary_text", "headline", "description"):
            text = norm(ad.get(field))
            if not text:
                continue
            for their_field in ("primary_text", "headline", "description"):
                run = shared_run(text, theirs.get(their_field))
                if run:
                    c.error("%s.%s" % (where, field), "copies the competitor's words (%r); write it in the user's "
                            "own words about the user's own product" % run)
                    break
            if comp_words and len(comp_words) <= 4:
                tw = words(text)
                n = len(comp_words)
                if any(tw[k:k + n] == comp_words for k in range(len(tw) - n + 1)):
                    c.error("%s.%s" % (where, field), "names the competitor (%s); leave their brand out" % comp_name)
        link = norm(ad.get("link"))
        if not link.startswith(("http://", "https://")):
            c.error(where, "link must be a page on the user's website (https://...)")
        elif site_domain and domain(link) != site_domain and not domain(link).endswith("." + site_domain):
            c.error(where, "link goes to %s, not the user's website %s" % (domain(link), site_domain))
        if code := cta_code(ad.get("cta")):
            if code not in CTAS:
                c.error(where, "call to action %r isn't one Meta offers; use e.g. Shop now, Learn more, Sign up, Book now"
                        % norm(ad.get("cta")))
        else:
            c.error(where, "call to action is empty")
        if not norm(ad.get("creative")):
            c.error(where, "say which of the user's own photos or videos to use (never the competitor's)")
        elif re.search(r"\b(their|competitor'?s?)\b.*\b(image|photo|video|creative|picture)", norm(ad.get("creative")), re.I):
            c.error(where, "the creative must be the user's own, not the competitor's")
    for ad_id in top_ids:
        if ad_id not in covered:
            c.error("my_ads", "no version of top ad %s yet" % ad_id)

    plan = {
        "status": "PAUSED",
        "note": "Everything is created paused. Turning anything on is a separate spend change the user approves.",
        "campaign": {"name": norm(camp.get("name")) or "%s | Competitor ads" % norm(biz.get("name")),
                     "objective": objective, "status": "PAUSED"},
        "ad_set": {"name": norm(camp.get("ad_set_name")) or "Broad | %s" % ", ".join(countries),
                   "daily_budget": round(float(budget), 2), "currency": currency,
                   "countries": countries, "status": "PAUSED"},
        "ads": [{"name": norm(a.get("name")) or "Version of %s" % norm(a.get("based_on")),
                 "based_on": norm(a.get("based_on")), "primary_text": norm(a.get("primary_text")),
                 "headline": norm(a.get("headline")), "description": norm(a.get("description")),
                 "cta": cta_code(a.get("cta")), "link": norm(a.get("link")), "creative": norm(a.get("creative")),
                 "status": "PAUSED"} for a in mine],
    }
    return c, ranked, plan


def write_brief(draft, ranked, plan):
    comp = draft.get("competitor") or {}
    biz = draft.get("business") or {}
    analysis = draft.get("analysis") or {}
    top = ranked[:TOP]
    out = []
    out.append("# Your versions of %s's longest-running ads" % norm(comp.get("name")))
    out.append("")
    src = norm(comp.get("library_url"))
    out.append("Read from Meta's Ad Library%s on %s: %d active ads. Ranked by how long each has run, because the "
               "library shows no spend or sales for ordinary ads. An ad a business keeps paying for month after "
               "month is a strong hint that it sells; it is not proof." % (
                   " (" + src + ")" if src else "", norm(draft.get("as_of")) or dt.date.today().isoformat(), len(ranked)))
    out.append("")
    out.append("## Their top %d" % len(top))
    out.append("")
    out.append("| Rank | Started | Days running | Versions | Format | Library ID |")
    out.append("| --- | --- | --- | --- | --- | --- |")
    for a in top:
        out.append("| %d | %s | %d | %d | %s | %s |" % (a["rank"], a["started"], a["days"], a["versions"],
                                                     norm(a.get("format")) or "-", a["id"]))
    out.append("")
    for a in top:
        why = analysis.get(a["id"]) or {}
        out.append("**%d. %s** (running %d days%s)" % (
            a["rank"], a["id"], a["days"], ", %d versions" % a["versions"] if a["versions"] > 1 else ""))
        for key, label in (("offer", "Offer"), ("angle", "Angle"), ("first_line", "First line"), ("format", "Format")):
            if norm(why.get(key)):
                out.append("- %s: %s" % (label, norm(why.get(key))))
        out.append("")
    out.append("## Your versions, for %s" % norm(biz.get("name")))
    out.append("")
    for n, ad in enumerate(plan["ads"], 1):
        out.append("### %d. %s" % (n, ad["name"]))
        out.append("")
        out.append("- Based on: %s" % ad["based_on"])
        out.append("- Primary text: %s" % ad["primary_text"])
        out.append("- Headline: %s" % ad["headline"])
        if ad["description"]:
            out.append("- Description: %s" % ad["description"])
        out.append("- Call to action: %s" % ad["cta"].replace("_", " ").capitalize())
        out.append("- Link: %s" % ad["link"])
        out.append("- Creative: %s" % ad["creative"])
        out.append("")
    camp, aset = plan["campaign"], plan["ad_set"]
    out.append("## Build it in Meta Ads Manager")
    out.append("")
    out.append("1. Create a campaign: **%s**, objective %s." % (camp["name"], camp["objective"].replace("OUTCOME_", "").title()))
    out.append("2. One ad set: **%s**, %s %.2f a day, in %s. Leave the audience broad and the placements on "
               "Advantage+." % (aset["name"], aset["currency"], aset["daily_budget"], ", ".join(aset["countries"])))
    out.append("3. One ad per version above, with your own photo or video. Keep everything off until you have checked it.")
    out.append("4. Check your Meta pixel or conversions setup before turning on a sales campaign.")
    out.append("")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=["rank", "build"])
    ap.add_argument("draft")
    ap.add_argument("--brief", help="write the brief (Markdown) here")
    ap.add_argument("--plan", help="write the build plan (JSON) here")
    args = ap.parse_args(argv)
    try:
        with open(args.draft, encoding="utf-8") as f:
            draft = json.load(f)
        if args.command == "rank":
            ranked, c = rank(draft)
            plan = None
        else:
            c, ranked, plan = check(draft)
    except (OSError, ValueError, DraftError) as e:
        print("Error: %s" % e, file=sys.stderr)
        return 1
    if args.command == "rank" and ranked:
        print_rank(ranked, c)
    for w in c.warnings:
        print("warning: " + w)
    for e in c.errors:
        print("error: " + e)
    if c.errors:
        print("%d error(s). Fix them and run again." % len(c.errors))
        return 1
    if args.command == "rank":
        print("Ranking done. Explain the top %d, then write the user's versions." % min(TOP, len(ranked)))
        return 0
    if args.brief:
        with open(args.brief, "w", encoding="utf-8") as f:
            f.write(write_brief(draft, ranked, plan))
    if args.plan:
        with open(args.plan, "w", encoding="utf-8") as f:
            json.dump(plan, f, indent=2, ensure_ascii=False)
            f.write("\n")
    print("Draft passes: %d ads, all paused." % len(plan["ads"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
