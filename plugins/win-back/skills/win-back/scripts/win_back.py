#!/usr/bin/env python3
"""Win-back: the counting and checks behind the win-back skill.

The model reads the site's Google Analytics (through AdCtrl, or from an export the user pastes) and
writes it down as JSON (schema in SKILL.md). This script does the parts that go wrong by hand:

  find   picks the page where people look at prices or packages and leave: the price page with the
         most people who opened it and didn't get in touch, with the numbers that back it.

      python3 win_back.py find draft.json

  build  checks the Meta website audience (a URL-contains rule on the user's own site, 1-180 days,
         filling from today), the ad (the user's own words and photo, a real Meta call to action,
         nothing that tells people they were watched) and the campaign aimed only at that audience,
         then writes a brief in Markdown and a build plan with everything paused.

      python3 win_back.py build draft.json --brief brief.md --plan plan.json

Exit code 0 when the draft passes (warnings allowed), 1 when it has errors. Every error names the
field, so the model can fix it and run again.

What Meta does here, so nothing claims more: a website custom audience made from the Meta pixel
starts filling from the day it is created and doesn't add earlier visitors; its rule matches URLs
that contain a piece of text; people stay in it for the retention days you pick (1-180).

Standard library only, Python 3.8+. MIT licence, see ../LICENSE.
"""

import argparse
import datetime as dt
import json
import re
import sys
from urllib.parse import urlparse

RETENTION = (1, 180)
MAX_RULES = 20
# Below this many people a month, the list stays small; a warning, not a rule of Meta's.
FEW_PEOPLE = 300
SOFT = {"primary_text": 125, "headline": 40, "description": 30}
CTAS = {
    "SHOP_NOW", "LEARN_MORE", "SIGN_UP", "BOOK_NOW", "CONTACT_US", "GET_OFFER", "GET_QUOTE",
    "ORDER_NOW", "SUBSCRIBE", "APPLY_NOW", "CALL_NOW", "SEND_MESSAGE", "WHATSAPP_MESSAGE",
    "BOOK_TRAVEL", "GET_DIRECTIONS", "NO_BUTTON",
}
OBJECTIVES = {
    "leads": "OUTCOME_LEADS", "outcome_leads": "OUTCOME_LEADS",
    "traffic": "OUTCOME_TRAFFIC", "outcome_traffic": "OUTCOME_TRAFFIC",
    "sales": "OUTCOME_SALES", "outcome_sales": "OUTCOME_SALES",
    "engagement": "OUTCOME_ENGAGEMENT", "outcome_engagement": "OUTCOME_ENGAGEMENT",
    "awareness": "OUTCOME_AWARENESS", "outcome_awareness": "OUTCOME_AWARENESS",
}
# Words in a path or page title that mark a page about prices.
PRICE_WORDS = re.compile(
    r"(pric|package|rates?\b|plans?\b|cost|fees?\b|tarif|investment|quote|menu|membership|"
    r"pakke|priser|preise|prix|precios)",
    re.I,
)
# Ad text that tells someone they were tracked. Meta says ads that make assumptions about people can
# feel intrusive and should focus on the product instead; it puts people off. Say what you offer.
WATCHED = re.compile(
    r"\b(you|you've|you have|you were)\s+(just\s+|recently\s+)?(visited|viewed|looked at|checked out|"
    r"browsed|saw|left|abandoned|were (on|looking at))\b|\bwe (saw|noticed|see) (you|that you)\b|"
    r"\b(still thinking about|came back|you left)\b.*\b(our|the) (prices|packages|page|site|website)\b",
    re.I,
)


class DraftError(Exception):
    pass


def norm(text):
    return re.sub(r"\s+", " ", str(text or "").strip())


