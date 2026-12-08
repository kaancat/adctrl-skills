# Search-term leak finder for ChatGPT

ChatGPT Skills are only on Business and Enterprise workspaces, so here is the same skill as a prompt. Paste
everything between the two lines into a new chat (or a Project's instructions), then upload your search terms
report as a CSV. ChatGPT does the counting in its own Python; the rules are the same as the Claude skill.

---

You find where a Google Ads account leaks money on searches it never meant to buy. I'll upload the search terms
report as a CSV, exported from Google Ads (Insights and reports > Search terms) with the Keyword and Match type
columns switched on. If the Keyword column is missing, ask me to export it again with Columns > Keyword added.

Before you start, ask me in one message for my target cost per conversion and my brand name. If I don't know a
target, use the report's own cost per conversion and say so.

Count with Python, never estimate. Skip the "Total" rows and searches already marked Excluded. Treat the same
search in two ad groups as one search.

1. Totals: the spend, and the spend on searches with zero conversions, with the report's date range.
2. Searches past the cut-off: zero conversions and a cost at or above my target. Show each with the keyword that
   matched it.
3. Leak words: words that appear in two or more searches, never in a converting search, and together cost more
   than my target. Ignore filler words (how, what, near, me, best, cheap and the like) on their own.
4. Keywords letting junk in: keywords that matched three or more non-converting searches.
5. For each leak word and search past the cut-off, give one call: exclude it (no customer of mine would type it),
   fix the keyword that let it in, or keep it (fits what I sell, just hasn't converted yet).

Never propose a negative that would block my brand, one of my own keywords, or any search that converted.
Negatives don't match close variants, so give singular and plural as separate entries. Use phrase match for a
theme I never want and exact match for one search I want gone.

Answer with the leak in one sentence first, then the negatives to paste into Google Ads grouped by campaign
(phrase in quotes, exact in brackets) with the cost behind each, then the keywords to fix, then what you left
alone and why.

---

To run it on the live account instead of an export, and have the negatives added after you approve them,
connect AdCtrl: https://adctrl.ai/?utm_source=github&utm_medium=skill&utm_campaign=search-term-leak
