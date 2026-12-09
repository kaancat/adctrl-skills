"""Writes the Harbour Dental fixtures (a made-up clinic) for tests/ad-account-audit/fixtures."""
import csv, io, os, sys

OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)

CAMPAIGNS = [
    # name, type, status, budget, bid strategy, target cpa, clicks, impr, cost, conv, lost IS budget, search IS
    ("Search - Brand", "Search", "Enabled", 10, "Target impression share", None, 380, 1950, 412.30, 41, "< 10%", "92.10%"),
    ("Search - Implants", "Search", "Enabled", 60, "Maximize conversions", None, 610, 8700, 4860.00, 18, "< 10%", "41.30%"),
    ("Search - Emergency Dentist", "Search", "Enabled", 35, "Target CPA", 55, 702, 5000, 2940.50, 49, "38.20%", "47.90%"),
    ("Search - Invisalign", "Search", "Enabled", 25, "Maximize conversions", None, 240, 4300, 1815.20, 0, "12.40%", "35.00%"),
    ("Search - General Dentistry", "Search", "Enabled", 25, "Maximize clicks", None, 515, 8240, 2120.00, 26, "< 10%", "52.60%"),
    ("Performance Max - Whitening", "Performance Max", "Enabled", 16, "Maximize conversions", None, 330, 21400, 1402.00, 7, "--", "--"),
]
API_BID = {"Target impression share": "TARGET_IMPRESSION_SHARE", "Maximize conversions": "MAXIMIZE_CONVERSIONS",
           "Target CPA": "TARGET_CPA", "Maximize clicks": "TARGET_SPEND"}

KEYWORDS = [
    # campaign, ad group, keyword, match, clicks, impr, cost, conv, QS
    ("Search - Brand", "Brand", "harbour dental", "Exact match", 300, 1500, 320.10, 35, 10),
    ("Search - Brand", "Brand", "harbour dental clinic", "Phrase match", 80, 450, 92.20, 6, 9),
    ("Search - Implants", "Implants", "dental implants", "Broad match", 290, 4100, 2410.00, 8, 5),
    ("Search - Implants", "Implants", "dental implant cost", "Phrase match", 140, 1800, 1120.00, 7, 6),
    ("Search - Implants", "Implants", "tooth implant", "Broad match", 95, 1500, 690.00, 0, 4),
    ("Search - Implants", "Implants", "implant dentist near me", "Phrase match", 60, 700, 480.00, 3, 7),
    ("Search - Implants", "Implants", "all on 4 implants", "Broad match", 25, 600, 160.00, 0, 3),
    ("Search - Emergency Dentist", "Emergency", "emergency dentist", "Exact match", 410, 2600, 1690.25, 31, 8),
    ("Search - Emergency Dentist", "Emergency", "emergency dentist near me", "Phrase match", 230, 1500, 1005.75, 17, 8),
    ("Search - Emergency Dentist", "Emergency", "same day dentist", "Broad match", 62, 900, 244.50, 1, 6),
    ("Search - Invisalign", "Invisalign", "invisalign", "Broad match", 150, 3000, 1190.40, 0, 5),
    ("Search - Invisalign", "Invisalign", "invisalign cost", "Phrase match", 70, 900, 512.80, 0, 6),
    ("Search - Invisalign", "Invisalign", "clear aligners", "Broad match", 20, 400, 112.00, 0, 4),
    ("Search - Invisalign", "Invisalign", "invisalign for teens", "Exact match", 0, 0, 0.00, 0, None),
    ("Search - General Dentistry", "General Dentistry", "dentist", "Broad match", 260, 5200, 1030.00, 12, 6),
    ("Search - General Dentistry", "General Dentistry", "dentist near me", "Phrase match", 150, 1900, 640.00, 11, 7),
    ("Search - General Dentistry", "General Dentistry", "dental checkup", "Phrase match", 70, 800, 300.00, 3, 7),
    ("Search - General Dentistry", "Cleaning", "teeth cleaning", "Exact match", 35, 300, 150.00, 0, 7),
    ("Search - General Dentistry", "Cleaning", "dentist near me", "Phrase match", 0, 40, 0.00, 0, 7),
]
API_MATCH = {"Exact match": "EXACT", "Phrase match": "PHRASE", "Broad match": "BROAD"}