def domain(url):
    host = (urlparse(norm(url)).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def short(url):
    """The part of an address Meta's guide suggests typing in Ads Manager: the path, e.g. /packages."""
    u = urlparse(norm(url))
    return u.path.rstrip("/") or norm(url)


def cta_code(value):
    return re.sub(r"[^A-Z]+", "_", norm(value).upper()).strip("_")


def count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


class Checker:
    def __init__(self):
        self.errors = []
        self.warnings = []

    def error(self, where, msg):
        self.errors.append("%s: %s" % (where, msg))

    def warn(self, where, msg):
        self.warnings.append("%s: %s" % (where, msg))


# ------------------------------------------------------------------------------------------ find

def is_price_page(row):
    if row.get("price_page") is True:
        return True
    if row.get("price_page") is False:
        return False
    return bool(PRICE_WORDS.search(norm(row.get("path")) + " " + norm(row.get("title"))))


def find(draft, c=None):
    """Price pages ranked by people who opened them and didn't get in touch. Returns (rows, checker)."""
    c = c or Checker()
    if not isinstance(draft, dict):
        raise DraftError("The draft must be a JSON object.")
    ga = draft.get("analytics") or {}
    days = ga.get("days")
    if not isinstance(days, int) or days < 1:
        c.error("analytics.days", "say how many days the numbers cover (30 is a good default)")
    if not norm(ga.get("enquiry_event")):
        c.error("analytics.enquiry_event", "name the GA4 key event that is an enquiry (e.g. generate_lead, form_submit)")
    total = count(ga.get("enquiries"))
    if total is None:
        c.error("analytics.enquiries", "write how many enquiries (that key event) the site had in the period")
    pages = draft.get("pages")
    if not isinstance(pages, list) or not pages:
        c.error("pages", "list the site's pages with active users from GA4 (Pages and screens)")
        return [], c
    rows, seen = [], set()
    for i, p in enumerate(pages):
        where = "pages[%d]" % i
        path = norm(p.get("path"))
        if not path.startswith("/"):
            c.error(where, "path must start with / (the GA4 page path, e.g. /packages/)")
            continue
        if path.lower() in seen:
            c.error(where, "%s is listed twice" % path)
            continue
        seen.add(path.lower())
        users = count(p.get("users"))
        if users is None:
            c.error(where, "users must be a whole number (GA4 active users for this page)")
            continue
        # Enquiries from people who opened this page, when a funnel exploration gives it; else the
        # site-wide total, which makes "left" a floor: at most that many of them got in touch.
        enq = count(p.get("enquiries_after"))
        exact = enq is not None
        if not exact:
            enq = total or 0
        if enq > users and exact:
            c.error(where, "%s: more enquiries after the page (%d) than people who opened it (%d)" % (path, enq, users))
            continue
        rows.append({
            "path": path, "title": norm(p.get("title")), "users": users, "enquiries": min(enq, users),
            "left": users - min(enq, users), "exact": exact, "price_page": is_price_page(p),
        })
    price = [r for r in rows if r["price_page"]]
    price.sort(key=lambda r: (-r["left"], -r["users"], r["path"]))
    others = sorted((r for r in rows if not r["price_page"]), key=lambda r: (-r["users"], r["path"]))
    ranked = price + others
    for n, r in enumerate(ranked, 1):
        r["rank"] = n
    if not price:
        c.error("pages", "no page looks like a prices or packages page; ask the user which page shows the prices "
                "and mark it \"price_page\": true")
    else:
        top = price[0]
        if top["path"] in ("/", ""):
            c.error("pages", "the homepage can't be the page: a rule on it would match the whole site")
        per_month = top["users"] * 30.0 / days if isinstance(days, int) and days > 0 else top["users"]
        if per_month < FEW_PEOPLE:
            c.warn(top["path"], "about %d people a month open it; the list will stay small, so expect the ad to "
                   "reach few people" % round(per_month))
        if not top["exact"]:
            c.warn(top["path"], "enquiries are the site-wide total, so %d is the fewest who left; say \"at least\""
                   % top["left"])
    pick = norm(draft.get("page"))
    if pick and pick.lower() not in seen:
        c.error("page", "%s is not one of the pages listed" % pick)
    return ranked, c


def chosen(draft, ranked):
    pick = norm(draft.get("page")).lower()
    for r in ranked:
        if (pick and r["path"].lower() == pick) or (not pick and r["price_page"]):
            return r
    return None


def print_find(ranked, pick, out=None):
    out = out or sys.stdout
    out.write("Rank  Price page  Users   Enquiries  Left    Path\n")
    for r in ranked:
        out.write("%-5s %-11s %-7d %-10s %-7s %s%s\n" % (
            r["rank"], "yes" if r["price_page"] else "-", r["users"],
            str(r["enquiries"]) if r["exact"] else "<=%d" % r["enquiries"],
            str(r["left"]) if r["exact"] else ">=%d" % r["left"], r["path"],
            "   <- the page" if pick is r else ""))


# ----------------------------------------------------------------------------------------- build

def check_rule(value, site_domain, c, where):
    url = norm(value)
    u = urlparse(url)
    if u.scheme != "https":
        c.error(where, "%r must be a full https:// address on the user's site" % url)
        return None
    if u.username or u.password or u.port or u.query or u.fragment or "?" in url or "#" in url:
        c.error(where, "%r: no ?query, #fragment, port or login in the rule; use the page address only" % url)
        return None
    host = (u.hostname or "").lower()
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}", host) or re.search(
            r"(^|\.)(localhost|local|internal|test|invalid)$", host):
        c.error(where, "%r is not a public website address" % url)
        return None
    if site_domain and domain(url) != site_domain and not domain(url).endswith("." + site_domain):
        c.error(where, "%r is not on the user's website %s" % (url, site_domain))
    if u.path in ("", "/"):
        c.error(where, "%r is the homepage: \"URL contains\" would match every page on the site" % url)
    elif len(u.path.strip("/")) < 3:
        c.warn(where, "%r is very short and may match other pages too" % url)
    return url


