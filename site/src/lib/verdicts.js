// Verdicts: the site's headline conclusions, which change with the data between wordings approved in
// advance (Kevin, Dec 5 2026). Before this, a conclusion was fixed text and its claim guard froze the
// whole site when the data stopped supporting it. Now each conclusion has a short list of variants,
// each with the rule that selects it, and the page shows the one the data supports.
//
// Rules, in order of safety:
// - Variants are tried in order and the first whose rule holds is the reading ("raw" pick).
// - No variant holds: the page shows the numbers with no conclusion ('none') and an alert opens.
// - A change of reading only goes live once it has held on a later month or quarter of data, or for
//   14 days. Until then the page shows the numbers with no conclusion and says the read is being
//   re-checked; it never shows a reading the current data doesn't support.
// - Every change is shown on the page ("Our read changed on <date>") and logged in an issue.
// - Each variant's wording is a claim guard (claims.js), so its rule is tested on every run.
//
// State lives in public/v1/analytics/verdicts.json on the data branch, written by
// scripts/update-verdicts.mjs in the pipeline. Without it (local builds) the raw pick is shown.
import crypto from 'node:crypto';
import { load } from './data.js';
import { context, corr, r1, r2 } from './ctx.js';

// Bump when a variant's rule or meaning changes (recorded in the state). A stored reading whose key still
// exists is kept, so a different reading still needs confirming; a removed key is replaced at once.
export const VERDICT_VERSION = 2;
const CONFIRM_DAYS = 14;
const NOTE_DAYS = 120;

// "tripled" etc. from the multiple itself, so the word can't outlive the number.
export const multWords = (x) => (x == null ? null : x >= 1.8 && x < 2.3 ? 'roughly doubled' : x >= 2.8 && x < 3.4 ? 'roughly tripled' : x >= 3.4 && x < 3.8 ? 'more than tripled' : x >= 3.8 && x < 4.4 ? 'roughly quadrupled' : `rose about ${x.toFixed(1)}x`);

// ---- facts each verdict is decided on ----
// Each returns { applies, ...numbers, period, detail }. period is the latest month or quarter the reading
// rests on: a change of reading confirms only on a later period (or after 14 days), not on a re-run.
const fin = (x) => typeof x === 'number' && Number.isFinite(x);

// Gaming card premium over MSRP (same basket the squeeze page charts), the late-2025 low, the high since,
// the CPU control and memory prices.
export function squeezeFacts(ctx) {
  const m = ctx.memory || {};
  const h = m.headline || {};
  // Only months with the full basket of today's cards, as the page's headline uses (analytics/memory.py).
  const from = h.basket_full_from ? String(h.basket_full_from).slice(0, 7) : '';
  const gp = (m.gpu_premium || []).filter((r) => !r.partial && r.all_pct != null && String(r.month).slice(0, 7) >= from).map((r) => ({ month: String(r.month).slice(0, 7), v: +r.all_pct }));
  const late = gp.filter((r) => r.month >= '2025-09' && r.month <= '2025-12');
  // The page headline's own trough when it falls in late 2025 (analytics/memory.py), so the answer quotes the
  // same month and level as the rest of the page; otherwise the lowest late-2025 month in the series.
  const tm = h.trough_month ? String(h.trough_month).slice(0, 7) : null;
  const low = tm && tm >= '2025-09' && tm <= '2025-12' && fin(h.trough_pct) ? { month: tm, v: h.trough_pct }
    : late.length ? late.reduce((a, b) => (b.v < a.v ? b : a)) : null;
  const since = low ? gp.filter((r) => r.month >= low.month) : [];
  const peak = since.length ? since.reduce((a, b) => (b.v > a.v ? b : a)) : null;
  const last = gp.at(-1) || null;
  const cpu = (m.retail_controls || []).filter((r) => !r.partial && fin(r.cpu_index) && String(r.month) >= '2025-09');
  const cpuTop = cpu.length ? cpu.reduce((a, b) => (b.cpu_index > a.cpu_index ? b : a)) : null;
  const cpuHi = cpuTop ? cpuTop.cpu_index : null;
  // Missing inputs never count as "no": a rule needs both the memory prices and the CPU control on file.
  const memKnown = fin(h.dram_multiple) || fin(h.kit_index_latest);
  const memUp = h.dram_multiple >= 1.5 || h.kit_index_latest >= 150;
  const up = last && low ? last.v - low.v : null;
  const offPeak = last && peak ? peak.v - last.v : null;
  return {
    // The answer always quotes the launch premium next to the low (Kevin, PR 87), so it needs it on file.
    applies: !!(last && low && fin(h.launch_pct)), low, peak, last, cpuHi, cpuHiMonth: cpuTop ? String(cpuTop.month).slice(0, 7) : null,
    cpuKnown: cpuHi != null, cpuFlat: cpuHi != null && cpuHi <= 115, memKnown, memUp, up, offPeak,
    dram: h.dram_multiple, kit: h.kit_index_latest, period: last?.month ?? null,
    detail: `card premium: late-2025 low ${r1(low?.v)}% (${low?.month ?? 'none'}), high since ${r1(peak?.v)}% (${peak?.month ?? 'none'}), latest ${r1(last?.v)}% (${last?.month ?? 'none'}); DRAM multiple ${r2(h.dram_multiple)}, kit index ${r1(h.kit_index_latest)}; CPU index high since Sep 2025 ${r1(cpuHi)}`,
  };
}

