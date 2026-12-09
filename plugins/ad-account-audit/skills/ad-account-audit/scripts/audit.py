#!/usr/bin/env python3
"""Ad account audit: the arithmetic behind the ad-account-audit skill.

Reads Google Ads and Meta Ads exports (CSV or TSV, as downloaded from Google Ads or Meta
Ads Manager, or files with the same columns pulled through an API or connector), works out
what kind of report each file is, and runs a fixed set of checks. Every finding carries a
money amount counted from the files: spend with zero conversions, or spend running through
the problem. Anything that is not a count (what you would save at a better cost per
conversion) is labelled an estimate and shows its formula.

It only counts. Judging what the numbers mean for this business is the model's job (SKILL.md).

    python3 audit.py campaigns.csv keywords.csv search-terms.csv ads.csv meta.csv
    python3 audit.py *.csv --target-cpa 80 --brand "harbour dental" --json

Standard library only, Python 3.8+. MIT licence, see ../LICENSE.
"""

import argparse
import csv
import io
import json
import re
import sys
from datetime import date

# ---------------------------------------------------------------------------
# Reading. decode, norm_header, detect_decimal_comma and to_number are copied from
# search-term-leak/scripts/leak.py so this skill stands alone.
# ---------------------------------------------------------------------------

EMPTY = {"", "--", "-", " --", "n/a", "na", "null", "none"}

# Google Ads columns: English UI names, API (GAQL) names, and the commonest names in a few
# other interface languages. Unknown names are ignored, never guessed.
G_COLS = {
    "term": ["search term", "search terms", "query", "search_term_view.search_term", "search_term",
             "suchbegriff", "søgeterm", "sökterm", "terme de recherche", "término de búsqueda", "zoekterm"],
    "term_status": ["added/excluded", "search term status", "search_term_view.status"],
    "keyword": ["keyword", "search keyword", "keyword text", "ad_group_criterion.keyword.text",
                "segments.keyword.info.text", "keyword_text", "søgeord", "sökord", "mot clé", "mot-clé",
                "palabra clave", "zoekwoord"],
    "match": ["match type", "search keyword match type", "keyword match type",
              "ad_group_criterion.keyword.match_type", "segments.keyword.info.match_type", "match_type"],
    "negative": ["ad_group_criterion.negative", "is negative"],
    "status": ["status", "campaign status", "keyword status", "ad status", "ad group status", "campaign.status",
               "ad_group_criterion.status", "ad_group_ad.status", "campaign state", "ad state"],
    "campaign": ["campaign", "campaign name", "campaign.name", "kampagne", "kampanj", "campagne", "campaña",
                 "campanha"],
    "ad_group": ["ad group", "ad group name", "ad_group.name", "anzeigengruppe", "annoncegruppe", "annonsgrupp",
                 "groupe d'annonces", "grupo de anuncios", "advertentiegroep"],
    "campaign_type": ["campaign type", "campaign.advertising_channel_type", "advertising channel type",
                      "channel type"],
    "bid_strategy": ["bid strategy type", "bid strategy", "bidding strategy", "bidding strategy type",
                     "campaign.bidding_strategy_type"],
    "target_cpa": ["target cpa", "target cost per conversion", "target cpa (bid strategy)"],
    "target_cpa_micros": ["campaign.target_cpa.target_cpa_micros", "campaign.maximize_conversions.target_cpa_micros",
                          "target_cpa_micros"],
    "cost": ["cost", "spend", "metrics.cost", "kosten", "omkostninger", "kostnad", "coût", "coste", "costo",
             "custo"],
    "cost_micros": ["metrics.cost_micros", "cost_micros", "cost (micros)"],
    "conversions": ["conversions", "conv.", "metrics.conversions", "konversionen", "konverteringer",
                    "konverteringar", "conversiones", "conversões", "conversies"],
    "conv_value": ["conv. value", "conversion value", "conversions value", "metrics.conversions_value",
                   "total conv. value"],
    "clicks": ["clicks", "metrics.clicks", "klicks", "klik", "klick", "clics", "cliques", "klikken"],
    "impressions": ["impr.", "impressions", "metrics.impressions", "impressionen", "visninger", "visn.",
                    "visningar", "impresiones", "impressões", "vertoningen"],
    "currency": ["currency code", "currency", "customer.currency_code", "währungscode", "valutakode",
                 "valutakod", "code de la devise", "código de moneda"],
    "quality_score": ["quality score", "qual. score", "ad_group_criterion.quality_info.quality_score",
                      "quality_score"],
    "lost_is_budget": ["search lost is (budget)", "search lost impression share (budget)",
                       "metrics.search_budget_lost_impression_share"],
    "search_is": ["search impr. share", "search impression share", "metrics.search_impression_share"],
    "ad_strength": ["ad strength", "ad_group_ad.ad_strength"],
    "ad_type": ["ad type", "ad_group_ad.ad.type"],
    "ad_id": ["ad id", "ad_group_ad.ad.id", "ad_id"],
    "headlines": ["ad_group_ad.ad.responsive_search_ad.headlines", "headlines", "headline count",
                  "number of headlines"],
}

# Meta Ads Manager export columns (English) and Marketing API insight field names.
M_COLS = {
    "campaign": ["campaign name", "campaign_name"],
    "adset": ["ad set name", "adset_name"],
    "ad": ["ad name", "ad_name"],
    "spend": ["amount spent", "amount_spent", "spend"],
    "results": ["results", "result"],
    "result_type": ["result indicator", "result type", "result_type", "results indicator"],
    "reach": ["reach"],
    "frequency": ["frequency"],
    "impressions": ["impressions"],
    "link_clicks": ["link clicks", "inline_link_clicks"],
    "start": ["reporting starts", "date_start", "day", "week"],
    "end": ["reporting ends", "date_stop"],
    "currency": ["currency", "account_currency", "account currency"],
    "attribution": ["attribution setting", "attribution_setting"],
}
META_MARKERS = {"amount spent", "amount_spent", "ad set name", "adset_name", "result indicator", "result type",
                "result_type", "results", "reach", "frequency", "reporting starts", "date_start",
                "cost per result", "ad_name", "campaign_name"}
HEADLINE_COL = re.compile(r"^headline (\d+)$")
TOTAL_ROW = re.compile(r"^(total|totals|gesamt|insgesamt|totale|totaal|i alt|summe|totalt)\s*[:\-–]", re.I)

KIND_LABEL = {
    "campaigns": "Google Ads campaigns report",
    "keywords": "Google Ads keywords report",
    "search_terms": "Google Ads search terms report",
    "ads": "Google Ads ads report",
    "meta": "Meta Ads Manager export",
}

HOW_TO_EXPORT = {
    "campaigns": "Google Ads > Campaigns > Campaigns, set the date range, Download > .csv",
    "keywords": "Google Ads > Campaigns > Audiences, keywords and content > Search keywords, Download > .csv",
    "search_terms": "Google Ads > Campaigns > Insights and reports > Search terms, add the Keyword column, "
                    "Download > .csv",
    "ads": "Google Ads > Campaigns > Ads, add the Ad strength column, Download > .csv",
    "meta": "Meta Ads Manager > Ads tab, Breakdown > By time > Week, Reports > Export table data > .csv",
}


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


def split_header(cell):
    """'Amount spent (USD)' -> ('amount spent', 'USD'). Other headers come back unchanged."""
    raw = cell.replace("﻿", "").strip().strip('"')
    m = re.search(r"\s*\(([A-Z]{3})\)\s*$", raw)
    if m:
        return norm_header(raw[:m.start()]), m.group(1)
    return norm_header(raw), ""


ALL_ALIASES = {a for t in (G_COLS, M_COLS) for v in t.values() for a in v} | META_MARKERS


def find_header(lines, path):
    """Return (index, delimiter) of the header row: the first line with two or more known column names."""
    for i, line in enumerate(lines[:60]):
        counts = {d: line.count(d) for d in ("\t", ",", ";")}
        delim = max(counts, key=counts.get)
        if counts[delim] == 0:
            continue
        cells = next(csv.reader([line], delimiter=delim))
        known = sum(1 for c in cells if split_header(c)[0] in ALL_ALIASES or HEADLINE_COL.match(split_header(c)[0]))
        if known >= 2:
            return i, delim
    raise ReportError(
        "%s: no Google Ads or Meta Ads column names found in the first 60 lines. Export the report as .csv "
        "from Google Ads or Meta Ads Manager. If the interface is in a language other than English and "
        "this keeps failing, switch it to English for the export." % path)


def detect_kind(normed):
    def has(key):
        return any(h in G_COLS[key] for h in normed)
    if has("term"):
        return "search_terms"
    if any(h in META_MARKERS for h in normed):
        return "meta"
    if has("keyword"):
        return "keywords"
    if has("ad_strength") or has("ad_type") or has("ad_id") or has("headlines") or \
            any(HEADLINE_COL.match(h) for h in normed):
        return "ads"
    if has("campaign"):
        return "campaigns"
    return None


def map_columns(normed, table):
    found = {}
    for key, aliases in table.items():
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


def to_share(value, decimal_comma):
    """Impression share cells: '38.20%', '< 10%', '> 90%', '--', or an API fraction like 0.382."""
    v = (value or "").strip()
    if v.lower() in EMPTY:
        return None
    if v.startswith("<"):
        return to_number(v, decimal_comma) / 200.0  # "< 10%": somewhere under 10, read as 5
    n = to_number(v, decimal_comma)
    if "%" in v or n > 1:
        return n / 100.0
    return n


def plain_keyword(text):
    """Keyword text without match-type marks: [shoes] / "shoes" / +shoes -> shoes."""
    return re.sub(r"\s+", " ", re.sub(r'[\[\]"+]', " ", text or "")).strip().lower()


def tokens(text):
    return re.findall(r"[^\W_]+(?:['\-][^\W_]+)*", text.lower())


MONTHS = {m: i + 1 for i, m in enumerate(
    "january february march april may june july august september october november december".split())}
MONTHS.update({m[:3]: i for m, i in list(MONTHS.items())})
MONTHS["sept"] = 9


def find_dates(text):
    found = []
    for m in re.finditer(r"(\d{4})-(\d{1,2})-(\d{1,2})", text):
        found.append((m.start(), (int(m.group(1)), int(m.group(2)), int(m.group(3)))))
    for m in re.finditer(r"([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})", text):
        if m.group(1).lower() in MONTHS:
            found.append((m.start(), (int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))))
    for m in re.finditer(r"(\d{1,2})\.? ([A-Za-z]{3,9})\.?,? (\d{4})", text):
        if m.group(2).lower() in MONTHS:
            found.append((m.start(), (int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))))
    for m in re.finditer(r"(?<![\d-])(\d{1,2})\.(\d{1,2})\.(\d{4})", text):
        found.append((m.start(), (int(m.group(3)), int(m.group(2)), int(m.group(1)))))
    out = []
    for _, (y, mo, d) in sorted(found):
        try:
            out.append(date(y, mo, d))
        except ValueError:
            pass
    return out


def period_from_lines(lines):
    for line in lines:
        ds = find_dates(line)
        if len(ds) >= 2 and ds[1] >= ds[0]:
            return {"start": ds[0].isoformat(), "end": ds[1].isoformat(), "days": (ds[1] - ds[0]).days + 1}
    return None