TERMS = [
    # term, match type, added/excluded, campaign, ad group, keyword, clicks, impr, cost, conv
    ("harbour dental", "Exact match", "Added", "Search - Brand", "Brand", "harbour dental", 250, 1200, 268.40, 31),
    ("emergency dentist", "Exact match", "Added", "Search - Emergency Dentist", "Emergency", "emergency dentist", 300, 1900, 1240.00, 24),
    ("emergency dentist near me", "Phrase match", "None", "Search - Emergency Dentist", "Emergency", "emergency dentist near me", 180, 1100, 790.20, 14),
    ("dental implants cost", "Phrase match", "None", "Search - Implants", "Implants", "dental implant cost", 90, 1200, 720.00, 5),
    ("dental implants", "Broad match", "None", "Search - Implants", "Implants", "dental implants", 120, 1600, 1010.00, 5),
    ("dental implant jobs", "Broad match", "None", "Search - Implants", "Implants", "dental implants", 18, 300, 151.20, 0),
    ("dental assistant jobs", "Broad match", "None", "Search - General Dentistry", "General Dentistry", "dentist", 22, 400, 96.80, 0),
    ("dentist jobs near me", "Phrase match", "None", "Search - General Dentistry", "General Dentistry", "dentist near me", 15, 250, 66.00, 0),
    ("free dental implants", "Broad match", "None", "Search - Implants", "Implants", "dental implants", 30, 500, 247.50, 0),
    ("free dentist", "Broad match", "None", "Search - General Dentistry", "General Dentistry", "dentist", 25, 450, 110.00, 0),
    ("how to fix a chipped tooth at home", "Broad match", "None", "Search - Emergency Dentist", "Emergency", "same day dentist", 20, 350, 78.00, 0),
    ("invisalign", "Broad match", "Added", "Search - Invisalign", "Invisalign", "invisalign", 80, 1500, 640.00, 0),
    ("invisalign vs braces", "Broad match", "None", "Search - Invisalign", "Invisalign", "invisalign", 25, 400, 198.40, 0),
    ("dentist near me", "Phrase match", "Added", "Search - General Dentistry", "General Dentistry", "dentist near me", 110, 1300, 470.00, 9),
    ("tooth implant price turkey", "Broad match", "None", "Search - Implants", "Implants", "tooth implant", 40, 600, 288.00, 0),
    ("dental checkup", "Phrase match", "Added", "Search - General Dentistry", "General Dentistry", "dental checkup", 40, 500, 171.00, 2),
    ("same day dentist", "Broad match", "Added", "Search - Emergency Dentist", "Emergency", "same day dentist", 22, 300, 88.00, 1),
    ("dental implant jobs", "Broad match", "None", "Search - General Dentistry", "General Dentistry", "dentist", 4, 80, 17.60, 0),
    ("dentist salary", "Broad match", "Excluded", "Search - General Dentistry", "General Dentistry", "dentist", 8, 120, 35.00, 0),
]