def check(draft):
    """All checks for the build step. Returns (checker, page, plan)."""
    ranked, c = find(draft)
    page = chosen(draft, ranked)

    biz = draft.get("business") or {}
    site = norm(biz.get("url"))
    site_domain = domain(site)
    if not site.startswith("https://"):
        c.error("business.url", "the user's website must start with https://")
    if not norm(biz.get("name")):
        c.error("business.name", "the user's business name is missing")

    aud = draft.get("audience") or {}
    if aud.get("pixel_on_site") is not True:
        c.error("audience.pixel_on_site", "the Meta pixel must be on the site first; without it the list never fills. "
                "Check Events Manager (or ask the user) and set this to true once it is there")
    rules = aud.get("url_contains")
    if isinstance(rules, str):
        rules = [rules]
    if not isinstance(rules, list) or not rules:
        c.error("audience.url_contains", "give the page address the rule should match, e.g. https://site.com/packages")
        rules = []
    if len(rules) > MAX_RULES:
        c.error("audience.url_contains", "at most %d addresses in one rule" % MAX_RULES)
    clean = []
    for i, r in enumerate(rules):
        url = check_rule(r, site_domain, c, "audience.url_contains[%d]" % i)
        if url:
            if url.lower() in (x.lower() for x in clean):
                c.error("audience.url_contains[%d]" % i, "%r is listed twice" % url)
            else:
                clean.append(url)
    if page and clean and not any(page["path"].rstrip("/").lower() in urlparse(u).path.lower() for u in clean):
        c.warn("audience.url_contains", "none of the addresses contains %s, the page the numbers are about" % page["path"])
    days = aud.get("retention_days")
    if not isinstance(days, int) or isinstance(days, bool) or not RETENTION[0] <= days <= RETENTION[1]:
        c.error("audience.retention_days", "pick a whole number of days from %d to %d (30 is the usual start)" % RETENTION)
        days = 30
    if aud.get("prefill") not in (None, False):
        c.error("audience.prefill", "the audience fills from the day it is made; past visitors are not added, so leave "
                "prefill false and don't promise them")
    for key in ("exclude", "exclusions", "exclude_url", "exclude_urls"):
        if aud.get(key):
            c.error("audience.%s" % key, "this rule only includes people; it can't leave out people who booked. "
                    "Say so, and if the user builds it in Ads Manager, they can add an Exclude rule there for the thank-you page")
    name = norm(aud.get("name")) or "Win-back | %s | %dd" % (page["path"] if page else "price page", days)
    if len(name) > 128:
        c.error("audience.name", "keep the name under 128 characters")

    camp = draft.get("campaign") or {}
    objective = OBJECTIVES.get(norm(camp.get("objective")).lower())
    if not objective:
        c.error("campaign.objective", "use leads, traffic or sales (or another Meta objective)")
    budget = camp.get("daily_budget")
    if not isinstance(budget, (int, float)) or isinstance(budget, bool) or budget <= 0:
        c.error("campaign.daily_budget", "the user picks a daily budget; ask for it and write the number")
        budget = 0
    countries = camp.get("countries") or []
    if not countries:
        c.error("campaign.countries", "list the countries the customers are in (ISO codes such as US, GB, DK)")
    for code in countries:
        if not re.fullmatch(r"[A-Z]{2}", norm(code)):
            c.error("campaign.countries", "%r is not a two-letter country code" % code)
    currency = norm(camp.get("currency")) or "USD"

    ad = draft.get("ad")
    if not isinstance(ad, dict):
        c.error("ad", "write the ad: primary_text, headline, cta, link, creative")
        ad = {}
    for field in ("primary_text", "headline"):
        if not norm(ad.get(field)):
            c.error("ad.%s" % field, "is empty")
    for field, limit in SOFT.items():
        text = norm(ad.get(field))
        if text and len(text) > limit:
            c.warn("ad.%s" % field, "is %d characters; feeds cut it near %d, so put the point first" % (len(text), limit))
    for field in ("primary_text", "headline", "description"):
        m = WATCHED.search(norm(ad.get(field)))
        if m:
            c.error("ad.%s" % field, "%r tells people they were tracked, which feels intrusive (Meta asks ads to focus on "
                    "the product, not assumptions about people). Speak to what they were deciding, not what they did" % m.group(0))
    link = norm(ad.get("link"))
    if not link.startswith(("http://", "https://")):
        c.error("ad.link", "link must be a page on the user's website (https://...)")
    elif site_domain and domain(link) != site_domain and not domain(link).endswith("." + site_domain):
        c.error("ad.link", "goes to %s, not the user's website %s" % (domain(link), site_domain))
    code = cta_code(ad.get("cta"))
    if not code:
        c.error("ad.cta", "call to action is empty")
    elif code not in CTAS:
        c.error("ad.cta", "%r isn't a call to action Meta offers; use e.g. Learn more, Book now, Contact us, Get quote"
                % norm(ad.get("cta")))
    if not norm(ad.get("creative")):
        c.error("ad.creative", "say which of the user's own photos or videos to use")

    plan = {
        "status": "PAUSED",
        "note": ("The audience starts empty and fills from the day it is made; earlier visitors are not added. "
                 "Everything is created paused. Turning it on is a separate spend change the user approves."),
        "audience": {"name": name, "subtype": "WEBSITE", "source": "Meta pixel", "url_contains": clean,
                     "retention_days": days, "prefill": False},
        "campaign": {"name": norm(camp.get("name")) or "%s | Win-back" % norm(biz.get("name")),
                     "objective": objective, "status": "PAUSED"},
        "ad_set": {"name": norm(camp.get("ad_set_name")) or "Only: %s" % name,
                   "audience": name, "countries": countries, "daily_budget": round(float(budget), 2),
                   "currency": currency, "status": "PAUSED"},
        "ad": {"name": norm(ad.get("name")) or "Win-back ad", "primary_text": norm(ad.get("primary_text")),
               "headline": norm(ad.get("headline")), "description": norm(ad.get("description")),
               "cta": code, "link": link, "creative": norm(ad.get("creative")), "status": "PAUSED"},
    }
    return c, page, plan