function mixFacts(ctx) {
  const l = (ctx.split || []).at(-1);
  return { applies: !!l && fin(l.share), share: l?.share, q: l?.q, period: l?.q ?? null, detail: `data-center share of NVIDIA revenue, ${l?.q ?? 'no quarter'}: ${r1(l?.share)}%` };
}

// Regimes rule: the window must be 12 back-to-back quarters with none in the pandemic shortage or a crypto
// boom, or the rule doesn't hold and the page states no conclusion.
const SPECIAL = [['2017-01-01', '2018-12-31'], ['2020-04-01', '2022-03-31'], ['2021-01-01', '2022-09-30']];
function capexFacts(ctx) {
  const c = (ctx.capture || []).filter((r) => fin(r.dc) && fin(r.capex) && r.dc > 0 && r.capex > 0);
  const pairs = c.slice(1).map((r, i) => ({ q: String(r.q).slice(0, 10), gap: (new Date(r.q) - new Date(c[i].q)) / 864e5, x: [r.dc / c[i].dc - 1, r.capex / c[i].capex - 1] })).slice(-12);
  const clean = pairs.every((p) => p.gap > 80 && p.gap < 100 && !SPECIAL.some(([a, b]) => p.q >= a && p.q <= b));
  const rho = corr(pairs.map((p) => p.x));
  return { applies: c.length > 0, rho, n: pairs.length, clean, period: pairs.at(-1)?.q ?? null, detail: `correlation of quarterly growth, NVIDIA data-center revenue vs four-company capex, last ${pairs.length} quarters${clean ? '' : ' (not 12 back-to-back ordinary quarters)'}: ${r2(rho)}` };
}

function guidanceFacts(ctx) {
  const s = ctx.ladder?.summary || [];
  const both = s.filter((x) => x.guidance_same_quarters_mape_pct != null && x.h1_same_quarters_mape_pct != null);
  const better = both.filter((x) => x.guidance_same_quarters_mape_pct < x.h1_same_quarters_mape_pct);
  // Regimes rule: "every company" also has to hold era by era (ordinary, crypto, pandemic, AI), not just pooled.
  const eras = (ctx.guideEras || []).flatMap((s) => ['ordinary', 'crypto', 'pandemic', 'ai'].map((e) => ({ series: s.series, e, x: s[e] }))).filter((r) => r.x && r.x.n >= 4);
  const eraLosses = eras.filter((r) => !(r.x.guide < r.x.ours));
  const eraOk = eras.length > 0 && eraLosses.length === 0;
  return { applies: true, n: both.length, better: better.length, eraOk, period: both.length ? both.map((x) => `${x.series}:${x.n_guidance_same_quarters ?? ''}`).join('|') : null,
    detail: `guidance more accurate than our next-quarter model for ${better.length} of ${both.length} series compared; by era: ${eras.length ? `${eras.length - eraLosses.length} of ${eras.length} series-eras favor guidance${eraLosses.length ? ` (not: ${eraLosses.map((r) => `${r.series} ${r.e}`).join(', ')})` : ''}` : 'no era data'}` };
}

