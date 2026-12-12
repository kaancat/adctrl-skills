#!/usr/bin/env python3
"""Sales drop: the counting and checks behind the sales-drop skill.

The model reads Google Analytics, Google Ads and the Google Ads change history (through AdCtrl, or
from exports and screenshots the user pastes) and writes them down as JSON (schema in SKILL.md).
This script does the parts that go wrong by hand:

  find   compares two equal periods of GA4 Traffic acquisition by channel and says where the
         missing orders went: the channel that lost them and, when it is Google Ads, the campaign
         that lost its conversions.

      python3 sales_drop.py find draft.json

  build  adds the change history for those days, puts budget edits on that campaign first, checks
         that every claim about who changed what rests on something that shows it, checks the fix,
         and writes a brief in Markdown and a plan for the fix (a preview, nothing applied).

      python3 sales_drop.py build draft.json --brief brief.md --plan plan.json

Exit code 0 when the draft passes (warnings allowed), 1 when it has errors. Every error names the
field, so the model can fix it and run again.

What the sources show, so nothing claims more:
- Google Ads Change history (in Google Ads: Campaigns, Change history) shows who made each change and
  the amounts of previous budgets, for the past 2 years.
- AdCtrl's change-history read (the Google Ads API ChangeEvent, last 30 days) gives the time, the kind
  of thing changed, the operation, the changed field names and where the edit came from (the client,
  such as the Google Ads mobile app). It does not give who made it or the old and new amounts.
- A daily budget is an average: Google can spend up to two times it on a day and up to 30.4 times it
  in a month. "Limited by budget" means the budget is lower than the campaign needs to show for all
  the searches it could, so Google shows the ads less often.

Standard library only, Python 3.8+. MIT licence, see ../LICENSE.
"""

import argparse
import datetime as dt
import json
import re
import sys

# Share of the net drop one channel must explain before the brief says the orders went missing there.
ONE_PLACE = 2 / 3
# Below this share no single channel explains the drop: look at the site, checkout or tracking first.
SPREAD = 0.5
# AdCtrl reads ChangeEvent, which the Google Ads API keeps for 30 days. The Change history page keeps 2 years.
API_DAYS = 30
# A fix more than this many times the budget before the edit is a new spending decision, not "putting it back".
FIX_ABOVE = 1.5
GOOGLE = re.compile(r"(paid search|cpc|google ads|adwords|paid shopping|cross-network|paid video|\bppc\b|\bsem\b)", re.I)
META = re.compile(r"(paid social|facebook ads|meta ads|instagram ads)", re.I)
CLIENTS = {
    "GOOGLE_ADS_WEB_CLIENT": "the Google Ads website",
    "GOOGLE_ADS_MOBILE_APP": "the Google Ads mobile app",
    "GOOGLE_ADS_EDITOR": "Google Ads Editor",
    "GOOGLE_ADS_API": "a tool using the Google Ads API",
    "GOOGLE_ADS_AUTOMATED_RULE": "an automated rule",
    "GOOGLE_ADS_SCRIPTS": "a Google Ads script",
    "GOOGLE_ADS_BULK_UPLOAD": "a bulk upload",
    "GOOGLE_ADS_RECOMMENDATIONS": "an applied Google recommendation",
    "GOOGLE_ADS_RECOMMENDATIONS_SUBSCRIPTION": "auto-applied Google recommendations",
    "SEARCH_ADS_360_SYNC": "Search Ads 360",
    "SEARCH_ADS_360_POST": "Search Ads 360",
    "INTERNAL_TOOL": "a Google tool",
    "OTHER": "another source",
}
# Fields AdCtrl's change history never returns. Reading them off the Change history page is fine:
# put them under "from_page" so the brief says where they came from.
NOT_FROM_API = ("user", "user_email", "email", "old_value", "new_value", "old", "new", "before", "after",
                "old_resource", "new_resource")
STATUS_FIELDS = re.compile(r"(status|bidding|target_cpa|target_roas|maximize|manual_cpc|end_date|start_date)", re.I)


class DraftError(Exception):
    pass


class Checker:
    def __init__(self):
        self.errors = []
        self.warnings = []

    def error(self, where, msg):
        self.errors.append("%s: %s" % (where, msg))

    def warn(self, where, msg):
        self.warnings.append("%s: %s" % (where, msg))


