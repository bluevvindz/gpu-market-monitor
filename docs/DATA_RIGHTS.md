# Data rights: what each input is, what we do with it, and what is not settled

Written 2026-12-12 for audit item 23. This is a record of evidence, **not legal advice and not a
clearance**. Items marked UNRESOLVED need a decision or written permission from the owner (Kevin)
before any new collection or redistribution of that input.

| Input | Kind | How we get it | What is public on the site / data branch | Evidence on terms | Status |
|---|---|---|---|---|---|
| SEC EDGAR (XBRL, 10-Q/10-K, 8-K, 6-K) | Free, government | data.sec.gov / sec.gov with a declared User-Agent, within SEC fair-access limits | Derived series and CSV downloads | SEC filings are public records; SEC asks for a User-Agent and rate limits, which the pipeline follows | OK |
| BLS (CPI, PPI) | Free, government | BLS API v2 with key | Derived series and CSV downloads | US government work; BLS asks for citation | OK |
| Census international trade | Free, government | Census API with key | Not published (publish: false) | US government work | OK |
| Wikimedia pageviews | Free, CC0 | Wikimedia REST API | Counts on the news page | CC0, stated by Wikimedia | OK |
| GDELT | Free | GDELT API | Article counts on the news page | GDELT says its data is open with citation; not re-checked for this note | Likely OK (citation shown); re-check |
| Keepa (Amazon US prices) | Paid subscription | Keepa API, Starter plan | Charts and statistics only; no raw prices, ASINs or downloads (`gmm/licensing.py`, `docs/KEEPA.md`) | Keepa T&C s.18(7) allows display of prices, charts and statistics; forbids supplying the data as downloads/feeds; s.18(8) delete within 60 days of cancelling | OK as implemented; keep the display-only rule |
| Yahoo Finance daily closes | Free, unofficial endpoint | `query1.finance.yahoo.com` chart endpoint, no key (`gmm/sources/prices.py`) | Not on the data branch since Dec 4 (PR 93/105). Used for event studies and briefing returns, which show derived returns | Yahoo's US terms, s.2(d)(ix): no collecting data "using any automated means" without express prior permission; s.2(e): no reuse "for any commercial purpose" | **UNRESOLVED.** We have no permission. Automated collection appears to conflict with s.2(d)(ix). |
| Stooq daily closes (fallback) | Free | CSV endpoint, usually bot-walled | Same as Yahoo; since audit 23 a Stooq close is never stored as an adjusted close and never replaces a Yahoo day | Terms not reviewed | **UNRESOLVED** |
| Nasdaq quote API | Free | Used only as a manual second source in audits | Nothing | Not reviewed | Not in the pipeline |
| Steam Hardware & Software Survey | Free, public page | Scraped monthly; history rebuilt from archived copies | Vendor and model shares, CSV downloads | Valve's Steam Subscriber Agreement s.2.A grants "personal, non-commercial use"; s.2.G bars copying/distributing content without written consent. Whether the public survey page falls under it, and whether derived shares are "content", is not established. s.4C (cited by the audit) covers bots acting on Steam, not data reuse | **UNRESOLVED.** Downloads stay up for now as derived statistics; no new Steam datasets until settled |
| Steam player counts | Free | Steam Web API | Derived counts | Steam Web API terms not reviewed | **UNRESOLVED** |
| Micron, NVIDIA press releases | Free, public filings | via SEC | Quoted phrases and derived numbers | Filed with the SEC | OK |

## What changed in code for audit 23

- `gmm/sources/prices.py`: a Stooq close, or a Yahoo reply without an adjusted series, keeps `adj_close` empty
  instead of copying the raw close; a fallback only fills days the primary never supplied.
- `stg_prices_daily`: adjusted close only from rows Yahoo served.
- `analytics/event_study.py`: a fit or event window with a missing adjusted return is held, not stitched.
- Methodology no longer says the downloads are "free to use": each source's terms govern reuse.

## Decisions needed from the owner

1. Yahoo: keep collecting (accepting the terms risk), ask Yahoo for permission, or move event studies to a
   source whose terms allow automated, public-facing use (for example a paid end-of-day feed).
2. Steam survey downloads: keep, or keep only on-site charts until Valve's position is known.

Until decided, no new price provider or new Steam dataset is added.

### Known limit: old Yahoo rows

Rows fetched from Yahoo before this change can't all be checked after the fact: where Yahoo sent an adjusted close equal to the close (no dividend or split in range), the stored row looks the same as one where the adjusted series was missing. New rows keep `adj_close` empty when Yahoo sends none, and event studies are held when any day in their windows lacks an adjusted close.