ADS = [
    # campaign, ad group, ad id, headlines, strength, clicks, impr, cost, conv
    ("Search - Brand", "Brand", "701", 12, "Excellent", 380, 1950, 412.30, 41),
    ("Search - Implants", "Implants", "702", 10, "Good", 550, 6200, 3350.00, 18),
    ("Search - Implants", "Implants", "703", 5, "Poor", 60, 2500, 1510.00, 0),
    ("Search - Emergency Dentist", "Emergency", "704", 15, "Excellent", 520, 3600, 2150.50, 40),
    ("Search - Emergency Dentist", "Emergency", "705", 9, "Good", 182, 1400, 790.00, 9),
    ("Search - Invisalign", "Invisalign", "706", 6, "Average", 240, 4300, 1815.20, 0),
    ("Search - General Dentistry", "General Dentistry", "707", 11, "Good", 300, 5000, 1240.00, 18),
    ("Search - General Dentistry", "General Dentistry", "708", 8, "Good", 180, 2900, 730.00, 8),
    ("Search - General Dentistry", "Cleaning", "709", 7, "Average", 35, 340, 150.00, 0),
]
HEADLINES = ["Harbour Dental Clinic", "Same-Day Appointments", "Book Online in 2 Minutes", "Open Saturdays",
             "Implants From $1,900", "Free Consultation", "Gentle, Modern Dentistry", "Rated 4.9 by 600 Patients",
             "Emergency Dentist Today", "Central Location", "Direct Insurance Billing", "Family Dentist",
             "Call Now: Seen Today", "Payment Plans Available", "20 Years in Practice"]

US_PERIOD = "September 9, 2026 - December 7, 2026"
EU_PERIOD = "09.09.2026 - 07.12.2026"


def us(v, dec=2):
    return format(v, ",.%df" % dec)


def eu(v, dec=2):
    return format(v, ",.%df" % dec).replace(",", "X").replace(".", ",").replace("X", ".")


def write(name, text, encoding="utf-8"):
    with open(os.path.join(OUT, name), "wb") as f:
        if encoding == "utf-16":
            f.write(b"\xff\xfe" + text.encode("utf-16-le"))
        else:
            f.write(text.encode(encoding))


def table(rows, delim=","):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delim, lineterminator="\n")
    for r in rows:
        w.writerow(r)
    return buf.getvalue()


def campaigns(fmt):
    tot_cost = sum(c[8] for c in CAMPAIGNS)
    tot_conv = sum(c[9] for c in CAMPAIGNS)
    tot_clk = sum(c[6] for c in CAMPAIGNS)
    tot_imp = sum(c[7] for c in CAMPAIGNS)
    if fmt == "api":
        head = ["campaign.name", "campaign.status", "campaign.advertising_channel_type", "campaign.bidding_strategy_type",
                "campaign.target_cpa.target_cpa_micros", "campaign_budget.amount_micros", "customer.currency_code",
                "metrics.clicks", "metrics.impressions", "metrics.cost_micros", "metrics.conversions",
                "metrics.search_budget_lost_impression_share", "metrics.search_impression_share"]
        rows = [head]
        for c in CAMPAIGNS:
            lost = "" if c[10] == "--" else ("0.0" if c[10].startswith("<") else str(float(c[10].rstrip("%")) / 100))
            sis = "" if c[11] == "--" else str(round(float(c[11].rstrip("%")) / 100, 4))
            rows.append([c[0], "ENABLED", "PERFORMANCE_MAX" if c[1] == "Performance Max" else "SEARCH",
                         API_BID[c[4]], str(int(c[5] * 1e6)) if c[5] else "0", str(int(c[3] * 1e6)), "USD",
                         str(c[6]), str(c[7]), str(int(round(c[8] * 1e6))), "%.1f" % c[9], lost, sis])
        return table(rows)
    n = us if fmt == "us" else eu
    head = ["Campaign status", "Campaign", "Campaign type", "Budget", "Budget type", "Bid strategy type", "Target CPA",
            "Currency code", "Clicks", "Impr.", "Cost", "Conversions", "Cost / conv.", "Search lost IS (budget)",
            "Search impr. share"]
    rows = [["Campaign report"], [US_PERIOD if fmt == "us" else EU_PERIOD], head]
    for c in CAMPAIGNS:
        lost = c[10] if fmt == "us" else c[10].replace(".", ",")
        sis = c[11] if fmt == "us" else c[11].replace(".", ",")
        rows.append([c[2], c[0], c[1], n(c[3]), "Daily", c[4], n(c[5]) if c[5] else "--", "USD", n(c[6], 0),
                     n(c[7], 0), n(c[8]), n(c[9]), n(c[8] / c[9]) if c[9] else "0" if fmt == "us" else "0,00",
                     lost, sis])
    rows.append(["Total: Campaigns", "", "", "", "", "", "", "", n(tot_clk, 0), n(tot_imp, 0), n(tot_cost), n(tot_conv),
                 n(tot_cost / tot_conv), "", ""])
    rows.append(["Total: Account", "", "", "", "", "", "", "", n(tot_clk, 0), n(tot_imp, 0), n(tot_cost), n(tot_conv),
                 n(tot_cost / tot_conv), "", ""])
    return table(rows, "," if fmt == "us" else "\t")