def norm(text):
    return re.sub(r"\s+", " ", str(text if text is not None else "").strip())


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def day(value):
    try:
        return dt.date.fromisoformat(norm(value))
    except ValueError:
        return None


def when(value):
    """A change history time: 'YYYY-MM-DD HH:MM[:SS[.ffffff]]' in the account's time zone."""
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[ T]([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d)(?:\.\d{1,6})?)?", norm(value))
    if not m:
        return None
    d = day(m.group(1))
    if not d:
        return None
    return dt.datetime(d.year, d.month, d.day, int(m.group(2)), int(m.group(3)), int(m.group(4) or 0))


def say_day(d):
    return "%s %d %s" % (d.strftime("%a"), d.day, d.strftime("%b"))


def say_time(t):
    hour = t.hour % 12 or 12
    return "%s, %d:%02d %s" % (say_day(t.date()), hour, t.minute, "AM" if t.hour < 12 else "PM")


def money(value, currency):
    v = float(value)
    text = ("%d" % v) if v == int(v) else ("%.2f" % v)
    return ("$" + text) if currency == "USD" else ("%s %s" % (text, currency))


def is_google(channel):
    return bool(GOOGLE.search(channel))


# ------------------------------------------------------------------------------------------ find

def periods(draft, c):
    p = draft.get("periods") or {}
    out = {}
    for name in ("before", "after"):
        span = p.get(name) or {}
        start, end = day(span.get("start")), day(span.get("end"))
        if not start or not end:
            c.error("periods.%s" % name, "give start and end as YYYY-MM-DD")
            continue
        if end < start:
            c.error("periods.%s" % name, "end is before start")
            continue
        out[name] = (start, end)
    if len(out) < 2:
        return None
    (b0, b1), (a0, a1) = out["before"], out["after"]
    days = (a1 - a0).days + 1
    if (b1 - b0).days + 1 != days:
        c.error("periods", "the two periods must be the same length (%d and %d days)" % ((b1 - b0).days + 1, days))
    if b1 >= a0:
        c.error("periods", "the before period must end before the after period starts")
    elif (a0 - b1).days > 1:
        c.warn("periods", "there is a gap between the two periods; compare the week before with the week right before it")
    if days % 7:
        c.warn("periods", "%d days: compare whole weeks so both periods have the same weekdays" % days)
    as_of = day(draft.get("as_of"))
    if not as_of:
        c.error("as_of", "write today's date as YYYY-MM-DD")
    elif a1 >= as_of:
        c.warn("periods.after", "it includes today, which isn't over; end it yesterday")
    return {"before": out["before"], "after": out["after"], "days": days, "as_of": as_of}