def read_file(path, decimal=None):
    """Read one export and return its kind and normalised rows."""
    with open(path, "rb") as f:
        text = decode(f.read())
    lines = text.splitlines()
    start, delim = find_header(lines, path)
    preamble = [l.strip().strip(",\t;").strip('"') for l in lines[:start] if l.strip().strip(",\t;")]
    reader = csv.reader(io.StringIO("\n".join(lines[start:])), delimiter=delim)
    header = next(reader)
    split = [split_header(h) for h in header]
    normed = [s[0] for s in split]
    header_currency = next((s[1] for s in split if s[1]), "")
    kind = detect_kind(normed)
    if kind is None:
        raise ReportError(
            "%s: not a report this audit reads. Header found: %s. It reads Google Ads campaigns, keywords, "
            "search terms and ads reports, and Meta Ads Manager exports." % (path, header))
    table = M_COLS if kind == "meta" else G_COLS
    cols = map_columns(normed, table)
    check_required(kind, cols, path, header)

    rows = [r for r in reader if any(c.strip() for c in r)]

    def cell(r, key):
        i = cols.get(key)
        return r[i].strip() if i is not None and i < len(r) else ""

    def is_total(r):
        first = next((c for c in r if c.strip() and c.strip() not in EMPTY), "")
        return bool(TOTAL_ROW.match(first.strip()))

    total_rows = sum(1 for r in rows if is_total(r))
    rows = [r for r in rows if not is_total(r)]
    numeric = [k for k in ("cost", "conversions", "clicks", "impressions", "conv_value", "spend", "results",
                           "frequency", "reach", "link_clicks", "quality_score", "target_cpa") if k in cols]
    if decimal is None:
        decimal_comma = detect_decimal_comma([cell(r, k) for r in rows for k in numeric])
    else:
        decimal_comma = decimal == "comma"

    def num(r, key):
        return to_number(cell(r, key), decimal_comma) if key in cols else None

    src = {"path": path, "kind": kind, "label": KIND_LABEL[kind], "preamble": preamble,
           "decimal": "comma" if decimal_comma else "point", "total_rows_skipped": total_rows,
           "columns": sorted(cols), "rows": [], "skipped": 0, "excluded_cost": 0.0}

    if kind == "meta":
        currency = header_currency or next((cell(r, "currency") for r in rows if cell(r, "currency")), "")
        for r in rows:
            names = (cell(r, "campaign"), cell(r, "adset"), cell(r, "ad"))
            if not any(n and n not in EMPTY for n in names):
                src["skipped"] += 1  # summary row without names
                continue
            src["rows"].append({
                "campaign": names[0], "adset": names[1], "ad": names[2],
                "start": cell(r, "start"), "end": cell(r, "end"),
                "spend": num(r, "spend") or 0.0, "results": num(r, "results") or 0.0,
                "result_type": cell(r, "result_type"),
                "reach": num(r, "reach"), "frequency": num(r, "frequency"),
                "impressions": num(r, "impressions"), "link_clicks": num(r, "link_clicks"),
                "attribution": cell(r, "attribution"),
            })
        src["currency"] = currency
        starts = [d for r in src["rows"] for d in find_dates(r["start"])]
        ends = [d for r in src["rows"] for d in find_dates(r["end"] or r["start"])]
        src["period"] = ({"start": min(starts).isoformat(), "end": max(ends).isoformat(),
                          "days": (max(ends) - min(starts)).days + 1} if starts and ends else
                         period_from_lines(preamble))
        src["has"] = {k: k in cols for k in M_COLS}
    else:
        currency = next((cell(r, "currency") for r in rows if cell(r, "currency")), "") or header_currency
        headline_cols = [i for i, h in enumerate(normed) if HEADLINE_COL.match(h)]
        micro_targets = [i for i, h in enumerate(normed) if h in G_COLS["target_cpa_micros"]]
        for idx, r in enumerate(rows):
            if "cost" in cols:
                cost = num(r, "cost")
            else:
                cost = to_number(cell(r, "cost_micros"), False) / 1e6
            row = {"campaign": cell(r, "campaign"), "ad_group": cell(r, "ad_group"), "cost": cost,
                   "conversions": num(r, "conversions") or 0.0, "clicks": num(r, "clicks"),
                   "impressions": num(r, "impressions"), "conv_value": num(r, "conv_value"),
                   "status": cell(r, "status")}
            if kind == "search_terms":
                row["term"] = cell(r, "term")
                if not row["term"]:
                    src["skipped"] += 1
                    continue
                row["keyword"] = cell(r, "keyword")
                if "excluded" in cell(r, "term_status").lower():
                    src["excluded_cost"] += cost
                    continue
            elif kind == "keywords":
                row["keyword"] = cell(r, "keyword")
                if not row["keyword"] or cell(r, "negative").lower() in ("true", "yes", "1"):
                    src["skipped"] += 1
                    continue
                row["match"] = match_kind(cell(r, "match"), row["keyword"])
                qs = cell(r, "quality_score")
                row["quality_score"] = to_number(qs, decimal_comma) if qs and qs not in EMPTY else None
            elif kind == "ads":
                row["ad_id"] = cell(r, "ad_id") or str(idx + 1)
                row["ad_type"] = cell(r, "ad_type")
                row["ad_strength"] = cell(r, "ad_strength").lower()
                row["headlines"] = count_headlines(r, headline_cols, cell(r, "headlines"))
            elif kind == "campaigns":
                if not row["campaign"]:
                    src["skipped"] += 1
                    continue
                row["campaign_type"] = cell(r, "campaign_type")
                row["bid_strategy"] = cell(r, "bid_strategy")
                target = num(r, "target_cpa") or 0.0
                for i in micro_targets:
                    if i < len(r):
                        target = max(target, to_number(r[i], False) / 1e6)
                row["target_cpa"] = target or None
                row["lost_is_budget"] = to_share(cell(r, "lost_is_budget"), decimal_comma) \
                    if "lost_is_budget" in cols else None
            src["rows"].append(row)
        src["currency"] = currency
        src["period"] = period_from_lines(preamble)
        src["has"] = {k: k in cols for k in G_COLS}
        if kind == "campaigns" and "ad_group" in cols:
            src["label"] = "Google Ads ad groups report (read at campaign level)"
        src["has"]["headline_columns"] = bool(headline_cols)
    if not src["rows"]:
        raise ReportError("%s: the %s has a header but no data rows." % (path, KIND_LABEL[kind]))
    return src


def check_required(kind, cols, path, header):
    def need(ok, what, how):
        if not ok:
            raise ReportError("%s looks like a %s but has no %s column. %s Header found: %s"
                              % (path, KIND_LABEL[kind], what, how, header))
    if kind == "meta":
        need("spend" in cols, "Amount spent", "Add it in Ads Manager under Columns > Customize columns.")
        need("results" in cols, "Results", "Use the Performance column set, or add Results under Columns > "
             "Customize columns.")
        need(any(k in cols for k in ("campaign", "adset", "ad")), "Campaign name, Ad set name or Ad name",
             "Export from the Campaigns, Ad sets or Ads tab so each row is named.")
        return
    need("cost" in cols or "cost_micros" in cols, "Cost", "Add Cost under Columns before downloading.")
    need("conversions" in cols, "Conversions", "Add Conversions under Columns before downloading.")
    if kind == "campaigns":
        need("campaign" in cols, "Campaign", "Download from the Campaigns page.")


def match_kind(match, keyword):
    m = (match or "").lower()
    for k in ("broad", "phrase", "exact"):
        if k in m:
            return k
    k = (keyword or "").strip()
    if k.startswith("[") and k.endswith("]"):
        return "exact"
    if k.startswith('"') and k.endswith('"'):
        return "phrase"
    return ""


def count_headlines(r, headline_cols, listed):
    if headline_cols:
        return sum(1 for i in headline_cols if i < len(r) and r[i].strip() and r[i].strip() not in EMPTY)
    if not listed or listed in EMPTY:
        return None
    if re.fullmatch(r"\d+", listed):
        return int(listed)
    try:
        value = json.loads(listed)
        if isinstance(value, list):
            return len(value)
    except ValueError:
        pass
    found = len(re.findall(r"['\"]?text['\"]?\s*[:=]", listed))
    if found:
        return found
    return len([p for p in re.split(r"\s*[|;\n]\s*", listed) if p])


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

STOPWORDS = set("""
a an the of and or to in on at for with by from is are be my me your you i it this that
near nearby best top cheap good new online buy price prices cost near-me de la le el en
how what why where when who which can does do should
""".split())

SMART = ("maximize conv", "maximise conv", "target cpa", "target roas", "target_cpa", "target_roas",
         "maximize_conversion", "maximise_conversion")
NONCONV_RESULTS = ("link_click", "link click", "landing_page_view", "landing page view", "reach", "impressions",
                   "post_engagement", "post engagement", "page_engagement", "page engagement", "video_view",
                   "video view", "thruplay", "page_like", "page like", "like", "profile_visit", "profile visit",
                   "ad_recall", "ad recall")

AREAS_GOOGLE = ["Tracking", "Wasted spend", "Search terms", "Bidding & budget", "Structure", "Creative"]
AREAS_META = ["Tracking & goals", "Wasted spend", "Frequency & fatigue", "Bidding & budget", "Structure",
              "Creative"]


def half_up(x):
    return int(x + 0.5) if x >= 0 else -int(-x + 0.5)


def deduction(max_points, share, full_at):
    """Points off: max_points when share reaches full_at, proportionally less below it."""
    if share <= 0:
        return 0
    return half_up(max_points * min(1.0, share / full_at))


def r2(v):
    return round(v + 0.0, 2)


class Audit:
    def __init__(self, opts):
        self.opts = opts
        self.findings = []
        self.areas = {}
        self.notes = []

    def area(self, platform, name):
        key = (platform, name)
        if key not in self.areas:
            self.areas[key] = {"platform": platform, "area": name, "checks": [], "passed": [],
                               "not_checked": [], "needs": [], "notes": []}
        return self.areas[key]

    def ran(self, platform, area, what):
        self.area(platform, area)["checks"].append(what)

    def passed(self, platform, area, text):
        self.area(platform, area)["passed"].append(text)

    def cannot(self, platform, area, text):
        self.area(platform, area)["not_checked"].append(text)

    def needs(self, platform, area, text):
        a = self.area(platform, area)
        if text not in a["needs"]:
            a["needs"].append(text)

    def note(self, platform, area, text):
        self.area(platform, area)["notes"].append(text)

    def add(self, platform, area, fid, title, money, money_type, fix, points=0, rule="", group=None,
            tier=None, formula="", evidence=(), items=()):
        if tier is None:
            tier = {"wasted": 1, "estimate": 2, "exposed": 3}.get(money_type, 4)
        self.findings.append({
            "id": fid, "platform": platform, "area": area, "title": title, "money": r2(money),
            "money_type": money_type, "formula": formula, "evidence": list(evidence), "items": list(items),
            "fix": fix, "deduction": points, "rule": rule, "group": group or fid, "tier": tier,
        })