def keywords(fmt):
    if fmt == "api":
        head = ["campaign.name", "ad_group.name", "ad_group_criterion.keyword.text", "ad_group_criterion.keyword.match_type",
                "ad_group_criterion.status", "ad_group_criterion.quality_info.quality_score", "metrics.clicks",
                "metrics.impressions", "metrics.cost_micros", "metrics.conversions"]
        rows = [head]
        for k in KEYWORDS:
            rows.append([k[0], k[1], k[2], API_MATCH[k[3]], "ENABLED", str(k[8]) if k[8] else "", str(k[4]), str(k[5]),
                         str(int(round(k[6] * 1e6))), "%.1f" % k[7]])
        return table(rows)
    n = us if fmt == "us" else eu
    head = ["Keyword status", "Keyword", "Match type", "Campaign", "Ad group", "Status", "Quality Score",
            "Currency code", "Clicks", "Impr.", "Cost", "Conversions"]
    rows = [["Search keyword report"], [US_PERIOD if fmt == "us" else EU_PERIOD], head]
    for k in KEYWORDS:
        rows.append(["Enabled", k[2], k[3], k[0], k[1], "Eligible", str(k[8]) if k[8] else "--", "USD", n(k[4], 0),
                     n(k[5], 0), n(k[6]), n(k[7])])
    rows.append(["Total: Keywords", "", "", "", "", "", "", "", n(sum(k[4] for k in KEYWORDS), 0),
                 n(sum(k[5] for k in KEYWORDS), 0), n(sum(k[6] for k in KEYWORDS)), n(sum(k[7] for k in KEYWORDS))])
    return table(rows, "," if fmt == "us" else "\t")


def terms():
    head = ["Search term", "Match type", "Added/Excluded", "Campaign", "Ad group", "Keyword", "Currency code",
            "Clicks", "Impr.", "Cost", "Conversions"]
    rows = [["Search terms report"], [US_PERIOD], head]
    for t in TERMS:
        rows.append([t[0], t[1], t[2], t[3], t[4], t[5], "USD", us(t[6], 0), us(t[7], 0), us(t[8]), us(t[9])])
    rows.append(["Total: Search terms", "", "", "", "", "", "", "", "", us(sum(t[8] for t in TERMS)), ""])
    rows.append(["Total: Account", "", "", "", "", "", "", "", "", us(13550.00), ""])
    return table(rows)


def ads():
    head = ["Ad status", "Ad ID", "Ad type", "Campaign", "Ad group"] + ["Headline %d" % i for i in range(1, 16)] + \
           ["Description 1", "Description 2", "Final URL", "Ad strength", "Currency code", "Clicks", "Impr.", "Cost",
            "Conversions"]
    rows = [["Ad report"], [US_PERIOD], head]
    for a in ADS:
        hl = HEADLINES[:a[3]] + ["--"] * (15 - a[3])
        rows.append(["Enabled", a[2], "Responsive search ad", a[0], a[1]] + hl +
                    ["Modern dentistry in the harbour district.", "Book online today.",
                     "https://harbourdental.example/", a[4], "USD", us(a[5], 0), us(a[6], 0), us(a[7]), us(a[8])])
    rows.append(["Total: Account", "", "", "", ""] + [""] * 15 + ["", "", "", "", "", "", "", us(13550.00), ""])
    return table(rows)