function captureFacts(ctx) {
  const rows = (ctx.capture || []).filter((r) => fin(r.ratio) && r.ratio > 0).slice(-10);
  const c = rows.map((r) => r.ratio);
  const lo = c.length ? Math.min(...c) : null, hi = c.length ? Math.max(...c) : null;
  return { applies: c.length > 0, n: c.length, lo, hi, period: rows.at(-1)?.q ?? null, detail: `NVIDIA data-center revenue per $1 of capex, last ${c.length} quarters: ${r2(lo)} to ${r2(hi)} (high/low ${r2(hi / lo)})` };
}

function dcShareFacts(ctx) {
  const rows = (ctx.split || []).filter((r) => fin(r.share)).slice(-9);
  const s = rows.map((r) => r.share);
  const lo = s.length ? Math.min(...s) : null, hi = s.length ? Math.max(...s) : null;
  return { applies: s.length > 0, n: s.length, lo, hi, period: rows.at(-1)?.q ?? null, detail: `data-center share of NVIDIA revenue, last ${s.length} quarters: ${r1(lo)}% to ${r1(hi)}%` };
}

// ---- the verdicts ----
// quotes: the exact wording of each variant in each page (claims.js checks it is still there).
export const VERDICTS = {
  'squeeze.answer': {
    what: 'Is AI demand squeezing gamers? (squeeze page short answer)',
    // Built from Keepa prices: the public change log names the reading, not the numbers.
    licensed: true,
    facts: squeezeFacts,
    variants: [
      { key: 'yes-high', label: 'Yes, card prices near their high', rule: 'cards 10+ points above their late-2025 low and within 5 of the high since; memory up 1.5x+; CPU control at 115 or below',
        when: (f) => f.memKnown && f.cpuKnown && f.up >= 10 && f.memUp && f.cpuFlat && f.offPeak < 5 },
      { key: 'yes-easing', label: 'Yes, but easing', rule: 'cards 10+ points above their late-2025 low but 5+ below the high since; memory up 1.5x+; CPU control at 115 or below',
        when: (f) => f.memKnown && f.cpuKnown && f.up >= 10 && f.memUp && f.cpuFlat && f.offPeak >= 5 },
      { key: 'unclear', label: 'Prices are up, but the cause is less clear', rule: 'cards 10+ points above their late-2025 low, but CPUs surged too or memory is no longer up 1.5x',
        when: (f) => f.memKnown && f.cpuKnown && f.up >= 10 && (!f.memUp || !f.cpuFlat) },
      // A gap between "yes" (10+ points up) and this (under 5) so a price near one line doesn't flip the answer.
      { key: 'back-near-low', label: 'Card prices are back near their late-2025 low', rule: 'cards rose 10+ points above their late-2025 low, and are now within 5 points of it, either side',
        when: (f) => Math.abs(f.up) < 5 && f.peak.v - f.low.v >= 10 },
    ],
    quotes: [
      ['squeeze.astro', 'yes-high', 'Gaming card prices have risen since late 2025; memory costs are our leading hypothesis for why, not a proven cause.'],
      ['squeeze.astro', 'yes-easing', 'Gaming card prices have risen since late 2025, though they are easing; memory costs are our leading hypothesis for why, not a proven cause.'],
      ['squeeze.astro', 'unclear', 'Card prices are up since late 2025, but the cause is less clear now.'],
      ['squeeze.astro', 'back-near-low', 'Card prices are back near their late-2025 low.'],
    ],
  },
  'nvidia.mix': {
    what: "Does NVIDIA's revenue mix favor data centers? (home page)",
    facts: mixFacts,
    variants: [
      { key: 'majority', label: 'Data centers are the majority of NVIDIA revenue', rule: 'data-center share 50%+', when: (f) => f.share >= 50 },
      { key: 'minority', label: 'Data centers are no longer the majority', rule: 'data-center share under 50%', when: (f) => f.share < 50 },
    ],
    quotes: [
      ['index.astro', 'majority', 'With that mix, NVIDIA has every reason to favor data centers when supply is tight.'],
      ['index.astro', 'minority', 'With data centers now under half of its revenue, NVIDIA has less reason to favor them when supply is tight than it had.'],
    ],
  },
  'capex.link': {
    what: "Do Big Tech capex and NVIDIA's data-center revenue grow together quarter to quarter?",
    facts: capexFacts,
    variants: [
      { key: 'unlinked', label: "Their growth rates don't line up", rule: 'correlation of quarterly growth below 0.5 over 12 back-to-back quarters outside the pandemic and crypto eras', when: (f) => f.n >= 12 && f.clean && f.rho != null && f.rho < 0.5 },
      { key: 'linked-lately', label: 'Their growth rates have moved together lately', rule: 'correlation of quarterly growth 0.5+ over 12 back-to-back quarters outside the pandemic and crypto eras', when: (f) => f.n >= 12 && f.clean && f.rho != null && f.rho >= 0.5 },
    ],
    quotes: [
      ['index.astro', 'unlinked', "Their quarter-to-quarter growth rates don't line up, so capex is context for the level, not a short-term predictor."],
      ['index.astro', 'linked-lately', 'Their quarter-to-quarter growth rates have moved together lately, but over too few quarters to rely on, so capex stays context for the level.'],
      ['earnings.astro', 'unlinked', "It is context for the level of data-center revenue, not a quarter-to-quarter predictor: the growth rates don't line up."],
      ['earnings.astro', 'linked-lately', 'It is context for the level of data-center revenue. The growth rates have moved together lately, but over too few quarters to use as a predictor.'],
    ],
  },
  'guidance.models': {
    what: "Is the companies' own guidance more accurate than our best forecasting procedure?",
    facts: guidanceFacts,
    variants: [
      { key: 'all', label: 'Guidance beat our models for every company', rule: 'guidance more accurate for every series compared, overall and in every era with 4+ quarters', when: (f) => f.n > 0 && f.better === f.n && f.eraOk },
      { key: 'most', label: 'Guidance beat our models for most companies', rule: 'guidance more accurate for more than half the series compared, not all', when: (f) => f.n > 0 && f.better > f.n / 2 && f.better < f.n },
    ],
    quotes: [
      ['index.astro', 'all', "on our backtests the companies' guidance was more accurate than our best model-picking procedure"],
      ['index.astro', 'most', "on our backtests the companies' guidance was more accurate than our best model-picking procedure for most of the companies we can compare"],
      ['guidance.astro', 'all', "on our backtests, the companies' guidance has been more accurate than our best model-picking procedure"],
      ['guidance.astro', 'most', "on our backtests, the companies' guidance has been more accurate than our best model-picking procedure for most of the companies we can compare"],
      ['methodology.astro', 'all', "A company's own guidance has been more accurate than our next-quarter forecast for every company we can compare"],
      ['methodology.astro', 'most', "A company's own guidance has been more accurate than our next-quarter forecast for most of the companies we can compare"],
      ['methodology.astro', 'all', 'And for every company we could compare, on the quarters where both exist'],
      ['methodology.astro', 'most', 'And for most of the companies we could compare, on the quarters where both exist'],
    ],
  },
  'capture.steady': {
    what: 'Has NVIDIA data-center revenue per $1 of Big Tech capex been steady? (earnings page)',
    facts: captureFacts,
    variants: [
      { key: 'steady', label: 'Steady', rule: 'last 10 quarters, high/low at most 1.5, 6+ quarters', when: (f) => f.n >= 6 && f.hi / f.lo <= 1.5 },
      { key: 'varied', label: 'Less steady than it was', rule: 'last 10 quarters, high/low above 1.5, 6+ quarters', when: (f) => f.n >= 6 && f.hi / f.lo > 1.5 },
    ],
    quotes: [
      ['earnings.astro', 'steady', 'What matters is how steady it has been.'],
      ['earnings.astro', 'varied', 'It has been less steady lately'],
    ],
  },
  'dcshare.flat': {
    what: "Has the data-center share of NVIDIA revenue stopped moving? (squeeze page, why the test is weak)",
    facts: dcShareFacts,
    variants: [
      { key: 'flat', label: 'The demand measure has stopped moving', rule: 'last 9 quarters within 10 points, 6+ quarters', when: (f) => f.n >= 6 && f.hi - f.lo <= 10 },
      { key: 'moving', label: 'The demand measure is moving again', rule: 'last 9 quarters span more than 10 points, 6+ quarters', when: (f) => f.n >= 6 && f.hi - f.lo > 10 },
    ],
    quotes: [
      ['squeeze.astro', 'flat', 'The demand measure has stopped moving.'],
      ['squeeze.astro', 'moving', 'The demand measure is moving again.'],
    ],
  },
};