def is_brand(name, brand_words):
    n = (name or "").lower()
    return any(b in n for b in brand_words)


def agg(rows, key, fields=("cost", "conversions", "clicks", "impressions")):
    out = {}
    for r in rows:
        k = key(r)
        e = out.get(k)
        if e is None:
            e = out[k] = {f: 0.0 for f in fields}
            e["rows"] = []
        for f in fields:
            e[f] += r.get(f) or 0.0
        e["rows"].append(r)
    return out


def cpa(cost, conv):
    return cost / conv if conv else None


def google_audit(au, srcs, cur):
    o = au.opts
    P = "google"
    rows = {k: [r for s in srcs if s["kind"] == k for r in s["rows"]] for k in KIND_LABEL}
    have = {k: bool(rows[k]) for k in rows}
    brand_words = ["brand"] + [b.strip().lower() for b in o.brand if b.strip()]

    # Campaign-level view: from the campaigns report, else rebuilt from the most complete other report.
    camp_from = next((k for k in ("campaigns", "keywords", "ads", "search_terms") if have[k]), None)
    camp = agg(rows[camp_from], lambda r: r["campaign"] or "(no campaign name)")
    for name, c in camp.items():
        first = c["rows"][0]
        c["name"] = name
        c["type"] = first.get("campaign_type", "")
        c["bid_strategy"] = first.get("bid_strategy", "")
        c["target_cpa"] = max([r.get("target_cpa") or 0 for r in c["rows"]]) or None
        shares = [(r.get("lost_is_budget"), r.get("impressions") or 0) for r in c["rows"]
                  if r.get("lost_is_budget") is not None]
        wsum = sum(w for _, w in shares)
        c["lost_is_budget"] = (sum(v * w for v, w in shares) / wsum if wsum else
                               (shares[0][0] if shares else None))
        c["brand"] = is_brand(name, brand_words)
        c["cpa"] = cpa(c["cost"], c["conversions"])
    total_cost = sum(c["cost"] for c in camp.values())
    total_conv = sum(c["conversions"] for c in camp.values())
    nonbrand = [c for c in camp.values() if not c["brand"]]
    nb_cost = sum(c["cost"] for c in nonbrand)
    nb_conv = sum(c["conversions"] for c in nonbrand)
    brand_left_out = [c["name"] for c in camp.values() if c["brand"]]

    if o.target_cpa:
        bench, bench_src = float(o.target_cpa), "your target cost per conversion"
    elif nb_conv > 0:
        bench = nb_cost / nb_conv
        bench_src = ("the account's average cost per conversion outside brand campaigns" if brand_left_out
                     else "the account's average cost per conversion")
    elif total_conv > 0:
        bench, bench_src = total_cost / total_conv, "the account's average cost per conversion"
    else:
        bench, bench_src = None, "none: nothing converted and no target was given"

    days = next((s["period"]["days"] for s in srcs if s.get("period")), None) or o.days
    periods = sorted({(s["period"]["start"], s["period"]["end"]) for s in srcs if s.get("period")})
    ctx = {"spend": r2(total_cost), "conversions": r2(total_conv), "currency": cur,
           "cpa": r2(total_cost / total_conv) if total_conv else None,
           "benchmark": r2(bench) if bench else None, "benchmark_source": bench_src,
           "brand_campaigns_left_out_of_benchmark": brand_left_out, "campaign_view_from": KIND_LABEL[camp_from],
           "days": days, "periods": [{"start": a, "end": b} for a, b in periods]}
    if len(periods) > 1:
        au.notes.append("The Google files cover different dates (%s), so totals from different files don't add "
                        "up to each other." % "; ".join("%s to %s" % p for p in periods))
    if camp_from != "campaigns":
        au.notes.append("No Google campaigns report: campaign totals were rebuilt from the %s, which leaves out "
                        "campaigns it doesn't cover (Performance Max and Display, for example)."
                        % KIND_LABEL[camp_from])
    m = lambda v, d=0: money(v, cur, d)
    cut_txt = m(bench, 2) if bench else ""

    # ---- Tracking
    A = "Tracking"
    au.ran(P, A, "conversions recorded")
    if total_conv == 0 and total_cost > 0:
        au.add(P, A, "G-TRACK-NONE",
               "No conversions recorded on %s of spend%s. Either tracking is broken or nothing converts; "
               "both come before every other fix." % (m(total_cost), over_days(days)),
               total_cost, "exposed", tier=0, points=100, rule="no conversions at all: -100",
               fix="In Google Ads open Goals > Conversions > Summary and check that a primary conversion action "
                   "records your leads or sales and shows 'Recording conversions'. Until it does, every number "
                   "in this audit and any Smart Bidding strategy is working blind.")
    else:
        au.passed(P, A, "%s conversions recorded on %s of spend." % (fmt_n(total_conv), m(total_cost)))
    over = [c for c in camp.values() if (c["clicks"] or 0) >= 20 and c["conversions"] > c["clicks"]]
    if over:
        exp = sum(c["cost"] for c in over)
        share = exp / total_cost if total_cost else 0
        au.add(P, A, "G-TRACK-OVERCOUNT",
               "%s %s more conversions than clicks: %s of spend runs on conversion numbers that "
               "are probably overcounted." % (count(len(over), "campaign"), verb(over, "records", "record"), m(exp)),
               exp, "exposed", tier=0, points=deduction(30, share, 0.5),
               rule="-30 x share of spend affected / 50%",
               evidence=["%s: %s conversions from %s clicks" % (c["name"], fmt_n(c["conversions"]),
                                                               fmt_n(c["clicks"])) for c in over],
               fix="Open Goals > Conversions > Summary and check which actions are primary in these campaigns. "
                   "Leads should count 'One' per click; page views, scrolls and short calls shouldn't be "
                   "primary. Calls from call assets can legitimately exceed clicks, so check those first.")
    elif camp_from in ("campaigns", "keywords"):
        au.passed(P, A, "No campaign records more conversions than clicks.")
    vals = [r["conv_value"] for k in ("campaigns", "keywords") for r in rows[k] if r.get("conv_value") is not None]
    if vals and total_conv > 0 and sum(vals) == 0:
        au.note(P, A, "Conversions carry no value, so return on ad spend can't be judged. That's fine for lead "
                      "generation where every lead is worth about the same; for sales it isn't.")
    au.cannot(P, A, "which conversion actions are primary, how they count, and whether the tag or import "
                    "fires correctly (not in any report export)")
    au.cannot(P, A, "enhanced conversions, consent mode and offline conversion imports")

    # ---- Wasted spend
    A = "Wasted spend"
    if bench is None or total_conv == 0:
        au.needs(P, A, "conversions in the account, or --target-cpa, to tell waste from results")
    else:
        if camp_from == "campaigns":
            au.ran(P, A, "campaigns with zero conversions past the cut-off")
            zero = sorted([c for c in camp.values() if c["conversions"] == 0 and c["cost"] >= bench],
                          key=lambda c: -c["cost"])
            if zero:
                w = sum(c["cost"] for c in zero)
                au.add(P, A, "G-WASTE-CAMPAIGNS",
                       "%s on %s that %sspent more than the cut-off (%s) with zero conversions%s."
                       % (m(w), count(len(zero), "campaign"), each(zero), cut_txt, over_days(days)),
                       w, "wasted", group="g-zero", points=deduction(80, w / total_cost, 0.30),
                       rule="-80 x share of spend / 30%",
                       evidence=["%s: %s, %s clicks, 0 conversions" % (c["name"], m(c["cost"], 2),
                                                                         fmt_n(c["clicks"])) for c in zero],
                       items=[{"campaign": c["name"], "cost": r2(c["cost"]), "clicks": c["clicks"]} for c in zero],
                       fix="Pause these campaigns or cut their budgets until you know why they don't convert. "
                           "First check they use the same conversion goals as the campaigns that do (campaign "
                           "settings > Goals); if they do, the targeting or the offer is the problem.")
            else:
                au.passed(P, A, "No campaign spent more than the cut-off (%s) without converting." % cut_txt)
        else:
            au.needs(P, A, "campaigns report (zero-conversion campaigns)")
        if have["keywords"]:
            au.ran(P, A, "keywords with clicks and zero conversions")
            kws = agg(rows["keywords"], lambda r: (r["campaign"], r["ad_group"], r["keyword"], r["match"]))
            kw_total = sum(k["cost"] for k in kws.values())
            zero = [(key, k) for key, k in kws.items() if k["conversions"] == 0 and (k["clicks"] or 0) > 0
                    and k["cost"] > 0]
            past = sorted([z for z in zero if z[1]["cost"] >= bench], key=lambda z: -z[1]["cost"])
            below = [z for z in zero if z[1]["cost"] < bench]
            if past:
                w = sum(k["cost"] for _, k in past)
                au.add(P, A, "G-WASTE-KEYWORDS",
                       "%s on %s that %sspent more than the cut-off (%s) with clicks and zero "
                       "conversions%s." % (m(w), count(len(past), "keyword"), each(past), cut_txt, over_days(days)),
                       w, "wasted", group="g-zero", points=deduction(80, w / kw_total if kw_total else 0, 0.30),
                       rule="-80 x share of keyword spend / 30%",
                       evidence=["%s (%s, %s): %s, %s clicks" % (key[2], key[3] or "?", key[0], m(k["cost"], 2),
                                                                fmt_n(k["clicks"])) for key, k in past[:o.top]]
                       + (["Below the cut-off, too early to call one by one: %d more keyword%s, %s."
                           % (len(below), plural(below), m(sum(k["cost"] for _, k in below)))] if below else []),
                       items=[{"keyword": key[2], "match": key[3], "campaign": key[0], "ad_group": key[1],
                               "cost": r2(k["cost"]), "clicks": k["clicks"]} for key, k in past],
                       fix="Pause these keywords or tighten broad ones to phrase or exact. Look at the searches "
                           "each one bought before deciding (the search-term-leak skill does that).")
            else:
                au.passed(P, A, "No keyword spent more than the cut-off (%s) without converting." % cut_txt)
        else:
            au.needs(P, A, "keywords report (zero-conversion keywords)")

    # ---- Search terms
    A = "Search terms"
    kw_texts = {plain_keyword(r["keyword"]) for k in ("keywords", "search_terms") for r in rows[k]
                if r.get("keyword")}
    if have["search_terms"] and bench:
        st = rows["search_terms"]
        terms = {}
        for r in st:
            t = terms.setdefault(r["term"].lower(), {"term": r["term"], "cost": 0.0, "conversions": 0.0,
                                                     "clicks": 0.0, "keywords": set()})
            t["cost"] += r["cost"]
            t["conversions"] += r["conversions"]
            t["clicks"] += r["clicks"] or 0
            if r.get("keyword"):
                t["keywords"].add(r["keyword"])
        st_cost = sum(t["cost"] for t in terms.values())
        zero = [t for t in terms.values() if t["conversions"] == 0 and t["cost"] > 0]
        zero_cost = sum(t["cost"] for t in zero)
        past = sorted([t for t in zero if t["cost"] >= bench], key=lambda t: -t["cost"])
        au.ran(P, A, "searches with zero conversions past the cut-off")
        if past:
            w = sum(t["cost"] for t in past)
            au.add(P, A, "G-SEARCH-PAST",
                   "%s on %s that %scost more than the cut-off (%s) and never converted. %s of the "
                   "%s in the search terms report (%.0f%%) went to searches with zero conversions."
                   % (m(w), count(len(past), "search", "searches"), each(past), cut_txt, m(zero_cost), m(st_cost),
                      100 * zero_cost / st_cost if st_cost else 0),
                   w, "wasted", group="g-search", points=deduction(50, w / st_cost if st_cost else 0, 0.25),
                   rule="-50 x share of search-term spend / 25%",
                   evidence=["%s: %s (keyword: %s)" % (t["term"], m(t["cost"], 2), ", ".join(sorted(t["keywords"]))
                                                       or "?") for t in past[:o.top]],
                   items=[{"term": t["term"], "cost": r2(t["cost"]), "keywords": sorted(t["keywords"])}
                          for t in past],
                   fix="Add the searches no customer of yours would type as negative keywords; keep the ones that "
                       "fit what you sell and just haven't converted yet.")
        else:
            au.passed(P, A, "No search cost more than the cut-off (%s) without converting." % cut_txt)

        au.ran(P, A, "words that keep showing up in searches that never convert")
        conv_words = {w for t in terms.values() if t["conversions"] > 0 for w in tokens(t["term"])}
        kw_words = {w for k in kw_texts for w in tokens(k)}
        words = {}
        for t in zero:
            for w in set(tokens(t["term"])):
                if w in STOPWORDS or len(w) < 3 or w.isdigit() or w in conv_words or w in kw_words:
                    continue
                e = words.setdefault(w, {"word": w, "cost": 0.0, "terms": []})
                e["cost"] += t["cost"]
                e["terms"].append(t["term"])
        leak = sorted([e for e in words.values() if len(e["terms"]) >= 2 and e["cost"] >= bench],
                      key=lambda e: (-e["cost"], e["word"]))
        if leak:
            covered = {t.lower() for e in leak for t in e["terms"]}
            w = sum(terms[t]["cost"] for t in covered)
            au.add(P, A, "G-SEARCH-WORDS",
                   "%s %s showing up in searches that never convert: %s. Together %s." % (
                       count(len(leak), "word"), verb(leak, "keeps", "keep"),
                       ", ".join('"%s" (%s)' % (e["word"], m(e["cost"])) for e in leak[:5]), m(w)),
                   w, "wasted", group="g-search", points=deduction(20, w / st_cost if st_cost else 0, 0.10),
                   rule="-20 x share of search-term spend / 10%",
                   evidence=["%s: %s" % (e["word"], "; ".join(sorted(e["terms"])[:4])) for e in leak[:o.top]],
                   items=[{"word": e["word"], "cost": r2(e["cost"]), "searches": sorted(e["terms"])} for e in leak],
                   fix="Add these as phrase-match negatives after checking none of them is part of something you "
                       "sell. The search-term-leak skill drafts them with those checks.")
        else:
            au.passed(P, A, "No word shows up in several non-converting searches past the cut-off.")

        new = sorted([t for t in terms.values() if t["conversions"] > 0 and t["term"].lower() not in kw_texts],
                     key=lambda t: -t["conversions"])
        if new and kw_texts:
            au.add(P, A, "G-SEARCH-NEW",
                   "%s %s not a keyword yet: %s." % (
                       count(len(new), "converting search", "converting searches"), verb(new, "is", "are"),
                       ", ".join('"%s" (%s conv.)' % (t["term"], fmt_n(t["conversions"])) for t in new[:5])),
                   0, "none",
                   fix="Add them as exact-match keywords so you control their bids and ads.")
        excluded = sum(s["excluded_cost"] for s in srcs if s["kind"] == "search_terms")
        search_camps = [c for c in camp.values() if "search" in (c["type"] or "").lower()]
        if camp_from == "campaigns" and search_camps:
            sc = sum(c["cost"] for c in search_camps)
            shown = st_cost + excluded
            if sc:
                au.note(P, A, "The search terms report shows %s of the %s your Search campaigns spent (%.0f%%). "
                              "Google leaves some searches out for privacy, so the rest can't be seen%s."
                        % (m(shown), m(sc), 100 * shown / sc, "" if len(periods) <= 1 else
                           ", and the files cover different dates"))
        au.cannot(P, A, "searches Google leaves out of the report for privacy")
        if any("performance max" in (c["type"] or "").lower() or "performance_max" in (c["type"] or "").lower()
               for c in camp.values()):
            au.cannot(P, A, "Performance Max searches (they aren't in the search terms report)")
    elif have["search_terms"]:
        au.needs(P, A, "conversions in the account, or --target-cpa, to judge searches")
    else:
        au.needs(P, A, "search terms report")

    if have["keywords"]:
        kw_rows = [r for r in rows["keywords"] if not is_brand(r["campaign"], brand_words)]
        typed = [r for r in kw_rows if r["match"]]
        if typed:
            au.ran(P, A, "broad match spend against phrase and exact")
            br = [r for r in typed if r["match"] == "broad"]
            nb = [r for r in typed if r["match"] != "broad"]
            bc, bv = sum(r["cost"] for r in br), sum(r["conversions"] for r in br)
            nc, nv = sum(r["cost"] for r in nb), sum(r["conversions"] for r in nb)
            kw_total = sum(r["cost"] for r in rows["keywords"])
            nb_cpa = cpa(nc, nv)
            line = "Broad match: %s (%.0f%% of non-brand keyword spend), %s conversions%s. Phrase and exact: %s, " \
                   "%s conversions%s." % (m(bc), 100 * bc / (bc + nc) if bc + nc else 0, fmt_n(bv),
                                          ", %s each" % m(bc / bv, 2) if bv else "", m(nc), fmt_n(nv),
                                          ", %s each" % m(nb_cpa, 2) if nb_cpa else "")
            if bv == 0 and bench and bc >= bench:
                au.add(P, A, "G-BROAD", "%s on broad match keywords with zero conversions." % m(bc),
                       bc, "wasted", group="g-broad", points=deduction(30, bc / kw_total, 0.2),
                       rule="-30 x share of keyword spend / 20%", evidence=[line],
                       fix="Pause the broad keywords or switch them to phrase or exact versions of the searches "
                           "that convert.")
            elif bv > 0 and nb_cpa and nv >= 2 and bc / bv > 1.5 * nb_cpa:
                excess = bc - bv * nb_cpa
                au.add(P, A, "G-BROAD",
                       "Broad match pays %s per conversion against %s for phrase and exact. Estimate: %s more "
                       "than the same conversions would have cost at the phrase and exact rate."
                       % (m(bc / bv, 2), m(nb_cpa, 2), m(excess)),
                       excess, "estimate", group="g-broad", points=deduction(30, excess / kw_total, 0.2),
                       rule="-30 x share of keyword spend / 20%",
                       formula="broad cost - broad conversions x phrase/exact cost per conversion = %s - %s x %s = %s"
                               % (m(bc, 2), fmt_n(bv), m(nb_cpa, 2), m(excess, 2)),
                       evidence=[line],
                       fix="Move budget from broad keywords to phrase or exact versions of the searches that "
                           "convert, or keep broad only where Smart Bidding has enough conversions to steer it.")
            else:
                au.passed(P, A, line)
        else:
            au.cannot(P, A, "match types (the keywords report has no Match type column)")

    # ---- Bidding & budget
    A = "Bidding & budget"
    # Search terms alone hide part of each campaign's spend, so campaign costs aren't compared from them.
    conv_camps = [c for c in nonbrand if c["conversions"] >= 2] if camp_from != "search_terms" else []
    if bench and len(conv_camps) >= 2:
        au.ran(P, A, "cost per conversion spread between campaigns")
        over = sorted([c for c in conv_camps if c["cpa"] > 1.25 * bench],
                      key=lambda c: -(c["cost"] - c["conversions"] * bench))
        winners = [c for c in conv_camps if c["cpa"] <= bench and (c["lost_is_budget"] or 0) >= 0.10]
        best = min(conv_camps, key=lambda c: c["cpa"])
        if over:
            excess = sum(c["cost"] - c["conversions"] * bench for c in over)
            fix = "Lower budgets or bids on these campaigns, or check whether their conversions are worth more."
            if winners:
                fix += " Move the money to %s, which %s below %s and %s %s of impressions to budget." % (
                    " and ".join('"%s"' % c["name"] for c in winners), verb(winners, "converts", "convert"),
                    cut_txt, verb(winners, "loses", "lose"),
                    " and ".join("%.0f%%" % (100 * c["lost_is_budget"]) for c in winners))
            au.add(P, A, "G-BID-CPA",
                   "%s %s more than 1.25x the benchmark (%s) per conversion. Estimate: %s more than "
                   "the same conversions would have cost at the benchmark." % (count(len(over), "campaign"),
                                                                               verb(over, "pays", "pay"), cut_txt,
                                                                               m(excess)),
                   excess, "estimate", group="g-cpa", points=deduction(50, excess / total_cost, 0.25),
                   rule="-50 x share of spend / 25%",
                   formula="; ".join("%s: %s - %s x %s = %s" % (
                       c["name"], m(c["cost"], 2), fmt_n(c["conversions"]), m(bench, 2),
                       m(c["cost"] - c["conversions"] * bench, 2)) for c in over),
                   evidence=["%s: %s per conversion (%s conversions)" % (c["name"], m(c["cpa"], 2),
                                                                         fmt_n(c["conversions"])) for c in over]
                   + ["Lowest: %s at %s per conversion." % (best["name"], m(best["cpa"], 2))]
                   + (["Left out of the comparison as brand: %s." % ", ".join(brand_left_out)] if brand_left_out
                      else []),
                   fix=fix)
        else:
            au.passed(P, A, "No converting campaign pays more than 1.25x the benchmark (%s)." % cut_txt)
            for c in winners:
                au.note(P, A, '"%s" converts at %s, below the benchmark, and loses %.0f%% of impressions to budget: '
                              'it can take more money.' % (c["name"], m(c["cpa"], 2), 100 * c["lost_is_budget"]))
    elif camp_from == "search_terms":
        au.needs(P, A, "campaigns report (search terms alone hide part of each campaign's spend)")
    else:
        au.needs(P, A, "two or more non-brand campaigns with conversions to compare")
    targeted = [c for c in camp.values() if c["target_cpa"] and c["conversions"] >= 2]
    if targeted:
        au.ran(P, A, "campaigns against their own target CPA")
        miss = [c for c in targeted if c["cpa"] > 1.3 * c["target_cpa"]]
        if miss:
            excess = sum(c["cost"] - c["conversions"] * c["target_cpa"] for c in miss)
            au.add(P, A, "G-BID-TARGET",
                   "%s %s by more than 30%%. Estimate: %s above target."
                   % (count(len(miss), "campaign"),
                      verb(miss, "misses its own target CPA", "miss their own target CPA"), m(excess)),
                   excess, "estimate", group="g-cpa", points=deduction(50, excess / total_cost, 0.25),
                   rule="-50 x share of spend / 25% (counted once with the spread check)",
                   formula="; ".join("%s: %s - %s x %s = %s" % (c["name"], m(c["cost"], 2), fmt_n(c["conversions"]),
                                                                 m(c["target_cpa"], 2),
                                                                 m(c["cost"] - c["conversions"] * c["target_cpa"], 2))
                                     for c in miss),
                   fix="Check that the target is realistic and that the conversions counted are the right ones; "
                       "if both are, lower the budget until the campaign hits its target.")
        else:
            au.passed(P, A, "Every campaign with a target CPA is within 30% of it.")
    smart = [c for c in camp.values() if any(s in (c["bid_strategy"] or "").lower() for s in SMART)]
    if smart and days:
        au.ran(P, A, "conversion volume behind Smart Bidding")
        thin = [c for c in smart if c["conversions"] / days * 30 < 15]
        if thin:
            exp = sum(c["cost"] for c in thin)
            au.add(P, A, "G-BID-VOLUME",
                   "%s runs through %d Smart Bidding campaign%s with fewer than 15 conversions a month to learn "
                   "from." % (m(exp), len(thin), plural(thin)),
                   exp, "exposed", group="g-volume", points=deduction(15, exp / total_cost, 0.5),
                   rule="-15 x share of spend / 50%",
                   evidence=["%s (%s): %.1f conversions a month" % (c["name"], c["bid_strategy"],
                                                                    c["conversions"] / days * 30) for c in thin],
                   fix="Google sets no hard minimum, but with this little data the strategy guesses. Merge "
                       "campaigns so one strategy learns from more conversions, or use Maximize clicks with a bid "
                       "limit until volume builds.")
        else:
            au.passed(P, A, "Every Smart Bidding campaign has 15 or more conversions a month.")
    elif smart:
        au.cannot(P, A, "conversion volume behind Smart Bidding (date range unknown; pass --days)")
    if not have["campaigns"]:
        au.needs(P, A, "campaigns report with Bid strategy type and Search lost IS (budget) columns")
    au.cannot(P, A, "bid adjustments, device, location and schedule performance, and auction insights")

    # ---- Structure
    A = "Structure"
    if have["ads"]:
        au.ran(P, A, "ad groups with a single ad")
        groups = agg([r for r in rows["ads"] if (r["cost"] or 0) > 0 or (r["impressions"] or 0) > 0],
                     lambda r: (r["campaign"], r["ad_group"]))
        ads_total = sum(g["cost"] for g in groups.values())
        single = sorted([(k, g) for k, g in groups.items() if len(g["rows"]) == 1], key=lambda kg: -kg[1]["cost"])
        if single:
            exp = sum(g["cost"] for _, g in single)
            au.add(P, A, "G-STRUCT-ONE-AD",
                   "%s runs through %d ad group%s with only one ad, so there is nothing to compare it against."
                   % (m(exp), len(single), plural(single)),
                   exp, "exposed", group="g-one-ad", points=deduction(15, exp / ads_total if ads_total else 0, 0.5),
                   rule="-15 x share of ad spend / 50%",
                   evidence=["%s > %s: %s" % (k[0], k[1], m(g["cost"], 2)) for k, g in single[:o.top]],
                   fix="Add a second responsive search ad with a different angle to each of these ad groups "
                       "(Google allows three).")
        else:
            au.passed(P, A, "Every ad group that served has two or more ads.")
    if have["keywords"]:
        au.ran(P, A, "the same keyword in several ad groups")
        by = {}
        for r in rows["keywords"]:
            by.setdefault((plain_keyword(r["keyword"]), r["match"]), []).append(r)
        dups = [(k, rs) for k, rs in by.items() if len({(r["campaign"], r["ad_group"]) for r in rs}) > 1]
        kw_total = sum(r["cost"] for r in rows["keywords"])
        if dups:
            exp = sum(r["cost"] for _, rs in dups for r in rs)
            au.add(P, A, "G-STRUCT-DUPLICATES",
                   "%s %s in more than one ad group (%s of spend): copies compete in the same auctions "
                   "and split their data." % (count(len(dups), "keyword"), verb(dups, "sits", "sit"), m(exp)),
                   exp, "exposed", group="g-dups", points=deduction(15, exp / kw_total if kw_total else 0, 0.2),
                   rule="-15 x share of keyword spend / 20%",
                   evidence=["%s (%s): %s" % (k[0], k[1] or "?", ", ".join(sorted({"%s > %s" % (r["campaign"],
                                                                                              r["ad_group"])
                                                                                     for r in rs})))
                             for k, rs in dups[:o.top]],
                   fix="Keep each keyword in the one ad group whose ads and landing page fit it best and pause "
                       "the copies.")
        else:
            au.passed(P, A, "No keyword appears in more than one ad group.")
        idle = [r for r in rows["keywords"] if r["impressions"] is not None and r["impressions"] == 0]
        if idle:
            au.note(P, A, "%d keyword%s had no impressions in this period: clutter, not cost."
                    % (len(idle), plural(idle)))
    if not have["ads"] and not have["keywords"]:
        au.needs(P, A, "keywords report and ads report")
    if total_cost and len(camp) > 1:
        top = max(camp.values(), key=lambda c: c["cost"])
        au.note(P, A, '"%s" takes %.0f%% of the spend%s.' % (
            top["name"], 100 * top["cost"] / total_cost,
            ", at %s per conversion" % m(top["cpa"], 2) if top["cpa"] else " with no conversions"))

    # ---- Creative
    A = "Creative"
    if have["ads"]:
        ads = [r for r in rows["ads"] if (r["cost"] or 0) > 0 or (r["impressions"] or 0) > 0]
        ads_total = sum(r["cost"] for r in ads)
        groups = agg(ads, lambda r: (r["campaign"], r["ad_group"]))
        if bench:
            au.ran(P, A, "ads with zero conversions beside ads that convert")
            dead = []
            for k, g in groups.items():
                if any(r["conversions"] > 0 for r in g["rows"]):
                    dead += [r for r in g["rows"] if r["conversions"] == 0 and r["cost"] >= bench]
            if dead:
                w = sum(r["cost"] for r in dead)
                au.add(P, A, "G-AD-DEAD",
                       "%s on %d ad%s that never converted while another ad in the same ad group did."
                       % (m(w), len(dead), plural(dead)),
                       w, "wasted", group="g-ad-dead", points=deduction(25, w / ads_total if ads_total else 0, 0.15),
                       rule="-25 x share of ad spend / 15%",
                       evidence=["%s > %s, ad %s: %s, 0 conversions" % (r["campaign"], r["ad_group"], r["ad_id"],
                                                                         m(r["cost"], 2)) for r in dead[:o.top]],
                       fix="Pause these ads; the other ad in the same ad group converts on the same traffic.")
            else:
                au.passed(P, A, "No ad past the cut-off sits at zero conversions beside one that converts.")
        if any(r["ad_strength"] for r in ads):
            au.ran(P, A, "ad strength")
            poor = [r for r in ads if r["ad_strength"] == "poor"]
            avg_ = [r for r in ads if r["ad_strength"] == "average"]
            pc, ac = sum(r["cost"] for r in poor), sum(r["cost"] for r in avg_)
            if poor or avg_:
                au.add(P, A, "G-AD-STRENGTH",
                       "%s runs on ads with Poor ad strength and %s on Average." % (m(pc), m(ac)),
                       pc + ac, "exposed", group="g-strength",
                       points=deduction(20, pc / ads_total, 0.3) + deduction(10, ac / ads_total, 0.5),
                       rule="-20 x Poor share / 30%, -10 x Average share / 50%",
                       evidence=["%s > %s, ad %s: %s, %s" % (r["campaign"], r["ad_group"], r["ad_id"],
                                                              r["ad_strength"].capitalize(), m(r["cost"], 2))
                                 for r in poor + avg_],
                       fix="Add distinct headlines and descriptions (the service, the place, the offer, a reason to "
                           "choose you) until ad strength reads Good or Excellent.")
            else:
                au.passed(P, A, "No ad with spend has Poor or Average ad strength.")
        rsa = [r for r in ads if r["headlines"] is not None and
               (not r["ad_type"] or "responsive search" in r["ad_type"].lower() or
                "responsive_search" in r["ad_type"].lower())]
        if rsa:
            au.ran(P, A, "headlines per responsive search ad")
            few = [r for r in rsa if r["headlines"] < 8]
            if few:
                exp = sum(r["cost"] for r in few)
                au.add(P, A, "G-AD-HEADLINES",
                       "%s %s fewer than 8 headlines (%s of spend); Google allows 15."
                       % (count(len(few), "responsive search ad"), verb(few, "has", "have"), m(exp)),
                       exp, "exposed", group="g-headlines", points=deduction(15, exp / ads_total, 0.5),
                       rule="-15 x share of ad spend / 50%",
                       evidence=["%s > %s, ad %s: %d headlines" % (r["campaign"], r["ad_group"], r["ad_id"],
                                                                     r["headlines"]) for r in few[:o.top]],
                       fix="Fill these ads up to at least 8 distinct headlines.")
            else:
                au.passed(P, A, "Every responsive search ad has 8 or more headlines.")
        multi = {k: g for k, g in groups.items() if len(g["rows"]) >= 2 and g["impressions"]}
        if multi:
            au.ran(P, A, "click rate against the other ads in the ad group")
            low = []
            for k, g in multi.items():
                g_ctr = (g["clicks"] or 0) / g["impressions"]
                low += [r for r in g["rows"] if (r["impressions"] or 0) >= 500
                        and (r["clicks"] or 0) / r["impressions"] < 0.5 * g_ctr]
            if low:
                exp = sum(r["cost"] for r in low)
                au.add(P, A, "G-AD-CTR",
                       "%s %s less than half the click rate of %s ad group (%s of spend)."
                       % (count(len(low), "ad"), verb(low, "gets", "get"), verb(low, "its", "their"), m(exp)),
                       exp, "exposed", group="g-ctr", points=deduction(10, exp / ads_total, 0.3),
                       rule="-10 x share of ad spend / 30%",
                       evidence=["%s > %s, ad %s: %.1f%% click rate" % (r["campaign"], r["ad_group"], r["ad_id"],
                                                                         100 * r["clicks"] / r["impressions"])
                                 for r in low[:o.top]],
                       fix="Rewrite or pause these ads: the same keywords bring the other ads twice their clicks.")
            else:
                au.passed(P, A, "No ad gets less than half the click rate of its ad group.")
    if have["keywords"] and any(r["quality_score"] is not None for r in rows["keywords"]):
        au.ran(P, A, "Quality Score")
        kw_total = sum(r["cost"] for r in rows["keywords"])
        low = [r for r in rows["keywords"] if r["quality_score"] is not None and r["quality_score"] <= 4
               and r["cost"] > 0]
        if low:
            exp = sum(r["cost"] for r in low)
            au.add(P, A, "G-AD-QS",
                   "%s runs through %d keyword%s with a Quality Score of 4 or less, which raises what each click "
                   "costs." % (m(exp), len(low), plural(low)),
                   exp, "exposed", group="g-qs", points=deduction(20, exp / kw_total if kw_total else 0, 0.3),
                   rule="-20 x share of keyword spend / 30%",
                   evidence=["%s (%s): Quality Score %d, %s" % (r["keyword"], r["campaign"], r["quality_score"],
                                                                 m(r["cost"], 2))
                             for r in sorted(low, key=lambda r: -r["cost"])[:o.top]],
                   fix="Check each keyword's ad relevance and landing page experience (Quality Score columns) and "
                       "move it to an ad group whose ads and page match it.")
        else:
            au.passed(P, A, "No keyword with spend has a Quality Score below 5.")
    if not have["ads"]:
        au.needs(P, A, "ads report with the Ad strength column")
    au.cannot(P, A, "what the ads say, their landing pages, and assets such as sitelinks and images")
    return ctx