def find(draft, c=None):
    """Where the missing orders went. Returns (result, checker)."""
    c = c or Checker()
    if not isinstance(draft, dict):
        raise DraftError("The draft must be a JSON object.")
    span = periods(draft, c)
    ga = draft.get("analytics") or {}
    metric = norm(ga.get("metric")) or "purchases"
    rows, seen = [], set()
    channels = ga.get("channels")
    if not isinstance(channels, list) or not channels:
        c.error("analytics.channels", "list each channel from GA4 Traffic acquisition with its orders in both periods")
        channels = []
    for i, ch in enumerate(channels):
        where = "analytics.channels[%d]" % i
        name = norm((ch or {}).get("channel"))
        if not name:
            c.error(where, "channel name is missing (e.g. Paid Search, Organic Search, Organic Social)")
            continue
        if name.lower() in seen:
            c.error(where, "%s is listed twice" % name)
            continue
        seen.add(name.lower())
        before, after = number(ch.get("before")), number(ch.get("after"))
        if before is None or after is None:
            c.error(where, "%s: before and after must be counts of %s (0 or more)" % (name, metric))
            continue
        rows.append({"channel": name, "before": before, "after": after, "change": after - before,
                     "google": is_google(name), "meta": bool(META.search(name))})
    total_before = sum(r["before"] for r in rows)
    total_after = sum(r["after"] for r in rows)
    drop = total_before - total_after
    lost = sorted((r for r in rows if r["change"] < 0), key=lambda r: (r["change"], r["channel"]))
    result = {"metric": metric, "span": span, "channels": rows, "before": total_before, "after": total_after,
              "drop": drop, "where": None, "share": 0.0, "verdict": "no-drop", "campaign": None, "campaigns": []}
    if rows and drop <= 0:
        c.warn("analytics", "%s didn't drop (%s before, %s after); there is no drop to explain" % (metric, total_before, total_after))
        return result, c
    if not lost:
        return result, c
    top = lost[0]
    share = min(1.0, -top["change"] / float(drop)) if drop > 0 else 0.0
    result.update(where=top, share=share)
    if share >= ONE_PLACE:
        result["verdict"] = "google-ads" if top["google"] else ("meta" if top["meta"] else "one-channel")
    elif share < SPREAD:
        result["verdict"] = "spread"
        c.warn("analytics", "no channel explains most of the drop (the biggest, %s, is %d%%); when every channel falls "
               "together, check the site, the checkout and the tracking before the ads" % (top["channel"], round(share * 100)))
    else:
        result["verdict"] = "google-ads" if top["google"] else "mixed"
    if result["verdict"] == "meta":
        c.warn(top["channel"], "the orders went missing in Meta ads; this skill's change-history step is for Google Ads")

    camps = ((draft.get("google_ads") or {}).get("campaigns")) or []
    names = set()
    for i, camp in enumerate(camps):
        where = "google_ads.campaigns[%d]" % i
        name = norm((camp or {}).get("name"))
        if not name:
            c.error(where, "campaign name is missing")
            continue
        if name.lower() in names:
            c.error(where, "%s is listed twice" % name)
            continue
        names.add(name.lower())
        b, a = camp.get("before") or {}, camp.get("after") or {}
        cb, ca = number(b.get("conversions")), number(a.get("conversions"))
        if cb is None or ca is None:
            c.error(where, "%s: before.conversions and after.conversions must be numbers" % name)
            continue
        row = {"name": name, "before": cb, "after": ca, "change": ca - cb,
               "cost_before": number(b.get("cost")), "cost_after": number(a.get("cost")),
               "daily_budget": number(camp.get("daily_budget")),
               "reasons": [norm(r) for r in (camp.get("status_reasons") or []) if norm(r)],
               "budget_lost_is": number(camp.get("budget_lost_is"))}
        if row["budget_lost_is"] is not None and row["budget_lost_is"] > 1:
            c.error(where, "budget_lost_is is a share from 0 to 1 (0.84 for 84%)")
        result["campaigns"].append(row)
    result["campaigns"].sort(key=lambda r: (r["change"], r["name"]))
    if result["verdict"] in ("google-ads", "mixed") and top["google"]:
        if not result["campaigns"]:
            c.error("google_ads.campaigns", "the drop is in Google Ads: list its campaigns with conversions in both periods")
        elif result["campaigns"][0]["change"] >= 0:
            c.warn("google_ads.campaigns", "no campaign lost conversions in Google Ads' own numbers; Google Ads counts "
                   "them by click date with its own attribution, so check the date range and the conversion action")
        else:
            result["campaign"] = result["campaigns"][0]
    return result, c


def print_find(r, out=None):
    out = out or sys.stdout
    out.write("Channel                        Before  After   Change\n")
    for row in sorted(r["channels"], key=lambda x: (x["change"], x["channel"])):
        out.write("%-30s %-7s %-7s %+d%s\n" % (row["channel"][:30], row["before"], row["after"], row["change"],
                                            "   <- lost the most" if row is r["where"] else ""))
    out.write("Total                          %-7s %-7s %+d\n" % (r["before"], r["after"], -r["drop"]))
    if r["campaigns"]:
        out.write("\nCampaign                       Before  After   Change\n")
        for row in r["campaigns"]:
            out.write("%-30s %-7s %-7s %+g%s\n" % (row["name"][:30], row["before"], row["after"], row["change"],
                                                "   <- the campaign" if row is r["campaign"] else ""))


def headline(r):
    if r["drop"] <= 0 or not r["where"]:
        return "%s didn't drop: %s before, %s after." % (r["metric"].capitalize(), r["before"], r["after"])
    top, lost = r["where"], -r["where"]["change"]
    if lost >= r["drop"]:
        lead = "All %s missing %s came from %s." % (r["drop"], r["metric"], top["channel"])
    else:
        lead = "%s lost %s of the %s missing %s." % (top["channel"], lost, r["drop"], r["metric"])
    flat = [x["channel"] for x in r["channels"] if x["change"] >= 0 and x is not top]
    if flat and r["verdict"] in ("google-ads", "meta", "one-channel"):
        lead += " %s held steady." % join(flat[:3])
    return lead


