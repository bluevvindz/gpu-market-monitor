# Playbook: building an unattended public data site

What we learned building GPU Market Monitor (this repo, live at
https://gpu.secondorderdata.com), written so the next site starts where this one
ended instead of repeating its mistakes. Every rule here exists because breaking
it cost us a fix, a takedown or a review finding. The PR numbers point to where
each one was learned.

Use it as a checklist. Copy it into a new repo, then strike out what doesn't apply
and say why.

Contents:

1. [Rules that apply to everything](#1-rules-that-apply-to-everything)
2. [Before building: test the idea](#2-before-building-test-the-idea)
3. [Data sources: terms, access and privacy](#3-data-sources-terms-access-and-privacy)
4. [The unattended pipeline](#4-the-unattended-pipeline)
5. [Quality gates](#5-quality-gates)
6. [Analysis rules](#6-analysis-rules)
7. [Wording rules](#7-wording-rules)
8. [Reviews](#8-reviews)
9. [Working in parallel: merges and file ownership](#9-working-in-parallel-merges-and-file-ownership)
10. [Reaching sources from the Claude sandbox](#10-reaching-sources-from-the-claude-sandbox)
11. [What the owner does, and what they never do](#11-what-the-owner-does-and-what-they-never-do)
12. [Privacy](#12-privacy)
13. [AI-written parts: briefing, recap, news](#13-ai-written-parts-briefing-recap-news)
14. [Launch checklist](#14-launch-checklist)
15. [After launch](#15-after-launch)
16. [Known gotchas](#16-known-gotchas)

---

## 1. Rules that apply to everything

These came from mistakes, and the owner asked that they be learned, not repeated.

- [ ] **Test the thesis against data before building visuals around it.** The
      first headline ("AI is squeezing gamers out of GPUs") was built into a hero
      chart before anyone checked it. The first hostile review showed the 92% data-center
      share was confounded by the 2022 crypto collapse. The site had to be reframed (PR 11).
- [ ] **The producer of a number is never its only checker.** Every published figure
      is checked against a primary source (filing, release, the publisher's own page)
      by someone or something other than the code that made it. The 2 Dec 2026 audit found
      numbers that passed every dbt test and were still wrong (Intel segments stitched
      across a re-segmentation, a Steam share shown on one basis with its change on
      another). See `docs/VERIFICATION.md`.
- [ ] **Run an independent audit and a hostile review before anything goes public**,
      and again whenever a method or headline changes. "All fixed" reports were twice
      partly wrong (review 3 found review 2's #14 still live).
- [ ] **Label guesses as guesses.** If a statement isn't checked, say so in the same
      sentence. Verify before telling the owner, not after.
- [ ] **Don't make the owner a button-presser.** Threads merge their own PRs once checks
      pass. Ask the owner only for decisions that change what the site claims, and for
      things only the owner can do (section 11).
- [ ] **Surface options in the chat itself**, with a recommendation. Don't send the owner off
      to read a doc to find the question.
- [ ] **Account for market regimes in every backtest and statistical claim** (section 6).
- [ ] **Check things yourself.** Domain availability, repo contents, what the live site
      shows: look, don't answer from memory, and don't ask the owner to look.
- [ ] **No forecasts.** The owner dropped model forecasts on 2 Dec 2026 as not defensible. The site shows company guidance against actual results and the
      backtest that explains why we don't forecast (PRs 69, 70). Prep work for analysts
      beats bad guesses. Don't bring forecasts back unless the owner asks.
- [ ] **Every data source must add real insight or be dropped.** Steam player counts were
      ingested, never used, and turned off (PR 93). TSMC monthly revenue was tested as a
      leading indicator, failed in every era, and is shown only as its own series.
- [ ] **No busywork.** Batch small changes; the owner doesn't want a new PR every few minutes.

## 2. Before building: test the idea

- [ ] Write the thesis as one sentence a stranger could disagree with.
- [ ] Pull the data for it first (a quick script or notebook, not the site) and test it.
      Report which parts hold, which don't, and which are confounded. Example from project
      two: "AI is hiring, everywhere else is firing" tested as *firing not supported*
      (JOLTS layoffs below 2017-19), *AI hiring mixed*.
- [ ] Check what free competitors already do. Don't compete with them; do what they
      can't (here: combine prices, survey share and filings, and test claims
      statistically). We dropped performance-per-dollar because others had it.
- [ ] Find the honest headline from the test result, then get the owner's approval on it
      before building pages.
- [ ] Decide cadence up front. This site is monthly-first: every tile and chart declares a
      cadence (`site/src/lib/cadence.js`, build fails without it). Never spread quarterly
      data across months.
- [ ] Decide interactivity up front. Project two must be interactive (pick a
      company, category or region, filter by era, compare, drill down) and still
      unattended. This site is only lightly interactive.
- [ ] Set the design system before building pages (the first UI was rejected as low
      quality, PR 6): tokens in one CSS file with light and dark modes, a colour-blind-checked
      chart palette, direct end labels on lines, and every chart with a title, source line
      and a "View data" table.
- [ ] Public data only. Never use confidential or non-public data.

## 3. Data sources: terms, access and privacy

Read the terms of every source before the first ingest, and write down what you
may publish.

| Source type | Rule we follow |
|---|---|
| SEC EDGAR | Needs a contact User-Agent (secret `SEC_USER_AGENT`). Use XBRL "latest filing wins" but drop filer mis-tags (Amazon's FY2012 10-K swapped two years, PRs 77, 79). Companies release earnings weeks before the 10-Q: parse the 8-K Ex. 99.1 release so a reported quarter is "known" on release day (PR 15). |
| Keepa (paid, retail prices) | Terms s.18: charts and derived stats are fine; never publish raw data as a dataset or feed; on cancellation delete within 60 days. Raw Keepa data lives only in the private Actions cache. Per-model files are display-only (`gmm/licensing.py DISPLAY_ONLY`), copied into the site build, never onto the public data branch. Show "Data by Keepa". See `docs/KEEPA.md`. |
| Yahoo / Stooq stock prices | Unofficial endpoints whose terms restrict redistribution. Used for charts and event studies only, kept private (PRs 93, 105). Nasdaq's quote API works from runners as a second source for closes; Stooq is bot-walled from runners. Open item: the briefing's market returns were never cross-checked against a second source. |
| Steam hardware survey | Opt-in, noisy. Valve skips months, relabels products (May 2026 RX 9000 split) and has sampling swings (language mix spikes). Flag anomalies, compute changes like for like, never revise locked months. |
| BLS | Free key (`BLS_API_KEY`). Oct 2025 CPI was never published (shutdown): expect holes. Never use BLS PPI as a memory-price proxy. |
| Census imports | Free key (`CENSUS_API_KEY`). New HS codes ship with `publish: false` until one figure is checked against a known total; then flip (ours were validated 2 Dec 2026 against the AI-server import surge). |
| Indeed Hiring Lab (project two) | GitHub repos `hiring-lab/data`, `hiring-lab/ai-tracker`, CC BY 4.0: credit Indeed on every chart that uses it. |
| Dropped for terms | Lightcast and LinkedIn (paid, no reuse). Revelio RPLS (terms unclear). Cleveland Fed WARN (behind a login). |

- [ ] **Private tables.** Anything whose terms forbid redistribution goes in
      `PRIVATE_TABLES` in `gmm/core.py`; `move_private_tables()` carries its history to
      the private store on the next ingest. Never commit it to the public data branch.
- [ ] Research outputs on a public branch are aggregates only.
- [ ] The public data branch is public. Anything written there (drafts, held briefings,
      state files) is published, so the same licence rules apply to it (PR 111: the
      briefing quotes no single card's price because its drafts live there).
- [ ] Downloads list only sources we may redistribute (SEC, Steam, BLS, TSMC). Never
      link the whole data folder.
- [ ] Each source declares `requires_env`: a missing secret means "waiting", not an alert.
- [ ] Cite only what you have read. A news piece whose photos may be AI-generated, or a
      third-party site (stockanalysis.com) as the only source for a number, is not citable
      until checked against the company's own release.

## 4. The unattended pipeline

The site must run and update with the owner's computer off and nobody watching,
and never from anyone's Claude account.

**Stack.** Python package `gmm` (ingest) writes raw Parquet; dbt (portable SQL,
DuckDB by default, Postgres in CI) builds marts; `gmm export` writes
`public/v1/` to the `data` branch; Astro + Observable Plot site on GitHub Pages.
Only runs on `main` publish; branch runs are dry runs.

**Scheduling: don't trust GitHub cron.**

- [ ] GitHub's scheduler fired once in about 40 slots on this repo (2-4 Dec 2026), and still only
      about one slot in four to six by mid-December. Never rely on one cron line.
- [ ] **Never sleep on a runner.** A waiting job is billed like work. The first heartbeat (PRs 84,
      89) slept 3 hours between runs and used about 41,000 runner minutes a month per repo, over
      90% of all Actions time (found Dec 21 2026).
- [ ] Schedule with `heartbeat.yml` (Dec 21 2026): many cron slots (every 20 minutes in the hours
      after the target time, every 2 hours otherwise), each a ~10-second check billed as 1 minute.
      A check finds the latest target slot (UTC, `TARGETS`), and dispatches `pipeline.yml` only if
      no bot-started run since that slot succeeded or is still going; at most 3 attempts per slot,
      2 hours apart. A missed slot recovers on the next check that fires. `pipeline.yml` has no cron.
      Pick the target just after the main sources usually publish (GPU 23:15 UTC after the US close;
      jobs 15:30 UTC after the 8:30 and 10:00 ET releases). Once a day unless a page truly needs more.
- [ ] **Cron alone is not enough** (Dec 22 2026: one fire in the first ~13 hours). The main trigger is
      `chain.yml`: a dispatch chain whose job waits in the `heartbeat-wait` environment (wait timer
      120 minutes, set once in Settings > Environments; wait time is not billed) and then runs
      `.github/scripts/heartbeat-check.sh` and dispatches the next hop. The cron checks in
      `heartbeat.yml` run the same script and restart the chain if no chain run is alive. A hop that
      waited under 100 minutes stops the chain instead of looping (timer missing).
- [ ] Keep-alive: GitHub pauses cron after 60 days without repo activity. Each pipeline run
      re-enables `heartbeat.yml` if paused, and on the 1st and 16th of the month even when active.
- [ ] **Runs started by `GITHUB_TOKEN` emit no `workflow_run` event.** A chain built on
      `workflow_run` stops after one hop. Hand off with explicit `workflow_dispatch` calls.
- [ ] `permissions: actions: write` is all heartbeat needs. No personal token, no outside service.
- [ ] Prove it: watch one full loop that a bot started (pipeline, claims pass, site
      deployed, next heartbeat queued) before calling it unattended. Ours was proven
      4 Dec 2026, 13:24 UTC.
- [ ] Healthchecks.io ping (`HEALTHCHECKS_PING_URL`, period = the run interval (1 day; 12h for twice-daily), grace 8h) emails if runs
      stop. GitHub won't.
- [ ] GitHub pauses schedules after 60 days without repo activity, and bot pushes to the
      data branch may not count. Each run checks each workflow's state and re-enables it
      only when it is `disabled_inactivity`. Never call enable on an active workflow: it
      re-registers the schedule and scheduled runs stop (PRs 64, 80).

**Failure behaviour.**

- [ ] A failed check never takes the site down: the last good snapshot and the last good
      site stay live.
- [ ] Alerts open a `pipeline-alert` GitHub issue (comment only when the set of problems
      changes, auto-close when clean), plus Healthchecks.
- [ ] The data branch force-pushes one squashed commit per run; the files are the audit
      trail. That means it is **not** tamper-evident: never claim "can't be rewritten"
      (review 2 #6).
- [ ] Stateful outputs (verdict state, spend ledgers, recap state) go in the private
      Actions cache or the data branch, never in the repo.
- [ ] The private store is an Actions cache, and GitHub evicts caches unused for 7 days
      (general GitHub behaviour, not tested here). Write down which private state can be
      rebuilt (Keepa re-downloads) and which can't (recap state, licensed history older
      than the source's lookback). A week of stopped runs could lose the second kind.

## 5. Quality gates

Every gate here blocks publishing; none of them takes the site down. Build them
before launch, not after a reviewer finds the hole.

| Gate | Where | What it stops |
|---|---|---|
| dbt tests | `transform/tests/` | Data that disagrees with itself: shares summing to 100, quarters summing to the fiscal year, segments reconciling, plausible survey totals, small revisions, recency, minimum rows. |
| Golden set | `config/golden_figures.csv` | Figures hand-checked against a filing (with URL and tolerance) must be reproduced. Never edit a golden figure to make a check pass. |
| Locked figures | `public/v1/locked_figures.json` | Figures confirmed by two sources (XBRL and the 8-K release) or final at the source (Steam months 2+ old, BLS months 6+ old) lock automatically. A later change holds the section unless a newer filing restated it. |
| Verification | `gmm/verify.py` | Reconciliation, plausibility bounds, basis (a value and its change from the same row), freshness, release cross-check. A failing check **holds that section**; the site shows "Held for verification" and others keep updating. |
| Completeness guard | `gmm/completeness.py` (PR 106) | A raw table that loads 0 rows (when its source delivered before) or drops more than 25% vs the last published run blocks the publish. Intended shrink: dispatch with `accept_drops=<table>`. |
| Tile guard | `metric()` in `site/src/lib/guard.js` | A tile whose value and change come from different bases fails the build. Flagged rows show no comparison. |
| Claim guards | `site/src/lib/claims.js` (PR 88) | Every fixed sentence whose truth depends on data has a test. If the data stops supporting it, nothing publishes and an alert names the claim. |
| Verdicts | `site/src/lib/verdicts.js` (PR 110) | Headline conclusions pick from pre-approved wordings, each with its own guard (section 7). |
| Copy lint | `site/scripts/copy-lint.mjs` + `copy-lint-rules.json` (PR 100) | Em dashes and machine-sounding wording. Fails CI on page source and blocks deploy on built pages. |
| Overlap guard | `scripts/overlap_guard.py` (PR 29) | A PR that deletes lines another PR added to main in the last 24h. |
| Licensing guard | `gmm/licensing.py` (PR 35) | Listing-level or per-model licensed data on the public branch. |

- [ ] **Every lock needs a legitimate way to change.** Define what counts as a real
      revision (a newer filing, more archived copies of a survey month) and re-lock with a
      warning. Without it, a source backfill freezes the site: a newly archived Steam copy
      changed a locked month and held the share section and the briefing (PR 64).
- [ ] **A new or reworded data-dependent sentence ships with its claim guard in the same
      PR.** The guard's `quote` must be an exact substring of the page, so rewording
      without updating the guard fails CI.
- [ ] Sentences built from the data itself (numbers, "rose"/"fell" chosen from the sign)
      need no guard; fixed wording does.
- [ ] Release parsers use fixed per-company patterns, no LLM. When a company changes its
      release wording the run warns; a person updates the pattern.
- [ ] Never write `Infinity` or `NaN` to site JSON (PR 12); the site reads JSON tolerantly anyway.
- [ ] Every page shows "Data updated <date>" and "Analysis updated <date>".
- [ ] Never give a headline slot to an empty state. Waiting-on-data items go in a small
      "Coming" note.

## 6. Analysis rules

**Regimes (owner's rule, 2 Dec 2026).** Markets change mode. Every backtest and
statistical test states which regimes its sample covers and shows the result
with and without the abnormal ones.

- [ ] Use one shared list of era dates (`site/src/lib/eras.js`); every chart can turn on
      era bands with `eras: true`. Ours: crypto 2017Q2-2019Q1, pandemic supply cap
      2020Q2-2022Q1, crypto 2020Q4-2022Q4, AI from 2023. For a new site, define its own
      regimes (labor: recessions, the pandemic, the 2022 rate hikes) before the first test.
- [ ] During a supply cap, sales measure supply, not demand. Never pool across it silently.
- [ ] Report results by era, not pooled. Review 4's blocker: "NVIDIA beat its range in 43
      of 66 quarters" described no real period; by era it was 16/32 ordinary, 8/8
      pandemic, 15/15 since 2023, misses in crypto busts (PR 71).
- [ ] Remove seasonality before correlating quarter-on-quarter changes, or everything
      looks related.
- [ ] Re-test rejected ideas by regime before dropping them for good.
- [ ] A verdict needs HAC **and** plain-OLS p < 0.05 **and** must survive leave-one-out.
      Our squeeze test said "conclusive" on 12 points; dropping one quarter took p from
      0.013 to 0.21 (review 3 #1, PR 67).
- [ ] State n in its real unit (14 quarters, not "45 months").
- [ ] Don't forward-fill prices across gaps. In pandas, `ffill` turns out-of-stock nulls
      into stale prices: use a sentinel first.
- [ ] Measure from a fair base. "From 3% to 69%" measured from the trough and hid a 43%
      launch premium on the same chart (review 4 #1). Quote the launch level beside the low.
- [ ] Compare like for like: same basket, same definitions, across relabels and
      re-segmentations. Say "median" when it is a median.
- [ ] Never sum segments to get a company total; use the reported total. Intel showed
      $23B against a real $16.5B because foundry revenue is mostly intersegment (review 2 #3).
- [ ] One figure, one source, across pages. The same number must not read $17B on one page
      and $16.5B on another, or Q2 on one page and Q3 on another (review 2 #2, review 4).
- [ ] When a feature is removed, search methodology, About and footnotes for text that
      still describes it (review 2 #13, review 4 #3 and #13, PR 92).
- [ ] No buy/wait or other advice from thin data. Filter low-quality listings before they
      feed any chart or test (PRs 66, 97).
- [ ] Watch fiscal quirks: 14-week quarters, Q4 derived as full year minus nine months
      (only from the same reporting year), restatements (ASC 606), segment axes that
      list one segment twice (dedupe on axis).
- [ ] Event studies ("why it moved"): abnormal return vs a sector index (SOXX) with a
      market robustness check (SPY), stated window, significance, confounders listed,
      never a causal claim.
- [ ] A forecast or indicator must beat a naive benchmark by a margin, out of sample, and
      be logged before the result is public. Ours mostly didn't, which is why we don't publish them.

## 7. Wording rules

- [ ] Plain, short, non-technical public copy. Lead with the finding, then the evidence.
- [ ] Give a straight answer. A page that never says yes or no fails readers (PR 109: the
      squeeze page now opens "Yes, since late 2025...").
- [ ] Never overclaim. Reviewers struck "likeliest reason" and "strong evidence". Never
      imply causation: "context" or "per $1 of capex", not "drives" or "captures".
- [ ] Incentive claims stay incentive claims ("every reason to favor data centers when
      supply is tight"), not "who wins supply".
- [ ] Copy lint: no em dashes; none of the stock AI words; no "it's not X, it's Y"; no
      throat-clearing; no stacked hedges. To allow a legitimate phrase, narrow the rule,
      don't add page exceptions. Quoted text is exempt via `<blockquote>` or `data-verbatim`.
- [ ] Keep copy that comes from data generated, so it rolls forward on its own.
- [ ] **Self-updating conclusions** (PR 110): each headline verdict has pre-approved
      variants, each with its own guard. A verdict flips only after the new reading holds
      for two updates (a later period or 14 days), and the flip is shown ("Our read changed
      <date>: was X, now Y"). While a flip is pending, the page shows the numbers with
      no conclusion. No variant fits: a numbers-only sentence plus an alert.
      Historical statements stay fixed.
- [ ] Dates read the way people say them ("quarter ended July 2026"), not fiscal codes.
- [ ] Consistent rounding ($B to one decimal under $100B).
- [ ] Never promise a feature that isn't running (About promised a monthly briefing
      before one had published).
- [ ] News labels: dated, attributable corporate or policy facts in the company's own
      words. No allegations about people, no memes. Show both sides of a sequence (not
      the reinstatement without the resignation).

## 8. Reviews

The owner's checkpoints (4 Dec 2026): serious checks and intelligence at each step.

- [ ] **Before merge:** any PR that changes text, numbers or charts a visitor sees gets a
      fresh reviewer (a subagent that didn't write it). It checks every changed claim
      against the data and primary sources, the regimes rule, and whether the page's own
      charts contradict its sentences. Fix findings, then put the verdict in the PR body.
- [ ] **Claim guards** ship with the sentence (section 5).
- [ ] **After every deploy:** open the live site on desktop and phone (390 px) and confirm
      the change shows and nothing broke. Check horizontal scroll on phones (wide tables
      caused 23 px overflow).
- [ ] **Before anything goes out publicly** (LinkedIn, Reddit, HN, DMs): check every
      number against the live site that day. The site rolls forward.
- [ ] **Hostile review** reruns quarterly after earnings season (scheduled task, 8 Jan,
      Apr, Jul, Oct) and whenever a method or headline changes. Reports go to
      `reviews/` in the project files.
- [ ] A hostile review reads as a sell-side analyst and as a sceptical reader who clones the repo, attacks
      reasoning (not just numbers), verifies "fixed" items live, and checks that no
      merged PR silently reverted another.
- [ ] Use the strongest available model for hostile reviews.

## 9. Working in parallel: merges and file ownership

Several threads edit the repo at once. A later PR once quietly undid earlier work.

- [ ] **One owner per file or page.** Message the owner before editing their file.
- [ ] **One PR at a time.** Before merging: update the branch onto the latest main, rerun
      CI on that exact head, then squash-merge (the repo refuses merge commits).
- [ ] Never resolve a conflict by keeping your own side blindly. If another thread's
      change is in the file, keep both and tell that thread.
- [ ] Announce each merge to the coordinator right after it lands.
- [ ] Branch protection on main: strict up to date, required checks `test-duckdb`,
      `test-postgres`, `test-site-guard`, plus `overlap-guard`, linear history, no bypass.
- [ ] Overlap guard: a deliberate deletion needs "Overrides: <file> because <reason>" in
      the PR body, and the owner's OK. Prefer additive edits.
- [ ] Merge your own PRs once checks pass. Flag the owner first only for changes that
      materially alter what the site claims (a new thesis, headline numbers, removed analyses).
- [ ] After a squash merge, a stacked branch conflicts with main: rebase onto main,
      keeping the branch's version of its own files, then rerun CI.

## 10. Reaching sources from the Claude sandbox

The cloud sandbox's proxy blocks sec.gov, data.sec.gov, bls.gov, FRED, DOL,
Steam, TWSE and the live site itself. GitHub is reachable.

- [ ] **Temporary workflow:** push a branch-only workflow (on push to your branch) that
      fetches and prints aggregates to the job log, read the log with `gh api`, then
      delete the workflow before merging. Artifact downloads are blocked, so print or
      commit derived files to the branch. Auto mode may refuse a probe workflow that uses
      repo secrets.
- [ ] **Job logs on a public repo are public.** A probe may print aggregates only, never
      licensed rows, and never echo a secret.
- [ ] **Browser on the owner's computer:** Claude in Chrome (or the built-in browser)
      reaches sec.gov, api.bls.gov and the live site. Navigate to the site's origin and use
      same-origin `fetch()` in the JavaScript tool.
- [ ] `diagnostics.yml` inspects a filing's XBRL, lists a company's recent filings, or
      prints release texts for parser work.
- [ ] Sessions can't set repo secrets, branch protection or rulesets (the proxy blocks
      those APIs), and can't delete merged branches. Those are the owner's clicks.
- [ ] Live-data LLM drafts only come from a main pipeline run; the sandbox has no API key.

## 11. What the owner does, and what they never do

The owner does, themselves:

- [ ] Creates the repo (or approves a private one being created). Keep it public, or
      replace the sleeping heartbeat first: it waits up to 3h per cycle, which is free on a
      public repo but would eat a private repo's free Actions minutes, and Pages on a
      private repo needs a paid plan (inference from GitHub pricing, not tested here).
- [ ] Sets repo secrets and variables. **Never ask the owner to paste a key into chat.**
      This site's secrets: `SEC_USER_AGENT`, `BLS_API_KEY`, `HEALTHCHECKS_PING_URL`,
      `ANTHROPIC_API_KEY` (until keyless sign-in works), `KEEPA_API_KEY`, `CENSUS_API_KEY`.
      Optional secrets: `NEON_DATABASE_URL`, `ALERT_WEBHOOK_URL`.
      Variables: `GMM_BRIEFING_MONTHLY_BUDGET_USD` (defaults to $5 when unset),
      `GMM_BRIEFING_MODE`, `ANTHROPIC_FEDERATION_RULE_ID`, `ANTHROPIC_ORGANIZATION_ID`,
      `ANTHROPIC_SERVICE_ACCOUNT_ID`, `ANTHROPIC_WORKSPACE_ID`.
- [ ] Keyless Claude sign-in (Workload Identity Federation): GitHub's OIDC subject includes
      numeric owner and repo ids (`repo:owner@id/repo@id:ref:...`). Write the federation
      rule to match, or the token exchange returns 401. Keep the API key until `meta.json`
      shows `claude_sign_in.mode == "keyless"`. Only `pipeline.yml` may hold
      `id-token: write`, and no workflow uses `pull_request_target` or comment triggers
      (`tests/test_workflow_security.py` enforces this).
- [ ] A workflow must actually pass a variable to the job, or setting it does nothing
      (PR 107). Check after it is set.
- [ ] Turns on GitHub Pages (Source: GitHub Actions), branch protection, custom domain,
      "Enforce HTTPS".
- [ ] Approves anything that changes what the site claims, and anything that goes out publicly.

The owner never: merges PRs, runs the pipeline, babysits the site, or has to read a
doc to find a question meant for them.

## 12. Privacy

- [ ] The repo is public. No real-name domain; use the brand (secondorderdata.com,
      subdomain per project).
- [ ] **Before the first commit or merge in a new repo**, the owner ticks GitHub Settings >
      Emails > "Keep my email addresses private" and "Block command line pushes that expose
      my email". Then check: `git log --format=%ae | sort -u` must show only noreply
      addresses. Squash merges made from the owner's account carry the owner's email as
      author. Here it was found after 57 commits (review 4 #16), and as of 7 Dec 2026 new
      squash merges still carried it. Claude-authored commits use `noreply@anthropic.com`.
      Don't rewrite history unless the owner asks.
- [ ] The site credits the owner by first name only; contact goes to
      `contact@secondorderdata.com` (Cloudflare forwarding).
- [ ] Nothing personal about the owner in public copy, commits or docs.
- [ ] Assume any anonymous account linking to the site is linkable to the owner (About, GitHub footer).

## 13. AI-written parts: briefing, recap, news

- [ ] Draft mode first. AI text publishes on its own only after the owner says a draft is
      good; then the fact check and a second-model sceptic are hard gates.
- [ ] Deterministic checks over prompts: every number in the text must match a fact id;
      framing objections the sceptic raises become code checks.
- [ ] Hard monthly spend ceiling (repo variable), with billed-but-failed calls counted
      (PR 112). Cheap model screens, strong model writes only what publishes.
- [ ] AI text can't change verdicts and can't forecast.
- [ ] Check rendered text, not just the source (doubled units like "percentage points
      points" slipped through, PRs 114, 115).
- [ ] On failure keep the last good text.
- [ ] News: new curated events start `approved: false` until the owner signs off. Rumours,
      allegations, opinion and single-source stories never auto-publish; they go to a
      review list. GDELT needs 6 s or more between calls and backoff on 429.
- [ ] Sceptic and gate reasons that live only in private state can't be debugged from the
      sandbox: write a redacted reason to public meta.
- [ ] Bumping a drafter version forces a paid redraft: coordinate before doing it.

## 14. Launch checklist

In the order we ended up following it.

1. [ ] Thesis tested against data; headline approved by the owner (section 2).
2. [ ] Source terms read and written down; private tables set; secrets added by the owner.
3. [ ] Pipeline runs on main with every source loading and the publish gate passing.
4. [ ] Quality gates in place: dbt tests, golden set, verification holds, completeness
       guard, claim guards, copy lint, overlap guard, branch protection.
5. [ ] Unattended loop proven end to end from a bot-started run (section 4).
6. [ ] Independent accuracy audit against primary sources; fixes merged.
7. [ ] Regime audit of every statistical claim.
8. [ ] Hostile review of the live site; all blockers fixed and verified live.
9. [ ] Launch basics: custom domain (rebuild after setting it, or links break and the
       page loads unstyled), HTTPS canonical URLs, Enforce HTTPS, `og:image` social
       previews, sitemap and robots, a Contact page, data downloads, methodology,
       nav that shows every page (a page reachable only from the footer went unseen).
10. [ ] Phone and desktop check of every page on the live site.
11. [ ] Public post written plain and short (one surprising fact, one line on what the
        site is, link), every number checked against the live site that day.

## 15. After launch

- [ ] Quarterly hostile review after each earnings season.
- [ ] Add the new quarter's figures to the golden set only by hand from releases (or let
      them lock automatically); never edit one to pass.
- [ ] When an alert issue opens, fix the cause; don't loosen the gate.
- [ ] Watch for release-wording changes (parser warnings) after each earnings release.
- [ ] Keep project memory current so the next thread doesn't have to ask.

## 16. Known gotchas

- GitHub cron is unreliable; `workflow_run` doesn't fire for bot-started runs (section 4).
- Custom domain: the Astro base comes from `actions/configure-pages`; rerun `site` after
  setting the domain. Cloudflare CNAME must be DNS-only (grey cloud).
- Personal-account repos have no merge queue.
- `--paginate` in `gh api` can stop after one page; page explicitly.
- A company can stop reporting a segment (NVIDIA Gaming in FY27) or re-segment (Intel
  2025): history across the change is not comparable.
- Survey sampling swings (Steam language mix) look like news. Check whether they revert
  before writing about them.
- Monthly medians per product are derived stats, but per-model series on a public branch
  still read as a dataset. Keep them private.