def result_class(t):
    t = (t or "").lower().strip()
    if not t or t in EMPTY:
        return "unknown"
    if any(n in t for n in NONCONV_RESULTS):
        return "other"
    return "conversion"


def result_label(t):
    t = (t or "").strip()
    known = {"lead_grouped": "Meta form leads", "fb_pixel_lead": "website leads",
             "fb_pixel_purchase": "website purchases", "link_click": "link clicks",
             "landing_page_view": "landing page views", "messaging_conversation_started": "conversations started",
             "fb_pixel_complete_registration": "registrations"}
    for k, v in known.items():
        if k in t.lower():
            return v
    return t or "results (type not in the export)"


def meta_audit(au, srcs, cur):
    o = au.opts
    P = "meta"
    rows = [r for s in srcs for r in s["rows"]]
    has = {k: any(s["has"].get(k) for s in srcs) for k in M_COLS}
    level = "ad" if any(r["ad"] for r in rows) else "ad set" if any(r["adset"] for r in rows) else "campaign"
    set_key = (lambda r: (r["campaign"], r["adset"])) if has["adset"] else (lambda r: (r["campaign"],))
    fine_key = {"ad": lambda r: (r["campaign"], r["adset"], r["ad"]), "ad set": set_key,
                "campaign": lambda r: (r["campaign"],)}[level]
    m = lambda v, d=0: money(v, cur, d)
    # Rows with no results often have a blank Result indicator. They take the type their campaign
    # optimises for, or failing that the account's main type, so zero-result ad sets are still judged.
    by_campaign, overall = {}, {}
    for r in rows:
        if r["result_type"]:
            t = by_campaign.setdefault(r["campaign"], {})
            t[r["result_type"]] = t.get(r["result_type"], 0) + r["spend"]
            overall[r["result_type"]] = overall.get(r["result_type"], 0) + r["spend"]
    main_type = max([t for t in overall if result_class(t) == "conversion"] or [""], key=lambda t: overall.get(t, 0))

    def type_of(e, campaign):
        known = {t: s for t, s in e["types"].items() if t}
        if known:
            return max(known, key=known.get)
        camp_types = by_campaign.get(campaign)
        return max(camp_types, key=camp_types.get) if camp_types else main_type

    def build(key):
        out = {}
        for r in rows:
            e = out.setdefault(key(r), {"key": key(r), "spend": 0.0, "results": 0.0, "impressions": 0.0,
                                         "link_clicks": 0.0, "types": {}, "periods": {}, "children": set(),
                                         "child_spend": {}, "child_results": {}})
            e["spend"] += r["spend"]
            e["results"] += r["results"]
            e["impressions"] += r["impressions"] or 0
            e["link_clicks"] += r["link_clicks"] or 0
            e["types"][r["result_type"]] = e["types"].get(r["result_type"], 0) + r["spend"]
            p = e["periods"].setdefault(r["start"] or "all", {"spend": 0.0, "results": 0.0, "freq": []})
            p["spend"] += r["spend"]
            p["results"] += r["results"]
            f = r["frequency"] if r["frequency"] else ((r["impressions"] / r["reach"]) if r["reach"] else None)
            if f:
                p["freq"].append(f)
            c = fine_key(r)
            e["children"].add(c)
            e["child_spend"][c] = e["child_spend"].get(c, 0) + r["spend"]
            e["child_results"][c] = e["child_results"].get(c, 0) + r["results"]
        for e in out.values():
            e["type"] = type_of(e, e["key"][0])
            e["class"] = result_class(e["type"])
            e["name"] = " > ".join(n for n in e["key"] if n)
        return out

    sets = build(set_key)
    fine = build(fine_key)
    total = sum(e["spend"] for e in sets.values())
    conv_sets = [e for e in sets.values() if e["class"] != "other"]
    conv_spend = sum(e["spend"] for e in conv_sets)
    conv_results = sum(e["results"] for e in conv_sets)
    # Benchmarks per result type: a form lead and a website purchase aren't the same thing.
    groups = {}
    for e in conv_sets:
        g = groups.setdefault(e["type"], {"spend": 0.0, "results": 0.0, "sets": []})
        g["spend"] += e["spend"]
        g["results"] += e["results"]
        g["sets"].append(e)
    for t, g in groups.items():
        if o.meta_target_cpa:
            g["bench"], g["src"] = float(o.meta_target_cpa), "your target cost per result"
        elif g["results"]:
            g["bench"], g["src"] = g["spend"] / g["results"], "the account's average for this result type"
        else:
            g["bench"], g["src"] = None, "none"
    days = next((s["period"]["days"] for s in srcs if s.get("period")), None) or o.days
    by_week = any(len(e["periods"]) > 1 for e in fine.values())
    ctx = {"spend": r2(total), "results": r2(conv_results), "currency": cur, "level": level,
           "weekly": by_week, "days": days,
           "periods": [s["period"] for s in srcs if s.get("period")],
           "benchmarks": [{"result_type": t, "label": result_label(t), "benchmark": r2(g["bench"]) if g["bench"]
                           else None, "source": g["src"]} for t, g in groups.items()]}

    # ---- Tracking & goals
    A = "Tracking & goals"
    au.ran(P, A, "results recorded")
    if conv_spend > 0 and conv_results == 0:
        au.add(P, A, "M-TRACK-NONE",
               "No results recorded on %s of Meta spend aimed at leads or sales%s." % (m(conv_spend), over_days(days)),
               conv_spend, "exposed", tier=0, points=100, rule="no results at all: -100",
               fix="Open Events Manager and check that the event these ad sets optimise for receives events from "
                   "the Pixel or the Conversions API. Until it does, Meta is optimising blind.")
    elif conv_spend > 0:
        au.passed(P, A, "%s results recorded on %s of spend aimed at leads or sales." % (fmt_n(conv_results),
                                                                                          m(conv_spend)))
    other = [e for e in sets.values() if e["class"] == "other"]
    if has["result_type"]:
        au.ran(P, A, "what the campaigns optimise for")
        if other:
            exp = sum(e["spend"] for e in other)
            au.add(P, A, "M-TRACK-GOAL",
                   "%s (%.0f%% of Meta spend) went to ad sets optimised for clicks, views or reach, not leads or "
                   "sales." % (m(exp), 100 * exp / total if total else 0),
                   exp, "exposed", group="m-goal", points=deduction(40, exp / total if total else 0, 0.5),
                   rule="-40 x share of Meta spend / 50%",
                   evidence=["%s: %s on %s" % (e["name"], m(e["spend"], 2), result_label(e["type"])) for e in other],
                   fix="If these campaigns are meant to bring customers, switch them to a Leads or Sales objective. "
                       "If they're for reach or traffic on purpose, judge them on that and keep them out of "
                       "cost-per-lead comparisons.")
        else:
            au.passed(P, A, "Every ad set optimises for a lead or sale type of result.")
    else:
        au.cannot(P, A, "what each campaign optimises for (no Result indicator column)")
    attrib = sorted({r["attribution"] for r in rows if r["attribution"]})
    if len(attrib) > 1:
        au.note(P, A, "Ad sets use different attribution settings (%s), so their results aren't counted the same "
                      "way." % "; ".join(attrib))
    au.cannot(P, A, "Pixel and Conversions API setup, event match quality, deduplication and domain verification")

    # ---- Wasted spend
    A = "Wasted spend"
    if conv_results > 0:
        au.ran(P, A, "ad sets with spend and zero results")
        zero = sorted([e for e in conv_sets if e["results"] == 0 and groups[e["type"]]["bench"]
                       and e["spend"] >= groups[e["type"]]["bench"]], key=lambda e: -e["spend"])
        if zero:
            w = sum(e["spend"] for e in zero)
            au.add(P, A, "M-WASTE-SETS",
                   "%s on %s that %sspent more than a result costs elsewhere in the account and got none%s."
                   % (m(w), count(len(zero), "ad set" if has["adset"] else "campaign"), each(zero), over_days(days)),
                   w, "wasted", group="m-zero", points=deduction(80, w / conv_spend, 0.30),
                   rule="-80 x share of lead/sale spend / 30%",
                   evidence=["%s: %s, 0 %s (cut-off %s)" % (e["name"], m(e["spend"], 2), result_label(e["type"]),
                                                             m(groups[e["type"]]["bench"], 2)) for e in zero],
                   items=[{"name": e["name"], "spend": r2(e["spend"])} for e in zero],
                   fix="Pause these ad sets, or change the audience and the creative before spending more.")
        else:
            au.passed(P, A, "No ad set spent past the cut-off without a result.")
    else:
        au.needs(P, A, "recorded results, to tell waste from results")

    # ---- Frequency & fatigue
    A = "Frequency & fatigue"
    if has["frequency"] or has["reach"]:
        au.ran(P, A, "frequency per %s" % level)
        what = level
        tired, hot = [], []
        for e in fine.values():
            ps = [e["periods"][k] for k in sorted(e["periods"])]
            freqs = [max(p["freq"]) for p in ps if p["freq"]]
            if not freqs:
                continue
            if by_week and len(ps) >= 2:
                half = len(ps) // 2
                a, b = ps[:half], ps[half:]
                sa, ra = sum(p["spend"] for p in a), sum(p["results"] for p in a)
                sb, rb = sum(p["spend"] for p in b), sum(p["results"] for p in b)
                latest = freqs[-1]
                if latest >= o.max_frequency:
                    hot.append((e, latest))
                    if ra > 0 and e["class"] != "other":
                        before = sa / ra
                        after = sb / rb if rb else None
                        if after is None or after >= 1.25 * before:
                            tired.append((e, latest, freqs[0], before, after, sb, rb))
            elif max(freqs) >= o.max_frequency:
                hot.append((e, max(freqs)))
        if tired:
            est = sum(sb - rb * before for e, _, _, before, _, sb, rb in tired)
            au.add(P, A, "M-FATIGUE",
                   "%d %s%s reached a frequency of %s or more while the cost per result rose. Estimate: %s more "
                   "in the second half of the period than at first-half cost." % (
                       len(tired), what, plural(tired), fmt_n(o.max_frequency), m(est)),
                   est, "estimate", group="m-freq", points=deduction(40, est / total, 0.15),
                   rule="-40 x share of Meta spend / 15%",
                   formula="; ".join("%s: %s - %s x %s = %s" % (e["name"], m(sb, 2), fmt_n(rb), m(before, 2),
                                                                 m(sb - rb * before, 2))
                                     for e, _, _, before, _, sb, rb in tired)
                   + " (second-half spend - second-half results x first-half cost per result)",
                   evidence=["%s: frequency %s -> %s a week, cost per result %s -> %s" % (
                       e["name"], fmt_n(first), fmt_n(latest), m(before, 2), m(after, 2) if after else "no results")
                       for e, latest, first, before, after, _, _ in tired],
                   fix="Refresh the creative (new image or video, new opening line) or widen the audience: the same "
                       "people keep seeing the same ad and it costs more each week.")
        tired_keys = {t[0]["key"] for t in tired}
        hot_only = [(e, f) for e, f in hot if e["key"] not in tired_keys]
        if hot_only:
            exp = sum(e["spend"] for e, _ in hot_only)
            au.add(P, A, "M-FREQUENCY",
                   "%s runs on %d %s%s shown %s or more times per person%s." % (
                       m(exp), len(hot_only), what, plural(hot_only), fmt_n(o.max_frequency),
                       " in a week" if by_week else ""),
                   exp, "exposed", group="m-freq", points=deduction(25, exp / total, 0.4),
                   rule="-25 x share of Meta spend / 40%",
                   evidence=["%s: frequency %s, %s" % (e["name"], fmt_n(f), m(e["spend"], 2)) for e, f in hot_only],
                   fix=("Watch the cost per result on these; if it rises, refresh the creative or widen the audience."
                        if by_week else "Export again with Breakdown > By time > Week to see whether their cost "
                                        "per result is rising; if it is, refresh the creative or widen the audience."))
        if not tired and not hot_only:
            au.passed(P, A, "No %s reaches a frequency of %s." % (what, fmt_n(o.max_frequency)))
        if not by_week:
            au.cannot(P, A, "whether cost rises as frequency climbs (export with Breakdown > By time > Week)")
    else:
        au.needs(P, A, "Frequency or Reach column in the Meta export")

    # ---- Bidding & budget
    A = "Bidding & budget"
    spread = []
    ran = False
    for t, g in groups.items():
        cands = [e for e in g["sets"] if e["results"] >= 2]
        if g["bench"] and len(cands) >= 2:
            ran = True
            spread += [(e, g["bench"]) for e in cands if e["spend"] / e["results"] > 1.25 * g["bench"]]
    if ran:
        au.ran(P, A, "cost per result spread between ad sets")
        if spread:
            excess = sum(e["spend"] - e["results"] * b for e, b in spread)
            au.add(P, A, "M-BID-CPA",
                   "%s %s more than 1.25x the account's cost per result. Estimate: %s more than the same "
                   "results would have cost at the account average." % (count(len(spread), "ad set"),
                                                                         verb(spread, "pays", "pay"), m(excess)),
                   excess, "estimate", group="m-cpa", points=deduction(50, excess / conv_spend, 0.25),
                   rule="-50 x share of lead/sale spend / 25%",
                   formula="; ".join("%s: %s - %s x %s = %s" % (e["name"], m(e["spend"], 2), fmt_n(e["results"]),
                                                                 m(b, 2), m(e["spend"] - e["results"] * b, 2))
                                     for e, b in spread),
                   evidence=["%s: %s per %s (%s results)" % (e["name"], m(e["spend"] / e["results"], 2),
                                                              result_label(e["type"]), fmt_n(e["results"]))
                             for e, _ in spread],
                   fix="Move budget from these ad sets to the ones getting results below the average, or cut "
                       "their budgets.")
        else:
            au.passed(P, A, "No ad set pays more than 1.25x the account's cost per result.")
    else:
        au.needs(P, A, "two or more ad sets with results of the same type to compare")
    au.cannot(P, A, "bid strategy, budget settings and placements (not in the export)")

    # ---- Structure
    A = "Structure"
    if days and has["adset"]:
        au.ran(P, A, "results per ad set per week (learning phase)")
        thin = []
        for t, g in groups.items():
            if len(g["sets"]) >= 2:
                thin += [e for e in g["sets"] if e["results"] / days * 7 < 50]
        if thin:
            exp = sum(e["spend"] for e in thin)
            weekly = sum(e["results"] for e in thin) / days * 7
            au.add(P, A, "M-STRUCT-SPLIT",
                   "%s is split across %d ad sets that each get fewer than 50 results a week, the volume Meta "
                   "says an ad set needs to leave the learning phase. Together they get %s a week."
                   % (m(exp), len(thin), fmt_n(round(weekly, 1))),
                   exp, "exposed", group="m-split", points=deduction(20, exp / conv_spend if conv_spend else 0, 0.6),
                   rule="-20 x share of lead/sale spend / 60%",
                   evidence=["%s: %.1f %s a week" % (e["name"], e["results"] / days * 7, result_label(e["type"]))
                             for e in thin],
                   fix="Merge ad sets that chase the same result into fewer, so each learns from more results; "
                       "Advantage+ audience and a campaign budget make that easier.")
        else:
            au.passed(P, A, "No result type is split across ad sets that each get under 50 results a week.")
    elif not has["adset"]:
        au.needs(P, A, "Meta export at ad set or ad level")
    else:
        au.cannot(P, A, "results per week (date range unknown; pass --days)")

    # ---- Creative
    A = "Creative"
    if level == "ad":
        au.ran(P, A, "ads per ad set")
        single = [e for e in sets.values() if len([c for c, s in e["child_spend"].items() if s > 0]) == 1
                  and e["spend"] > 0]
        if single:
            exp = sum(e["spend"] for e in single)
            au.add(P, A, "M-AD-ONE",
                   "%s runs through %d ad set%s with only one ad, so Meta has nothing to choose between."
                   % (m(exp), len(single), plural(single)),
                   exp, "exposed", group="m-one-ad", points=deduction(15, exp / total, 0.5),
                   rule="-15 x share of Meta spend / 50%",
                   evidence=["%s: %s" % (e["name"], m(e["spend"], 2)) for e in single],
                   fix="Add two or three more ads to each, different angles rather than small edits.")
        else:
            au.passed(P, A, "Every ad set with spend runs two or more ads.")
        au.ran(P, A, "ads with zero results beside ads that get results")
        dead = []
        for e in conv_sets:
            b = groups[e["type"]]["bench"]
            if b and any(r > 0 for r in e["child_results"].values()):
                dead += [(c, s) for c, s in e["child_spend"].items() if e["child_results"][c] == 0 and s >= b]
        if dead:
            w = sum(s for _, s in dead)
            au.add(P, A, "M-AD-DEAD",
                   "%s on %d ad%s with zero results while another ad in the same ad set gets them."
                   % (m(w), len(dead), plural(dead)),
                   w, "wasted", group="m-ad-dead", points=deduction(25, w / total, 0.15),
                   rule="-25 x share of Meta spend / 15%",
                   evidence=["%s: %s" % (" > ".join(n for n in c if n), m(s, 2)) for c, s in dead],
                   fix="Pause these ads; the other ads in the same ad set get results from the same audience.")
        else:
            au.passed(P, A, "No ad past the cut-off sits at zero results beside one that converts.")
        if has["link_clicks"]:
            au.ran(P, A, "link click rate against the rest of the ad set")
            low = []
            for e in sets.values():
                kids = [f for f in fine.values() if f["key"][:len(e["key"])] == e["key"] and f["impressions"]]
                if len(kids) < 2 or not e["impressions"]:
                    continue
                ctr = e["link_clicks"] / e["impressions"]
                low += [f for f in kids if f["impressions"] >= 1000 and f["link_clicks"] / f["impressions"] < 0.5 * ctr]
            if low:
                exp = sum(f["spend"] for f in low)
                au.add(P, A, "M-AD-CTR",
                       "%s %s less than half the link click rate of %s ad set (%s of spend)."
                       % (count(len(low), "ad"), verb(low, "gets", "get"), verb(low, "its", "their"), m(exp)),
                       exp, "exposed", group="m-ctr", points=deduction(10, exp / total, 0.3),
                       rule="-10 x share of Meta spend / 30%",
                       evidence=["%s: %.2f%% link click rate" % (f["name"], 100 * f["link_clicks"] / f["impressions"])
                                 for f in low],
                       fix="Replace these ads with new angles; the audience clicks the other ads far more.")
            else:
                au.passed(P, A, "No ad gets less than half the link click rate of its ad set.")
    else:
        au.needs(P, A, "Meta export at ad level (Ads tab)")
    au.cannot(P, A, "the images and videos themselves, hook rate and placements")
    return ctx