def join(items):
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


# ----------------------------------------------------------------------------------------- build

def changes(draft, r, c):
    span = r["span"]
    out = []
    items = draft.get("changes")
    if items is None:
        items = []
    if not isinstance(items, list):
        c.error("changes", "list the change history rows (time, campaign, resource_type, operation, changed_fields)")
        return out
    for i, ch in enumerate(items):
        where = "changes[%d]" % i
        if not isinstance(ch, dict):
            c.error(where, "each change is an object")
            continue
        bad = [k for k in NOT_FROM_API if k in ch]
        if bad:
            c.error(where, "%s: AdCtrl's change history doesn't return who made a change or the old and new amounts. "
                    "If you read them on the Google Ads Change history page, put them under \"from_page\" "
                    "(user, before, after); otherwise leave them out" % ", ".join(bad))
        t = when(ch.get("time"))
        if not t:
            c.error(where, "time must be 'YYYY-MM-DD HH:MM:SS' in the account's time zone")
            continue
        kind = norm(ch.get("resource_type")).upper()
        if not re.fullmatch(r"[A-Z][A-Z_]*", kind):
            c.error(where, "resource_type is the kind of thing changed, e.g. CAMPAIGN_BUDGET, CAMPAIGN, AD_GROUP_AD")
            continue
        fields = ch.get("changed_fields") or []
        if isinstance(fields, str):
            fields = [f for f in re.split(r"[,\s]+", fields) if f]
        client = norm(ch.get("client_type")).upper() or None
        if client and client not in CLIENTS:
            c.warn(where, "client_type %s isn't one Google Ads uses; it is shown as written" % client)
        page = ch.get("from_page") or {}
        if not isinstance(page, dict):
            c.error(where + ".from_page", "from_page holds what the Change history page shows: user, before, after")
            page = {}
        pb, pa = page.get("before"), page.get("after")
        if (pb is not None and number(pb) is None) or (pa is not None and number(pa) is None):
            c.error(where + ".from_page", "before and after are amounts (numbers), e.g. 60 and 6")
            pb = pa = None
        row = {"time": t, "campaign": norm(ch.get("campaign")), "type": kind,
               "operation": norm(ch.get("operation")).upper() or "UPDATE", "fields": [norm(f) for f in fields],
               "client": client, "user": norm(page.get("user")) or None, "old": pb, "new": pa}
        row["budget"] = kind == "CAMPAIGN_BUDGET" or any("amount" in f.lower() or "budget" in f.lower() for f in row["fields"])
        row["status"] = not row["budget"] and kind == "CAMPAIGN" and any(STATUS_FIELDS.search(f) for f in row["fields"])
        if span and not (span["before"][0] <= t.date() <= span["after"][1]):
            c.warn(where, "%s is outside the two periods; it can't explain this drop" % say_time(t))
            row["outside"] = True
        out.append(row)
    if span and span["as_of"] and (span["as_of"] - span["before"][0]).days >= API_DAYS:
        c.warn("changes", "the periods start more than %d days ago: AdCtrl's change history (the Google Ads API) only "
               "goes back %d days, so read older edits on the Change history page, which keeps 2 years" % (API_DAYS, API_DAYS))
    return out


def suspects(rows, campaign):
    """Edits on the campaign in the window: budget first, then status and bidding, then the rest; newest first."""
    name = campaign["name"].lower() if campaign else None
    mine = [x for x in rows if not x.get("outside") and (not name or x["campaign"].lower() == name)]
    rank = lambda x: (0 if x["budget"] else 1 if x["status"] else 2, -x["time"].timestamp())
    return sorted(mine, key=rank)