// A stored verdict as written by step(), with any malformed field reset rather than trusted.
function clean(s) {
  if (!s || typeof s !== 'object') return null;
  const out = { ...s, history: Array.isArray(s.history) ? s.history.filter((h) => h && typeof h.at === 'string') : [] };
  if (s.candidate != null && !(Array.isArray(s.candidate_periods) && !Number.isNaN(Date.parse(s.candidate_since)))) {
    delete out.candidate; delete out.candidate_since; delete out.candidate_periods;
  }
  return out;
}

const sha = (s) => crypto.createHash('sha1').update(s).digest('hex').slice(0, 12);

// The reading the data supports right now: first variant whose rule holds, else 'none'.
// Returns null when the verdict doesn't apply (its section isn't on the page).
export function rawPick(id, ctx) {
  const v = VERDICTS[id];
  const f = v.facts(ctx);
  if (!f.applies) return { key: null, facts: f };
  for (const x of v.variants) {
    try { if (x.when(f)) return { key: x.key, facts: f }; } catch { /* missing input: rule doesn't hold */ }
  }
  return { key: 'none', facts: f };
}

const label = (id, key) => (key === 'none' ? 'no verdict' : VERDICTS[id].variants.find((x) => x.key === key)?.label ?? key);

// What a page shows: the stored reading if the data still supports it, otherwise numbers only.
// { key: variant key | 'none' | null, facts, pending: {to, since} | null, change: {at, from, to} | null }
export function verdict(id, ctx = context(), state = ctx.verdictState ?? load('verdicts', null)) {
  const { key: raw, facts } = rawPick(id, ctx);
  const keys = ['none', ...VERDICTS[id].variants.map((x) => x.key)];
  const s0 = clean(state?.verdicts?.[id]);
  const s = s0 && keys.includes(s0.shown) ? s0 : null;
  let key = raw, pending = null;
  if (s && raw && raw !== s.shown) {
    key = 'none';
    if (raw !== 'none') pending = { to: label(id, raw), since: s.candidate === raw ? s.candidate_since : null };
  }
  const last = s?.history?.at(-1);
  const recent = last && last.from !== 'none' && last.to === key && key !== 'none' && (Date.now() - new Date(last.at)) / 864e5 <= NOTE_DAYS;
  return { key, facts, pending, change: recent ? { at: last.at, from: label(id, last.from), to: label(id, last.to) } : null };
}