def over_days(days):
    return " over %d days" % days if days else ""


def plural(seq):
    return "" if len(seq) == 1 else "s"


def count(n, word, many=None):
    return "%d %s" % (n, word if n == 1 else (many or word + "s"))


def each(seq):
    return "" if len(seq) == 1 else "each "


def verb(seq, one, many):
    return one if len(seq) == 1 else many


def fmt_n(v):
    v = float(v)
    return ("%d" % v) if v == int(v) else ("%.2f" % v).rstrip("0").rstrip(".")


SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£"}


def money(v, cur, dec=0):
    if v is None:
        return "?"
    text = format(v, ",.%df" % dec)
    if cur in SYMBOLS:
        return SYMBOLS[cur] + text
    return ("%s %s" % (cur, text)).strip()


def verdict_for(score):
    if score >= 80:
        return "in good shape: a few leaks to close"
    if score >= 60:
        return "workable, with clear leaks"
    if score >= 40:
        return "losing real money"
    return "needs a rebuild"


def audit(sources, target_cpa=None, meta_target_cpa=None, brand=(), days=None, max_frequency=3.5, top=10,
          currency=None):
    class O:
        pass
    o = O()
    o.target_cpa, o.meta_target_cpa, o.brand, o.days = target_cpa, meta_target_cpa, list(brand), days
    o.max_frequency, o.top = max_frequency, top
    if not sources:
        raise ReportError("No files given.")
    au = Audit(o)
    google = [s for s in sources if s["kind"] != "meta"]
    meta = [s for s in sources if s["kind"] == "meta"]
    ctx = {}
    if google:
        gcur = currency or next((s["currency"] for s in google if s["currency"]), "")
        ctx["google"] = google_audit(au, google, gcur)
    if meta:
        mcur = currency or next((s["currency"] for s in meta if s["currency"]), "")
        ctx["meta"] = meta_audit(au, meta, mcur)

    # Scores: each area starts at 100; checks in the same overlap group count once (the largest).
    areas = []
    for (platform, name), a in au.areas.items():
        fs = [f for f in au.findings if f["platform"] == platform and f["area"] == name]
        by_group = {}
        for f in fs:
            by_group[f["group"]] = max(by_group.get(f["group"], 0), f["deduction"])
        score = max(0, 100 - sum(by_group.values())) if a["checks"] else None
        main = max(fs, key=lambda f: f["deduction"]) if fs and any(f["deduction"] for f in fs) else None
        areas.append(dict(a, score=score, main_reason=main["title"] if main else (
            a["passed"][0] if a["passed"] and score is not None else ""), findings=[f["id"] for f in fs]))
    order = {("google", n): i for i, n in enumerate(AREAS_GOOGLE)}
    order.update({("meta", n): 10 + i for i, n in enumerate(AREAS_META)})
    areas.sort(key=lambda a: order.get((a["platform"], a["area"]), 99))
    scored = [a["score"] for a in areas if a["score"] is not None]
    overall = half_up(sum(scored) / len(scored)) if scored else None
    broken = [f for f in au.findings if f["id"] in ("G-TRACK-NONE", "M-TRACK-NONE")]
    if broken and overall is not None:
        overall = min(overall, 30)

    fixes = sorted([f for f in au.findings if f["money"] > 0], key=lambda f: (f["tier"], -f["money"]))
    headline = {}
    for platform in ("google", "meta"):
        fs = [f for f in au.findings if f["platform"] == platform]
        if not fs and platform not in ctx:
            continue
        wasted = {}
        for f in fs:
            if f["money_type"] == "wasted":
                wasted.setdefault(f["group"], []).append(f)
        # Google's zero-conversion checks see the same money at campaign, keyword, search and ad level:
        # the headline takes the largest of them, never their sum.
        overlap = {"google": ("g-zero", "g-search", "g-broad", "g-ad-dead")}.get(platform, ())
        biggest_overlap = max([f for g in overlap for f in wasted.get(g, [])], key=lambda f: f["money"],
                              default=None)
        counted = [biggest_overlap] if biggest_overlap else []
        counted += [f for g, l in wasted.items() if g not in overlap for f in l]
        est = max([f for f in fs if f["money_type"] == "estimate"], key=lambda f: f["money"], default=None)
        headline[platform] = {
            "counted_wasted": r2(sum(f["money"] for f in counted)),
            "counted_from": [f["id"] for f in counted],
            "largest_estimate": r2(est["money"]) if est else 0.0,
            "largest_estimate_from": est["id"] if est else None,
        }
    not_checked = []
    for a in areas:
        for t in a["not_checked"]:
            not_checked.append("%s %s: %s" % (a["platform"].capitalize(), a["area"].lower(), t))
    return {
        "sources": [{"path": s["path"], "kind": s["kind"], "label": s["label"], "rows": len(s["rows"]),
                     "currency": s["currency"], "decimal": s["decimal"], "period": s.get("period"),
                     "report_lines": s["preamble"], "total_rows_skipped": s["total_rows_skipped"],
                     "excluded_rows_cost": r2(s["excluded_cost"])} for s in sources],
        "settings": {"target_cpa": target_cpa, "meta_target_cpa": meta_target_cpa, "brand": list(brand),
                     "max_frequency": max_frequency},
        "context": ctx,
        "verdict": {"score": overall, "label": ("fix tracking first" if broken else verdict_for(overall))
                    if overall is not None else "not scored", "tracking_broken": bool(broken),
                    "headline": headline},
        "areas": areas,
        "findings": au.findings,
        "fixes": [f["id"] for f in fixes],
        "notes": au.notes,
        "not_checked": not_checked,
    }


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def first_sentence(text):
    m = re.match(r"(.+?\.)(\s|$)", text or "")
    return m.group(1) if m else (text or "")