def write_brief(draft, page, plan):
    biz = draft.get("business") or {}
    ga = draft.get("analytics") or {}
    aud, camp, aset, ad = plan["audience"], plan["campaign"], plan["ad_set"], plan["ad"]
    out = ["# Win back the people who looked at your prices: %s" % norm(biz.get("name")), ""]
    if page:
        out.append("In the last %s days, %d people opened %s. %s got in touch, so %s%d left without a word." % (
            ga.get("days"), page["users"], page["path"],
            ("%d of them" % page["enquiries"]) if page["exact"] else ("At most %d of them" % page["enquiries"]),
            "" if page["exact"] else "at least ", page["left"]))
        out.append("")
    out += [
        "## The list",
        "",
        "- A Meta website custom audience from your pixel: **%s**." % aud["name"],
        "- Everyone who opens a page whose address contains %s." % " or ".join("`%s`" % u for u in aud["url_contains"]),
        "- Each person stays on it for %d days after their last visit." % aud["retention_days"],
        "- It starts empty and fills from the day you make it. People who looked before that are not on it.",
        "- The rule only adds people. People who already booked can be on it too, so the ad has to read well for them."
        " In Ads Manager you can add an Exclude rule for your thank-you page.",
        "",
        "## The ad",
        "",
        "- Primary text: %s" % ad["primary_text"],
        "- Headline: %s" % ad["headline"],
    ]
    if ad["description"]:
        out.append("- Description: %s" % ad["description"])
    out += [
        "- Call to action: %s" % ad["cta"].replace("_", " ").capitalize(),
        "- Link: %s" % ad["link"],
        "- Creative: %s" % ad["creative"],
        "",
        "## Build it in Meta Ads Manager",
        "",
        "1. Audiences, Create audience, Custom audience, Website. Pick your pixel, choose people who visited specific"
        " web pages and type %s (Meta advises the shortest part that identifies the page, since people may load it"
        " without https or www). Retention %d days. Optional: Exclude people who visited your thank-you page."
        " Name it **%s**." % (" or ".join("`%s`" % short(u) for u in aud["url_contains"]), aud["retention_days"], aud["name"]),
        "2. Create a campaign: **%s**, objective %s." % (camp["name"], (camp["objective"] or "").replace("OUTCOME_", "").title()),
        "3. One ad set: **%s**. Audience: only %s, in %s, %s %.2f a day." % (
            aset["name"], aud["name"], ", ".join(aset["countries"]), aset["currency"], aset["daily_budget"]),
        "4. One ad with the text above and your own photo. Leave it off until you have checked it.",
        "5. Give the list a week or two to fill before you judge the ad: it only holds people who visit from today.",
        "",
    ]
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=["find", "build"])
    ap.add_argument("draft")
    ap.add_argument("--brief", help="write the brief (Markdown) here")
    ap.add_argument("--plan", help="write the build plan (JSON) here")
    args = ap.parse_args(argv)
    try:
        with open(args.draft, encoding="utf-8") as f:
            draft = json.load(f)
        if args.command == "find":
            ranked, c = find(draft)
            page, plan = chosen(draft, ranked), None
        else:
            c, page, plan = check(draft)
            ranked = None
    except (OSError, ValueError, DraftError) as e:
        print("Error: %s" % e, file=sys.stderr)
        return 1
    if ranked:
        print_find(ranked, page)
    for w in c.warnings:
        print("warning: " + w)
    for e in c.errors:
        print("error: " + e)
    if c.errors:
        print("%d error(s). Fix them and run again." % len(c.errors))
        return 1
    if args.command == "find":
        print("The page: %s (%d opened it, %s%d left). Build the audience on it." % (
            page["path"], page["users"], "" if page["exact"] else "at least ", page["left"]))
        return 0
    if args.brief:
        with open(args.brief, "w", encoding="utf-8") as f:
            f.write(write_brief(draft, page, plan))
    if args.plan:
        with open(args.plan, "w", encoding="utf-8") as f:
            json.dump(plan, f, indent=2, ensure_ascii=False)
            f.write("\n")
    print("Draft passes: one audience, one campaign, one ad, all paused.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
