# Keepa: what we store, what we publish, and how to stop

Keepa (API "Starter" plan, EUR 49/month net, 20 tokens/minute) supplies Amazon.com
price history for the GPUs in `transform/seeds/gpu_catalog.csv`. The data is
licensed under Keepa's T&C (version of 16 Nov 2026), Section 18. This page is how
the pipeline complies.

## What the terms allow (s.18(7)) and how we use it

| Allowed by s.18(7) | What we do |
|---|---|
| Store, cache and process API data | Raw prices and the ASIN list live in `GMM_PRIVATE_DIR`, persisted with a repo-private GitHub Actions cache. They are **never** written to the public `data` branch. |
| Display prices, charts and statistics to end users | The site gets one display file, `public/v1/display/gpu_street_prices.json`: per GPU model and memory variant, the latest lowest/median in-stock price vs launch MSRP, and a weekly summary. No per-listing prices, no ASINs. |
| **Not allowed:** supplying the data itself as downloads, feeds, datasets or an API | Keepa-derived numbers are not in the open-data export (no CSV/Parquet, not in `manifest.json`), and the display file says "display only". |
| Attribution is welcome, not required | We show "Data by Keepa" linking to https://keepa.com wherever the prices appear. |
| s.18(6): key stays under our control | `KEEPA_API_KEY` is a repository secret, only read inside the pipeline job. |

## Token budget

Each run: one search (10 tokens) per catalog variant every `rediscover_days`
(30), plus one product request per tracked listing (about 3 tokens with Buy Box).
With ~34 variants and up to 6 listings each, a daily run costs a few hundred
tokens, well within the ~28,800 tokens a day the plan refills. The source reads
the live balance from Keepa's free `/token` endpoint and never overdraws. It
waits at most `max_wait_minutes` (5) for refills: the token bucket only holds
about an hour's worth, so a run that comes up short fetches what it can
afford, stalest listings first, and the next run takes the rest. A long wait
would hold the pipeline's concurrency slot and delay every other source's
publish.

## Adding a GPU

Add a row to `gpu_catalog.csv` (model name exactly as the Steam survey spells
it, memory variant, US launch MSRP and the URL that states it). The next run
finds its listings. If a new card shows up in the Steam survey and isn't in
the catalog, the pipeline opens a `catalog-gap` issue. To force or block a
specific listing, use `keepa_asins.csv` (`action` = `pin` or `exclude`).

## Cancelling the subscription (s.18(8))

1. In `config/sources.yml` set `keepa.terminated_on: YYYY-MM-DD` (the date
   the subscription ends).
2. From then on the pipeline stops calling Keepa. The site's price charts are
   stamped "archived on <date>" and never refreshed from stored data. Results
   already shown during the term may stay (s.18(8)).
3. `purge_after_days` (30) after that date the run deletes the stored Keepa
   data and the workflow deletes every private cache, within the 60 days
   s.18(8) allows. Nothing else is needed; the run log records the purge.
