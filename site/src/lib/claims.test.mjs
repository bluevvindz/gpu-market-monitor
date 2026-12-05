import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { CLAIMS, evaluate } from './claims.js';

const status = (ctx, id) => evaluate(ctx).find((r) => r.id === id).status;

// A data snapshot that supports every claim.
const quarters = Array.from({ length: 13 }, (_, i) => `20${23 + Math.floor(i / 4)}-${String((i % 4) * 3 + 1).padStart(2, '0')}-01`);
const good = () => ({
  split: quarters.map((q, i) => ({ q, dc: 10 + i, rest: 1, total: 11 + i, share: 88 + (i % 3) })),
  capture: quarters.map((q, i) => ({ q, dc: 10 * 1.1 ** i, capex: 20 * (i % 2 ? 1.25 : 0.95) ** i, ratio: 0.5 + (i % 3) * 0.03 })),
  ladder: { summary: [
    { series: 'NVDA total', beats_naive: true, gate_margin_pts: 0.06, guidance_same_quarters_mape_pct: 5, h1_same_quarters_mape_pct: 10 },
    { series: 'AMD total', beats_naive: false, gate_margin_pts: -2, guidance_same_quarters_mape_pct: 4, h1_same_quarters_mape_pct: 12 },
  ] },
  bottleneck: {
    margins: [
      { ticker: 'MU', calendar_quarter: '2023-01-01', operating_margin: -40 }, { ticker: 'MU', calendar_quarter: '2023-04-01', operating_margin: -30 },
      { ticker: 'MU', calendar_quarter: '2023-10-01', operating_margin: 3 }, { ticker: 'MU', calendar_quarter: '2024-04-01', operating_margin: 19 },
    ],
    margin_summary: { latest: { NVDA: 66, MU: 80 } },
    dram_price_volume: [{ fiscal_year: 2026, sales_change_pct: 252, price_share: 0.82, price_low_pct: 179, price_high_pct: 181, bits_low_pct: 24, bits_high_pct: 26 }],
    customers: [{ kind: 'year', period_end: '2026-01-25', fiscal_label: 'FY2026', customers_10pct: 2, combined_pct: 36 }],
  },
  memory: {
    headline: { dram_multiple: 3.1, gpu_base_pct: 5, gpu_latest_pct: 40, vendor_gap_pp: 18, launch_pct: 43, trough_pct: 3, trough_month: '2025-11' },
    dram_index: [{ month: '2025-07-01', index: 100 }],
    gpu_premium: [{ month: '2024-01-01', nvidia_pct: -20 }, { month: '2025-09-01', nvidia_pct: 5 }, { month: '2025-12-01', nvidia_pct: 8 }, { month: '2026-03-01', nvidia_pct: 30 }],
    retail_controls: [{ month: '2019-07-01', memory_index: 150, cpu_index: 160 }, { month: '2025-09-01', memory_index: 100, cpu_index: 100 }, { month: '2025-11-01', memory_index: 160, cpu_index: 98 }],
    cards: [{ card: 'x' }],
    card_fit: { separable: false, same_chip_pairs: [{ extra_gb: 8, extra_rise_usd: 120 }, { extra_gb: 8, extra_rise_usd: 20 }] },
  },
  regime: [
    { series: 'AMD total', all: { gain: -10, clears: false }, no_pandemic: { gain: -11, clears: false }, no_pandemic_crypto: { gain: 2, clears: false } },
    { series: 'NVDA total', all: { gain: 10.4, clears: true }, no_pandemic: { gain: 7.9, clears: false }, no_pandemic_crypto: { gain: 21, clears: true } },
  ],
  squeezeTest: { conclusive: false, slope_pp_per_pp: 0.4, p_value: 0.011, p_value_ols: 0.097, p_value_without_it: 0.185 },
  language: [['2021-09-01', 24.6], ['2021-12-01', 24.9], ['2022-01-01', 24.1], ['2025-01-01', 24], ['2025-02-01', 50], ['2025-03-01', 25], ['2026-01-01', 23], ['2026-02-01', 54], ['2026-04-01', 23], ['2026-11-01', 22]]
    .map(([month, share_pct]) => ({ month, language: 'Simplified Chinese', share_pct, is_simplified_chinese: true })),
  share: [{ month: '2026-11-01', vendor: 'Intel', share_pct: 5.8, discrete_share_of_identified_pct: 1.1 }],
  segments: [{ ticker: 'INTC', calendar_quarter: '2026-07-01', segment: 'client', revenue: 8 }, { ticker: 'INTC', calendar_quarter: '2026-07-01', segment: 'other', revenue: 7 }],
  quarterly: [
    { ticker: 'INTC', calendar_quarter: '2026-07-01', revenue: 10 },
    { ticker: 'MU', calendar_quarter: '2026-07-01', capex_ttm: 20, revenue_ttm: 80 },
    { ticker: 'NVDA', calendar_quarter: '2026-07-01', capex_ttm: 7, revenue_ttm: 300 },
  ],
});

test('every claim passes on supporting data', () => {
  const bad = evaluate(good()).filter((r) => r.status !== 'pass');
  assert.deepEqual(bad.map((r) => `${r.id}: ${r.detail}`), []);
});