SHORT = {
    "G-TRACK-NONE": "spend with no conversion recorded", "G-WASTE-CAMPAIGNS": "campaigns with no conversions",
    "G-WASTE-KEYWORDS": "keywords past the cut-off", "G-SEARCH-PAST": "searches past the cut-off",
    "G-SEARCH-WORDS": "recurring non-converting words", "G-BROAD": "broad match against phrase and exact",
    "G-BID-CPA": "campaigns above the benchmark cost per conversion", "G-BID-TARGET": "campaigns above their target",
    "G-AD-DEAD": "ads that never converted beside ads that did", "M-TRACK-NONE": "spend with no result recorded",
    "M-WASTE-SETS": "ad sets with no results", "M-AD-DEAD": "ads with no results beside ads that get them",
    "M-BID-CPA": "ad sets above the average cost per result", "M-FATIGUE": "high frequency with rising cost",
}

MONEY_LABEL = {"wasted": "counted, zero conversions", "estimate": "estimate", "exposed": "spend affected"}


def markdown(res, top=7):
    out = []
    ctx = res["context"]
    cur = {p: ctx[p]["currency"] for p in ctx}
    m = lambda p, v, d=0: money(v, cur.get(p, ""), d)
    name = {"google": "Google", "meta": "Meta"}
    out.append("# Ad account audit")
    out.append("")
    for s in res["sources"]:
        per = s["period"]
        out.append("- %s: `%s`, %d rows%s%s" % (
            s["label"], s["path"].split("/")[-1], s["rows"],
            ", %s to %s (%d days)" % (per["start"], per["end"], per["days"]) if per else ", dates not in the file",
            ", decimal comma" if s["decimal"] == "comma" else ""))
    if "google" in ctx:
        g = ctx["google"]
        out.append("- Google spend %s, %s conversions%s. Cut-off for \"wasted\": %s, %s." % (
            m("google", g["spend"]), fmt_n(g["conversions"]),
            ", %s each" % m("google", g["cpa"], 2) if g["cpa"] else "",
            m("google", g["benchmark"], 2) if g["benchmark"] else "none", g["benchmark_source"]))
    if "meta" in ctx:
        mt = ctx["meta"]
        sources = sorted({b["source"] for b in mt["benchmarks"]})
        out.append("- Meta spend %s at %s level%s. Cut-off for \"wasted\": %s%s." % (
            m("meta", mt["spend"]), mt["level"], ", by week" if mt["weekly"] else "",
            "; ".join("%s for %s" % (m("meta", b["benchmark"], 2) if b["benchmark"] else "none", b["label"])
                      for b in mt["benchmarks"]) or "none", ", " + "; ".join(sources) if sources else ""))
    for n in res["notes"]:
        out.append("- Note: " + n)

    v = res["verdict"]
    fmap = {f["id"]: f for f in res["findings"]}
    out.append("\n## Verdict: %s/100, %s" % (v["score"] if v["score"] is not None else "-", v["label"]))
    for p, h in v["headline"].items():
        spend = ctx[p]["spend"]
        if h["counted_wasted"]:
            out.append("- %s: %s of %s (%.0f%%) counted on spend with zero conversions: %s." % (
                name[p], m(p, h["counted_wasted"]), m(p, spend), 100 * h["counted_wasted"] / spend if spend else 0,
                " + ".join("%s %s" % (SHORT.get(i, i), m(p, fmap[i]["money"])) for i in h["counted_from"])))
        if h["largest_estimate"]:
            out.append("- %s: largest estimate %s, %s (formula below)." % (
                name[p], m(p, h["largest_estimate"]), SHORT.get(h["largest_estimate_from"], "")))

    out.append("\n## Scores")
    out.append("| Platform | Area | Score | Main reason |")
    out.append("|---|---|---|---|")
    for a in res["areas"]:
        reason = first_sentence(a["main_reason"]) or ("needs: " + "; ".join(a["needs"]) if a["needs"] else "")
        out.append("| %s | %s | %s | %s |" % (name[a["platform"]], a["area"],
                                              a["score"] if a["score"] is not None else "not scored",
                                              reason.replace("|", "/")))

    out.append("\n## Top fixes, ranked by money")
    out.append("Broken tracking first, then money counted, then estimates, then spend affected. The same spend can "
               "show up at campaign, keyword and search level, so don't add these amounts together.")
    for i, fid in enumerate(res["fixes"][:top], 1):
        f = fmap[fid]
        out.append("%d. **%s %s: %s** (%s)" % (i, name[f["platform"]], f["area"].lower(),
                                               m(f["platform"], f["money"]), MONEY_LABEL[f["money_type"]]))
        out.append("   %s" % f["title"])
        out.append("   Fix: %s" % f["fix"])
        if f["formula"]:
            out.append("   Formula: %s" % f["formula"])

    out.append("\n## Findings by area")
    for a in res["areas"]:
        out.append("\n### %s %s: %s" % (name[a["platform"]], a["area"].lower(),
                                         a["score"] if a["score"] is not None else "not scored"))
        if a["checks"]:
            out.append("Checked: %s." % "; ".join(a["checks"]))
        for fid in a["findings"]:
            f = fmap[fid]
            pts = " (-%d: %s)" % (f["deduction"], f["rule"]) if f["deduction"] else ""
            out.append("- **%s**%s" % (f["title"], pts))
            for e in f["evidence"][:8]:
                out.append("  - %s" % e)
            if f["formula"] and fid not in res["fixes"][:top]:
                out.append("  - Formula: %s" % f["formula"])
        for p in a["passed"]:
            out.append("- Passed: %s" % p)
        for n in a["notes"]:
            out.append("- Note: %s" % n)
        if a["needs"]:
            out.append("- Not scored without: %s" % "; ".join(a["needs"]))
        for n in a["not_checked"]:
            out.append("- Couldn't check: %s" % n)

    out.append("\n## How the scores work")
    out.append("Each area starts at 100. A failed check takes off points in proportion to the share of spend it "
               "touches, up to its cap (shown beside each finding). Checks that see the same money from different "
               "angles count once, the largest. The overall score is the average of the scored areas, capped at 30 "
               "when no conversions are recorded. Counted amounts come straight from the files; estimates show "
               "their formula.")
    return "\n".join(out) + "\n"