// Fingerprint of everything the site's text is built from, to date "Data updated".
export function dataFingerprint(ctx, manifest) {
  const ds = (manifest?.datasets || []).map((d) => `${d.name}:${d.rows}:${d.last_data_date}`).sort().join('|');
  return sha(ds + JSON.stringify(ctx.memory?.headline ?? null) + JSON.stringify((ctx.memory?.gpu_premium || []).at(-1) ?? null));
}

// One pipeline step: the new state from the previous one and this run's data.
// report: changes that went live, verdicts with no fitting variant, and readings waiting to confirm.
export function step(prev, ctx, now = new Date().toISOString(), manifest = null) {
  const next = { version: VERDICT_VERSION, verdicts: {}, data_fp: dataFingerprint(ctx, manifest),
    data_changed_at: prev?.data_changed_at ?? now, analysis_changed_at: prev?.analysis_changed_at ?? now };
  if (prev && next.data_fp !== prev.data_fp) next.data_changed_at = now;
  const report = { changes: [], none: [], pending: [] };
  for (const id of Object.keys(VERDICTS)) {
    const { key: raw, facts } = rawPick(id, ctx);
    const fp = sha(facts.detail);
    const period = facts.period ?? null;
    // A stored reading survives a rules change (VERDICT_VERSION) while its key still exists, so a new
    // reading still has to confirm.
    const p = clean(prev?.verdicts?.[id]);
    const keys = ['none', ...VERDICTS[id].variants.map((x) => x.key)];
    let s;
    if (!p || !keys.includes(p.shown) || (p.shown === 'none' && raw && raw !== 'none')) {
      // First reading (or the first time this verdict has one): adopt it, nothing to compare with.
      s = { shown: raw ?? 'none', since: now, fp, history: p?.history ?? [] };
      if (p?.fp !== fp) next.analysis_changed_at = now;
    } else {
      s = { ...p, fp, history: [...(p.history || [])] };
      if (p.fp !== fp) next.analysis_changed_at = now;
      if (raw === p.shown || raw == null || raw === 'none') {
        delete s.candidate; delete s.candidate_since; delete s.candidate_periods;
      } else {
        // Confirmation needs the reading on a later period (a new month or quarter of data), or 14 days.
        if (p.candidate !== raw) Object.assign(s, { candidate: raw, candidate_since: now, candidate_periods: [period] });
        else if (!(p.candidate_periods || []).includes(period)) s.candidate_periods = [...(p.candidate_periods || []), period];
        const days = (new Date(now) - new Date(s.candidate_since)) / 864e5;
        if (s.candidate_periods.length >= 2 || days >= CONFIRM_DAYS) {
          s.history.push({ at: now, from: p.shown, to: raw });
          report.changes.push({ id, what: VERDICTS[id].what, from: label(id, p.shown), to: label(id, raw), detail: VERDICTS[id].licensed ? '' : facts.detail });
          Object.assign(s, { shown: raw, since: now });
          delete s.candidate; delete s.candidate_since; delete s.candidate_periods;
          next.analysis_changed_at = now;
        } else {
          report.pending.push({ id, what: VERDICTS[id].what, from: label(id, p.shown), to: label(id, raw), since: s.candidate_since, detail: VERDICTS[id].licensed ? '' : facts.detail });
        }
      }
    }
    s.history = s.history.slice(-20);
    if (raw === 'none') report.none.push({ id, what: VERDICTS[id].what, detail: VERDICTS[id].licensed ? '' : facts.detail });
    next.verdicts[id] = s;
  }
  return { state: next, report };
}