def check(draft):
    """All checks for the build step. Returns (checker, result, edits, plan)."""
    r, c = find(draft)
    rows = changes(draft, r, c)
    camp = r["campaign"]
    edits = suspects(rows, camp) if camp else []
    biz = draft.get("business") or {}
    if not norm(biz.get("name")):
        c.error("business.name", "the user's business name is missing")
    currency = norm(biz.get("currency")).upper() or "USD"
    if r["verdict"] in ("google-ads", "mixed") and camp:
        if draft.get("changes") is None:
            c.error("changes", "read the change history for %s to %s (with AdCtrl, or on the Change history page) and "
                    "list what changed on %s; write [] if nothing did" % (
                        r["span"]["before"][0], r["span"]["after"][1], camp["name"]))
        elif not edits:
            c.warn("changes", "nothing changed on %s in these days; look at tracking, disapproved ads, bids and "
                   "competitors next" % camp["name"])
    edit = edits[0] if edits else None
    if edit and edit["budget"] and edit["old"] is None:
        c.warn("changes", "the budget edit at %s: read its old and new amount (and who made it) on the Google Ads "
               "Change history page before you say them" % say_time(edit["time"]))

    plan = None
    fix = draft.get("fix")
    if fix is not None:
        if not isinstance(fix, dict):
            c.error("fix", "fix is an object: campaign, daily_budget")
            fix = {}
        name = norm(fix.get("campaign"))
        amount = number(fix.get("daily_budget"))
        if not camp:
            c.error("fix", "there is no Google Ads campaign that lost the orders, so there is no budget to put back")
        elif name.lower() != camp["name"].lower():
            c.error("fix.campaign", "%r isn't the campaign that lost the orders (%s)" % (name, camp["name"]))
        if amount is None or amount <= 0:
            c.error("fix.daily_budget", "write the daily budget to set, a number above 0")
        elif camp:
            old = edit["old"] if edit and edit["budget"] else None
            spent = (camp["cost_before"] / float(r["span"]["days"])) if camp["cost_before"] is not None and r["span"] else None
            if old is not None and amount > old * FIX_ABOVE:
                c.warn("fix.daily_budget", "%s is more than the %s it was before the edit; that is a new spending "
                       "decision, not putting it back, so say so" % (money(amount, currency), money(old, currency)))
            if old is None and spent is None:
                c.warn("fix.daily_budget", "no old amount and no cost before the drop to check it against; read the old "
                       "budget on the Change history page")
            if camp["daily_budget"] is not None and abs(amount - camp["daily_budget"]) < 0.005:
                c.error("fix.daily_budget", "that is the budget it has now; the fix has to change it")
            plan = {
                "status": "PREVIEW",
                "note": ("Nothing changes until the user approves it in the chat. A daily budget is an average: Google "
                         "can spend up to two times it on a day and up to 30.4 times it in a month."),
                "change": {"type": "campaign_budget", "campaign": camp["name"], "currency": currency,
                           "from": camp["daily_budget"], "to": amount},
                "check_next_day": [
                    "The campaign's status no longer says Limited by budget.",
                    "Its cost is close to the daily budget, and impressions show up through the day (segment by hour of day).",
                    "Orders from %s in Google Analytics come back over the next days." % (r["where"]["channel"] if r["where"] else "the channel"),
                ],
            }
    if camp:
        reasons = " ".join(camp["reasons"]).lower()
        limited = "limited by budget" in reasons
        spent = (camp["cost_before"] / float(r["span"]["days"])) if camp["cost_before"] is not None and r["span"] else None
        camp["limited"] = limited
        camp["spent_a_day"] = spent
        camp["starved"] = bool(camp["daily_budget"] is not None and spent and camp["daily_budget"] < spent / 2)
    return c, r, edits, plan


def describe(edit, currency):
    what = {
        "CAMPAIGN_BUDGET": "the daily budget", "CAMPAIGN": "the campaign", "AD_GROUP": "an ad group",
        "AD_GROUP_AD": "an ad", "AD_GROUP_CRITERION": "a keyword or targeting", "CAMPAIGN_CRITERION": "the campaign's targeting",
        "AD": "an ad", "ASSET": "an asset", "AD_GROUP_BID_MODIFIER": "a bid adjustment",
    }.get(edit["type"], edit["type"].replace("_", " ").lower())
    verb = {"CREATE": "added", "REMOVE": "removed"}.get(edit["operation"], "changed")
    text = "%s: %s %s" % (say_time(edit["time"]), what, verb)
    if edit["fields"] and edit["type"] != "CAMPAIGN_BUDGET":
        text += " (%s)" % ", ".join(edit["fields"][:4])
    if edit["old"] is not None and edit["new"] is not None:
        text += ", %s to %s" % (money(edit["old"], currency), money(edit["new"], currency))
    if edit["client"]:
        text += ", from %s" % CLIENTS.get(edit["client"], edit["client"])
    if edit["user"]:
        text += ", by %s" % edit["user"]
    return text + "."


