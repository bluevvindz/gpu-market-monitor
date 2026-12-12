import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { CLAIMS, evaluate } from './claims.js';

const status = (ctx, id) => evaluate(ctx).find((r) => r.id === id).status;

import { good } from './claims.fixture.mjs';

// Sentences that are the other branch of a choice the page makes from the data: hidden on this snapshot.
const OTHER_BRANCH = ['squeeze.cards-followed', 'squeeze.cpus-rose-too', 'methodology.ai-only-cleared', 'methodology.none-cleared', 'methodology.boom-only'];

test('every claim passes on supporting data', () => {
  const r = evaluate(good());
  assert.deepEqual(r.filter((x) => x.status === 'fail').map((x) => `${x.id}: ${x.detail}`), []);
  // Everything shown passes; what isn't shown is another verdict variant or the other branch of a choice.
  const hidden = r.filter((x) => x.status === 'not shown').map((x) => x.id).filter((id) => !OTHER_BRANCH.includes(id) && !/^[a-z]+\.[a-z]+\.[a-z-]+@/.test(id));
  assert.deepEqual(hidden, []);
  for (const id of ['squeeze.answer.yes-high@squeeze', 'nvidia.mix.majority@index', 'capex.link.unlinked@index', 'guidance.models.all@guidance', 'capture.steady.steady@earnings', 'dcshare.flat.flat@squeeze']) {
    assert.equal(r.find((x) => x.id === id)?.status, 'pass', id);
  }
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
  const g = good(); g.bottleneck.dram_price_volume[0].price_share = 0.3;
  assert.equal(status(g, 'bottleneck.growth-through-price'), 'fail');
  const m = good(); m.memory.gpu_premium = m.memory.gpu_premium.map((r) => ({ ...r, nvidia_pct: 5 }));
  assert.equal(status(m, 'squeeze.kits-before-cards'), 'fail', 'cards never rose: the ordering claim fails closed');
  const n = good(); n.quarterly[0].revenue = 13;
  assert.equal(status(n, 'earnings.intel-other-internal'), 'fail');
  const r = good(); r.regime[1].no_pandemic = { gain: 12, clears: true };
  // The era story is chosen from the data, so a pass that no longer fits "it fails ... comfortably" drops
  // that sentence for another (methodology.astro KIND) instead of shipping it.
  assert.equal(status(r, 'methodology.regime-split'), 'not shown', 'passes without the pandemic too: "it fails" is not said');
  const r2 = good(); r2.regime[1].no_pandemic_crypto = { gain: 11, clears: true };
  assert.equal(status(r2, 'methodology.regime-split'), 'not shown', 'a narrow pass is not called "comfortably"');
  // A second series that clears only on AI-era quarters (NVIDIA data center, Dec 2026) is its own sentence.
  const ai = good();
  ai.ladder.summary.push({ series: 'NVDA data center', beats_naive: true, gate_margin_pts: 8.29 });
  ai.regime.push({ series: 'NVDA data center', aiOnly: true, all: { gain: 50, clears: true, first: '2024-01-01' } });
  assert.equal(status(ai, 'methodology.passes-listed'), 'pass', 'an AI-era-only pass is not listed with "scored before 2023"');
  assert.equal(status(ai, 'methodology.regime-split'), 'pass');
  assert.equal(status(ai, 'methodology.ai-only-cleared'), 'pass');
  assert.equal(status(good(), 'methodology.ai-only-cleared'), 'not shown');
  const ai2 = good(); ai2.regime[1].aiOnly = false;
  ai2.ladder.summary.push({ series: 'NVDA data center', beats_naive: true, gate_margin_pts: 8.29 });
  ai2.regime.push({ series: 'NVDA data center', aiOnly: false, all: { gain: 50, clears: true, first: '2019-01-01' } });
  assert.equal(status(ai2, 'methodology.passes-listed'), 'pass', 'two series scored before 2023 are both listed');
  // Audit 13: with NVIDIA's fourth quarters restored, data center is scored from Q1 2021, inside the
  // pandemic and crypto boom, and without those eras only AI-era quarters remain.
  const bo = good();
  bo.ladder.summary.push({ series: 'NVDA data center', beats_naive: true, gate_margin_pts: 4.34 });
  bo.regime.push({ series: 'NVDA data center', aiOnly: false, all: { gain: 30, clears: true, first: '2021-01-01' },
    no_pandemic: { gain: 28, clears: true, first: '2022-04-01' }, no_pandemic_crypto: { gain: 37, clears: true, first: '2023-01-01' } });
  assert.equal(status(bo, 'methodology.boom-only'), 'pass');
  assert.equal(status(bo, 'methodology.regime-split'), 'pass', 'the other series keeps its own story');
  const bo2 = structuredClone(bo); bo2.regime.at(-1).no_pandemic_crypto.first = '2021-01-01'; bo2.regime.at(-1).all.first = '2019-01-01';
  assert.equal(status(bo2, 'methodology.boom-only'), 'not shown', 'quarters outside the booms remain: a different story');
  const neg = good(); neg.ladder.summary[0].gate_margin_pts = -0.5;
  assert.equal(status(neg, 'methodology.passes-listed'), 'fail', 'a listed pass must clear the bar');
  const k = good(); k.memory.card_fit.same_chip_pairs[1].extra_rise_usd = 110;
  assert.equal(status(k, 'squeeze.pairs-disagree'), 'fail');
  const sr = good(); sr.memory.headline.gpu_latest_pct = 5;
  assert.equal(status(sr, 'squeeze.second-rise'), 'not shown', 'no rise from the trough: the page states the levels instead');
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
  assert.equal(status(c, 'methodology.dram-rose'), 'not shown');
});

test('missing data behind a shown sentence fails rather than passes', () => {
  const c = good(); c.memory.card_fit = {};
  assert.equal(status(c, 'squeeze.size-price-inseparable'), 'fail');
});

test('Micron DRAM prices alone never show the memory-channel sentence (audit 11)', () => {
  const c = good(); c.memory.gpu_premium = []; c.memory.headline.dram_multiple = 3;
  assert.equal(status(c, 'squeeze.through-memory'), 'not shown');
});