// Claim guards for every variant (claims.js adds them): a variant's wording must be in its page, and
// whenever the page shows it, its rule must hold on this data.
export function verdictClaims() {
  return Object.entries(VERDICTS).flatMap(([id, v]) => v.quotes.map(([page, key, quote], i) => {
    const variant = v.variants.find((x) => x.key === key);
    const n = v.quotes.slice(0, i).filter((q) => q[0] === page && q[1] === key).length;
    return {
      id: `${id}.${key}@${page.replace('.astro', '')}${n ? `-${n + 1}` : ''}`,
      page, quote,
      shown: (ctx) => verdict(id, ctx).key === key,
      check: (ctx) => { const f = v.facts(ctx); let ok = false; try { ok = !!variant.when(f); } catch { ok = false; } return { ok, detail: `${f.detail} (rule: ${variant.rule})` }; },
    };
  }));
}

// "Data updated" and "Analysis updated" dates for the page header.
export function stamps(state = load('verdicts', null), meta = load('meta', {})) {
  return { data: state?.data_changed_at ?? meta?.refreshed_at ?? null, analysis: state?.analysis_changed_at ?? meta?.refreshed_at ?? null };
}

// With the "What changed" recap: "Analysis updated" is the later of the verdicts' last re-check and the last published "What changed" recap.
export function stampsWithRecap(state = load('verdicts', null), meta = load('meta', {}), recap = load('recap', null)) {
  const analysis = [state?.analysis_changed_at ?? meta?.refreshed_at, recap?.published_at]
    .filter((d) => d && !Number.isNaN(Date.parse(d))).sort((a, b) => Date.parse(a) - Date.parse(b)).at(-1) ?? null;
  return { data: state?.data_changed_at ?? meta?.refreshed_at ?? null, analysis };
}