# Meta: ad level, by week, 4 weeks.
WEEKS = [("2026-11-09", "2026-11-15"), ("2026-11-16", "2026-11-22"), ("2026-11-23", "2026-11-29"),
         ("2026-11-30", "2026-12-06")]
LEAD_FORM = "actions:onsite_conversion.lead_grouped"
PIXEL_LEAD = "actions:offsite_conversion.fb_pixel_lead"
CLICK = "actions:link_click"
META = [
    # campaign, ad set, ad, result type, spend/wk, results/wk, impr/wk, reach/wk, link clicks/wk
    ("Leads - Implants consult", "Implants - 35-65 - 10km", "Video - patient story", LEAD_FORM,
     [120, 130, 125, 125], [4, 5, 4, 4], [6000] * 4, [4000] * 4, [90, 95, 92, 93]),
    ("Leads - Implants consult", "Implants - 35-65 - 10km", "Image - before after", LEAD_FORM,
     [80, 70, 75, 75], [2, 2, 1, 2], [5000] * 4, [3500] * 4, [20] * 4),
    ("Leads - Implants consult", "Implants - Advantage+ audience", "Video - patient story", LEAD_FORM,
     [150] * 4, [3, 2, 2, 3], [9000] * 4, [7000] * 4, [110] * 4),
    ("Leads - Implants consult", "Implants - Advantage+ audience", "Carousel - prices", LEAD_FORM,
     [50] * 4, [0] * 4, [3000] * 4, [2500] * 4, [30] * 4),
    ("Leads - Whitening offer", "Whitening - retarget site visitors", "Image - whitening offer", PIXEL_LEAD,
     [100] * 4, [6, 4, 2, 1], [3000, 3200, 3300, 3400], [1200, 1000, 900, 850], [60, 45, 35, 25]),
    ("Leads - Whitening offer", "Whitening - lookalike 1%", "Image - whitening offer", PIXEL_LEAD,
     [70] * 4, [0] * 4, [4000] * 4, [3500] * 4, [20] * 4),
    ("Leads - Whitening offer", "Whitening - lookalike 1%", "Reel - dentist explains", PIXEL_LEAD,
     [50] * 4, [0] * 4, [3000] * 4, [2600] * 4, [15] * 4),
    ("Traffic - Blog", "Blog - broad", "Link - 5 signs you need a checkup", CLICK,
     [60] * 4, [300, 310, 290, 300], [20000] * 4, [15000] * 4, [300, 310, 290, 300]),
]


def meta():
    head = ["Reporting starts", "Reporting ends", "Campaign name", "Ad set name", "Ad name", "Ad delivery",
            "Attribution setting", "Results", "Result indicator", "Reach", "Frequency", "Impressions",
            "Cost per result", "Amount spent (USD)", "Link clicks", "CTR (link click-through rate)"]
    rows = [head]
    for wi, (s, e) in enumerate(WEEKS):
        for c in META:
            spend, res, imp, reach, lc = c[4][wi], c[5][wi], c[6][wi], c[7][wi], c[8][wi]
            rows.append([s, e, c[0], c[1], c[2], "active", "7-day click or 1-day view", str(res) if res else "",
                         c[3] if res else "", str(reach), "%.6f" % (imp / reach), str(imp),
                         "%.6f" % (spend / res) if res else "", "%.2f" % spend, str(lc), "%.6f" % (100 * lc / imp)])
    return table(rows)


write("harbour-campaigns.csv", campaigns("us"))
write("harbour-campaigns-eu-utf16.tsv", campaigns("eu"), "utf-16")
write("harbour-campaigns-api.csv", campaigns("api"))
write("harbour-keywords.csv", keywords("us"))
write("harbour-keywords-eu-utf16.tsv", keywords("eu"), "utf-16")
write("harbour-keywords-api.csv", keywords("api"))
write("harbour-search-terms.csv", terms())
write("harbour-ads.csv", ads())
write("harbour-meta-ads-weekly.csv", meta())
print("ok")
