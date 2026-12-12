# AdCtrl skills

Free skills for people who run their own Google Ads and Meta ads with Claude or ChatGPT. Made by
[AdCtrl](https://adctrl.ai/?utm_source=github&utm_medium=readme&utm_campaign=adctrl-skills), the ad agency
inside your AI. MIT licence.

| Skill                                                                         | What it does                                                                                                                                                                                      |
| ----------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [sales-drop](plugins/sales-drop/skills/sales-drop/SKILL.md) | Finds out why your sales dropped: compares last week with the week before in Google Analytics by channel, finds the Google Ads campaign that lost the orders, and reads its change history for those days, budget edits first. With AdCtrl it reads it all live and puts a budget back only after you approve it. [Guide](https://adctrl.ai/skills/sales-drop/) |
| [win-back](plugins/win-back/skills/win-back/SKILL.md) | Finds the page where people look at your prices and leave, builds a Meta audience of everyone who opens it, writes an ad that picks up where they left off and aims a small campaign at only them. With AdCtrl it reads Google Analytics live and builds it in your Meta account, paused. [Guide](https://adctrl.ai/skills/win-back/) |
| [competitor-ads](plugins/competitor-ads/skills/competitor-ads/SKILL.md) | Finds a competitor's longest-running Facebook and Instagram ads in Meta's Ad Library, says why each one sells, and writes your own version of the top three. With AdCtrl it builds them in your Meta account, paused. [Guide](https://adctrl.ai/skills/competitor-ads/) |
| [campaign-from-link](plugins/campaign-from-link/skills/campaign-from-link/SKILL.md) | Paste a website and get a complete Google Ads Search campaign: ad groups, keywords, ads held to Google's limits, negatives, sitelinks and a budget, as a Google Ads Editor file. [Guide](https://adctrl.ai/skills/campaign-from-link/) |
| [ad-account-audit](plugins/ad-account-audit/skills/ad-account-audit/SKILL.md) | Audits Google Ads and Meta Ads exports like an agency would: a score per area, a counted money amount on every finding, the fixes ranked by money, and a one-page report. [Guide](https://adctrl.ai/skills/ad-account-audit/) |
| [search-term-leak](plugins/search-term-leak/skills/search-term-leak/SKILL.md) | Finds the spend on searches that never convert and drafts negative keywords checked against your own keywords, brand and converting searches. [Guide](https://adctrl.ai/skills/search-term-leak/) |

## Install

**Claude app (web, desktop, Cowork).** Open Customize, then Plugins. Click Add, then Add marketplace, and enter
`kaancat/adctrl-skills`. Add the skill you want from the list. The skills run a small Python script, so code
execution has to be on (Settings, then Capabilities).

**Claude Code.**

```
claude plugin marketplace add kaancat/adctrl-skills
claude plugin install search-term-leak@adctrl-skills
```

**Upload instead.** Download the skill's zip from the [latest release](https://github.com/kaancat/adctrl-skills/releases/latest)
and upload it under Customize, then Skills, then Upload a skill. Keep it zipped.

**ChatGPT.** Skills are only on Business and Enterprise workspaces, so each skill has a prompt version in
[`chatgpt/`](chatgpt/) to paste into a chat or a Project.

## Use

Ask in plain words, for example "build a Google Ads campaign for https://yoursite.com", "which of Wick & Co's ads are working?", "win back the people who look at my prices and leave", "why did my sales drop last week?" or "find the leak in my Google Ads search terms". Without a connection the skill asks
for an export and tells you exactly which columns to switch on. With
[AdCtrl](https://adctrl.ai/?utm_source=github&utm_medium=readme&utm_campaign=adctrl-skills) connected it reads the
live account itself, and changes are only made after you approve them in the chat.

## Repository

- `.claude-plugin/marketplace.json`: the marketplace. Each plugin lives in `plugins/<name>/`, with its skill in
  `skills/<name>/SKILL.md`.
- `tests/`: `python3 -m unittest discover -s tests/<skill>` for each skill. The fixtures are made-up example data.
- `scripts/package.mjs`: builds `dist/<skill>.zip` for the release.