MISSING_HELP = """Which exports to add (each one unlocks more checks):
  campaigns report: %s
  keywords report:  %s
  search terms:     %s
  ads report:       %s
  Meta:             %s""" % (HOW_TO_EXPORT["campaigns"], HOW_TO_EXPORT["keywords"], HOW_TO_EXPORT["search_terms"],
                              HOW_TO_EXPORT["ads"], HOW_TO_EXPORT["meta"])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Audit Google Ads and Meta Ads exports: scores, findings with money "
                                             "counted from the files, and fixes ranked by money.",
                                 epilog=MISSING_HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", help="Google Ads and Meta Ads exports, .csv or .tsv, in any order")
    ap.add_argument("--target-cpa", type=float, help="what one Google conversion may cost; default: the account "
                                                     "average outside brand campaigns")
    ap.add_argument("--meta-target-cpa", type=float, help="what one Meta result may cost; default: the account "
                                                          "average per result type")
    ap.add_argument("--brand", default="", help="comma-separated brand words; campaigns named with them (or "
                                                "'brand') are left out of cost comparisons")
    ap.add_argument("--currency", help="currency code to show when the files don't say")
    ap.add_argument("--days", type=int, help="days covered, when the files don't say")
    ap.add_argument("--max-frequency", type=float, default=3.5, help="frequency treated as high (default 3.5)")
    ap.add_argument("--top", type=int, default=7, help="fixes in the ranked list")
    ap.add_argument("--decimal", choices=["point", "comma"], help="override number format detection")
    ap.add_argument("--format", choices=["md", "json"], default="md")
    ap.add_argument("--json", action="store_true", help="same as --format json")
    a = ap.parse_args(argv)
    try:
        sources = [read_file(p, a.decimal) for p in a.files]
        res = audit(sources, a.target_cpa, a.meta_target_cpa, [b for b in a.brand.split(",") if b.strip()],
                    a.days, a.max_frequency, max(a.top, 10), a.currency)
    except (ReportError, OSError) as e:
        print("ad-account-audit: %s" % e, file=sys.stderr)
        print("\n" + MISSING_HELP, file=sys.stderr)
        return 2
    if a.json or a.format == "json":
        print(json.dumps(res, indent=1, ensure_ascii=False))
    else:
        print(markdown(res, a.top))
    return 0


if __name__ == "__main__":
    sys.exit(main())