def write_brief(draft, r, edits, plan):
    biz = draft.get("business") or {}
    currency = norm(biz.get("currency")).upper() or "USD"
    span = r["span"]
    out = ["# Why sales dropped: %s" % norm(biz.get("name")), ""]
    if span:
        (b0, b1), (a0, a1) = span["before"], span["after"]
        out.append("%s to %s: %s %s, %s fewer than %s to %s (%s)." % (
            say_day(a0), say_day(a1), r["after"], r["metric"], r["drop"], say_day(b0), say_day(b1), r["before"]))
        out.append("")
    out += ["## Where they went", "", headline(r), "", "| Channel | Before | After | Change |", "| --- | --- | --- | --- |"]
    for row in sorted(r["channels"], key=lambda x: (x["change"], x["channel"])):
        out.append("| %s | %s | %s | %+d |" % (row["channel"], row["before"], row["after"], row["change"]))
    out.append("")
    if r["verdict"] == "spread":
        out += ["Every channel fell together, so the ads are unlikely to be the cause. Check the site, the checkout "
                "and the tracking first: place a test order and see whether it reaches Google Analytics.", ""]
    camp = r["campaign"]
    if camp:
        out += ["## The campaign", "",
                "In Google Ads, **%s** went from %g conversions to %g." % (camp["name"], camp["before"], camp["after"])]
        facts = []
        if camp.get("spent_a_day") and camp["daily_budget"] is not None:
            facts.append("It spent about %s a day before; its daily budget is now %s." % (
                money(round(camp["spent_a_day"], 2), currency), money(camp["daily_budget"], currency)))
        if camp.get("limited"):
            facts.append("Its status says Limited by budget, so Google shows its ads less often than it could.")
        if camp["budget_lost_is"] is not None:
            facts.append("Search impression share lost to budget: %d%%." % round(camp["budget_lost_is"] * 100))
        out += [" ".join(facts), ""] if facts else [""]
        out += ["## What changed", ""]
        if edits:
            for e in edits:
                out.append("- %s" % describe(e, currency))
            first = edits[0]
            out.append("")
            if first["user"] is None or first["old"] is None:
                out.append("To see who made it and the amounts before and after, open Google Ads, Campaigns, Change "
                           "history, and filter to budget changes on these days. AdCtrl's change history shows the "
                           "time, what changed and where from, but not who or the amounts.")
                out.append("")
        else:
            out += ["Nothing changed on this campaign in these days. Look at tracking, disapproved ads, bids and "
                    "competitors next.", ""]
    if plan:
        ch = plan["change"]
        out += ["## The fix", "",
                "Set the daily budget of **%s** to %s%s." % (
                    ch["campaign"], money(ch["to"], currency),
                    (" (it is %s now)" % money(ch["from"], currency)) if ch["from"] is not None else ""),
                "",
                "A daily budget is an average: Google can spend up to two times it on a day, and no more than 30.4 "
                "times it in a month. Nothing changes until you approve it.", "",
                "## Check the next day", ""]
        out += ["- %s" % x for x in plan["check_next_day"]]
        out.append("")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=["find", "build"])
    ap.add_argument("draft")
    ap.add_argument("--brief", help="write the brief (Markdown) here")
    ap.add_argument("--plan", help="write the fix plan (JSON) here")
    args = ap.parse_args(argv)
    try:
        with open(args.draft, encoding="utf-8") as f:
            draft = json.load(f)
        if args.command == "find":
            r, c = find(draft)
            edits = plan = None
        else:
            c, r, edits, plan = check(draft)
    except (OSError, ValueError, DraftError) as e:
        print("Error: %s" % e, file=sys.stderr)
        return 1
    if r["channels"]:
        print_find(r)
    for w in c.warnings:
        print("warning: " + w)
    for e in c.errors:
        print("error: " + e)
    if c.errors:
        print("%d error(s). Fix them and run again." % len(c.errors))
        return 1
    print(headline(r))
    if args.command == "find":
        if r["campaign"]:
            print("The campaign: %s. Read its change history for these days next." % r["campaign"]["name"])
        return 0
    if args.brief:
        with open(args.brief, "w", encoding="utf-8") as f:
            f.write(write_brief(draft, r, edits, plan))
    if args.plan and plan:
        with open(args.plan, "w", encoding="utf-8") as f:
            json.dump(plan, f, indent=2, ensure_ascii=False)
            f.write("\n")
    print("Draft passes.%s" % (" The fix is a preview: nothing changes until the user approves it." if plan else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