test('every guarded sentence is still in its page', () => {
  for (const c of CLAIMS) {
    const src = fs.readFileSync(new URL(`../pages/${c.page}`, import.meta.url), 'utf8');
    assert.ok(src.includes(c.quote), `${c.id}: "${c.quote}" not found in ${c.page}; update the guard with the wording`);
  }
});

test('claim ids are unique', () => {
  assert.equal(new Set(CLAIMS.map((c) => c.id)).size, CLAIMS.length);
});

test('a claim fails when the data turns against it', () => {
  const c = good(); c.split.at(-1).share = 45;
  assert.equal(status(c, 'home.dc-majority'), 'fail');
  const d = good(); d.ladder.summary[1].guidance_same_quarters_mape_pct = 20;
  assert.equal(status(d, 'home.guidance-beats-models'), 'fail');
  assert.equal(status(d, 'methodology.guidance-beats-models'), 'fail');
  const e = good(); e.memory.retail_controls[2].cpu_index = 130;
  assert.equal(status(e, 'squeeze.cpus-no-surge'), 'fail');
  const f = good(); f.memory.headline.gpu_latest_pct = 3;
  assert.equal(status(f, 'squeeze.cards-followed'), 'fail');
  const g = good(); g.bottleneck.dram_price_volume[0].price_share = 0.3;
  assert.equal(status(g, 'bottleneck.growth-through-price'), 'fail');
  const h = good(); h.capture = h.capture.map((r, i) => ({ ...r, capex: 20 * 1.1 ** i }));
  assert.equal(status(h, 'earnings.capex-not-predictor'), 'fail');
  const m = good(); m.memory.gpu_premium = m.memory.gpu_premium.map((r) => ({ ...r, nvidia_pct: 5 }));
  assert.equal(status(m, 'squeeze.kits-before-cards'), 'fail', 'cards never rose: the ordering claim fails closed');
  const n = good(); n.quarterly[0].revenue = 13;
  assert.equal(status(n, 'earnings.intel-other-internal'), 'fail');
  const r = good(); r.regime[1].no_pandemic = { gain: 12, clears: true };
  assert.equal(status(r, 'methodology.regime-split'), 'fail', 'passes without the pandemic too: "it fails" is false');
  const r2 = good(); r2.regime[1].no_pandemic_crypto = { gain: 11, clears: true };
  assert.equal(status(r2, 'methodology.regime-split'), 'fail', 'a narrow pass is not "comfortably"');
  const k = good(); k.memory.card_fit.same_chip_pairs[1].extra_rise_usd = 110;
  assert.equal(status(k, 'squeeze.pairs-disagree'), 'fail');
  const sr = good(); sr.memory.headline.gpu_latest_pct = 5;
  assert.equal(status(sr, 'squeeze.second-rise'), 'fail', 'no second rise without a rise from the trough');
  const sa = good(); sa.memory.retail_controls[2].cpu_index = 130;
  assert.equal(status(sa, 'squeeze.short-answer-yes'), 'fail', 'CPUs surging too: memory is no longer the likeliest reason');
  const sb = good(); sb.memory.headline.gpu_latest_pct = 8;
  assert.equal(status(sb, 'squeeze.short-answer-yes'), 'not shown', 'the page shows the "not clearly" branch instead');
  const st = good(); st.memory.headline.trough_month = '2026-05';
  assert.equal(status(st, 'squeeze.short-answer-yes'), 'not shown', 'the page shows "Not clearly" when the low is not in late 2025');
  const sd = good(); sd.squeezeTest = { conclusive: false, slope_pp_per_pp: 0.4, p_value: 0.01, p_value_ols: 0.01, p_value_without_it: 0.02 };
  assert.equal(status(sd, 'squeeze.short-answer-no-dc-link'), 'fail', 'every p under 0.05: the link would hold up');
  const sc = good(); sc.squeezeTest = { conclusive: true, slope_pp_per_pp: 0.4 };
  assert.equal(status(sc, 'squeeze.short-answer-no-dc-link'), 'not shown');
  const ls = good(); ls.language[5].share_pct = 49; ls.language[6].share_pct = 48;
  assert.equal(status(ls, 'share.language-spikes-reverse'), 'fail', 'a jump that lasts is a real shift, not sampling');
  const lr = good(); lr.language[0].share_pct = 40;
  assert.equal(status(lr, 'share.language-not-regulation'), 'fail');
  const lp = good(); lp.language.push({ month: '2026-12-01', language: 'Simplified Chinese', share_pct: 52, is_simplified_chinese: true });
  assert.equal(status(lp, 'share.language-spikes-reverse'), 'pass', 'a jump in the latest month is pending, not a failure');
});

test('a sentence the page hides is not tested', () => {
  const c = good(); c.memory = null;
  assert.equal(status(c, 'squeeze.through-memory'), 'not shown');
  assert.equal(status(c, 'methodology.dram-tripled'), 'not shown');
});

test('missing data behind a shown sentence fails rather than passes', () => {
  const c = good(); c.ladder = { summary: [] };
  assert.equal(status(c, 'guidance.beats-models'), 'fail');
});
