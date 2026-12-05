import test from 'node:test';
import assert from 'node:assert/strict';
import { VERDICTS, VERDICT_VERSION, verdict, rawPick, step, multWords } from './verdicts.js';
import { evaluate } from './claims.js';
import { good } from './claims.fixture.mjs';
import { stampsWithRecap as stamps } from './verdicts.js';

const at = (d) => `2027-01-${String(d).padStart(2, '0')}T00:00:00.000Z`;
const prem = (c, rows) => { c.memory.gpu_premium = rows.map(([month, all_pct]) => ({ month: `${month}-01`, nvidia_pct: all_pct, all_pct })); return c; };

// One snapshot per variant: the variant is picked and its own guard passes.
const CASES = {
  'squeeze.answer': {
    'yes-high': () => good(),
    'yes-easing': () => prem(good(), [['2025-09', 6], ['2025-12', 3], ['2026-05', 60], ['2026-06', 50]]),
    unclear: () => { const c = good(); c.memory.retail_controls[2].cpu_index = 130; return c; },
    'back-near-low': () => prem(good(), [['2025-09', 6], ['2025-12', 3], ['2026-05', 40], ['2026-06', 6]]),
    none: () => prem(good(), [['2025-09', 6], ['2025-12', 3], ['2026-05', 8]]),
    // Between "yes" (10+ up) and "back near the low" (under 5): no conclusion, so a price near a line can't flip it.
    gap: () => prem(good(), [['2025-09', 6], ['2025-12', 3], ['2026-05', 40], ['2026-06', 10]]),
  },
  'nvidia.mix': {
    majority: () => good(),
    minority: () => { const c = good(); c.split.at(-1).share = 45; return c; },
  },
  'capex.link': {
    unlinked: () => good(),
    'linked-lately': () => { const c = good(); c.capture = c.capture.map((r, i) => ({ ...r, dc: 10 * 1.1 ** i * (i % 2 ? 1.05 : 1), capex: 20 * 1.1 ** i * (i % 2 ? 1.05 : 1) })); return c; },
  },
  'guidance.models': {
    all: () => good(),
    most: () => { const c = good(); c.ladder.summary.push({ series: 'INTC total', guidance_same_quarters_mape_pct: 9, h1_same_quarters_mape_pct: 6 }); return c; },
    none: () => { const c = good(); c.ladder.summary.forEach((s) => { s.guidance_same_quarters_mape_pct = 30; }); return c; },
    // Pooled numbers favor guidance for every company but one era (4+ quarters) doesn't: no conclusion.
    eraLoss: () => { const c = good(); c.guideEras[0].ai = { n: 12, guide: 12, ours: 11 }; return c; },
  },
  'capture.steady': {
    steady: () => good(),
    varied: () => { const c = good(); c.capture = c.capture.map((r, i) => ({ ...r, ratio: 0.3 + i * 0.05 })); return c; },
  },
  'dcshare.flat': {
    flat: () => good(),
    moving: () => { const c = good(); c.split = c.split.map((r, i) => ({ ...r, share: 60 + i * 3 })); return c; },
  },
};

test('every variant can be reached, and its guard passes when shown', () => {
  for (const [id, cases] of Object.entries(CASES)) {
    const keys = [...VERDICTS[id].variants.map((v) => v.key)];
    for (const k of keys) assert.ok(cases[k], `${id}: no test case for variant ${k}`);
    for (const [name, make] of Object.entries(cases)) {
      const key = { gap: 'none', eraLoss: 'none' }[name] ?? name;
      const ctx = make();
      assert.equal(verdict(id, ctx, null).key, key, `${id} on the ${name} snapshot`);
      const mine = evaluate(ctx).filter((r) => r.id.startsWith(`${id}.`));
      assert.deepEqual(mine.filter((r) => r.status === 'fail').map((r) => r.id), [], `${id} ${key}: no variant guard fails`);
      if (key !== 'none') assert.ok(mine.some((r) => r.id.startsWith(`${id}.${key}@`) && r.status === 'pass'), `${id} ${key}: its wording is shown and passes`);
      else assert.ok(mine.every((r) => r.status === 'not shown'), `${id}: with no fitting variant, no conclusion is shown`);
    }
  }
});

test('no snapshot fails a guard: each one switches wording instead of blocking the site', () => {
  for (const [id, cases] of Object.entries(CASES)) {
    for (const [key, make] of Object.entries(cases)) {
      const failed = evaluate(make()).filter((r) => r.status === 'fail' && !/^(methodology\.(one-series|regime|kits-before)|squeeze\.kits-before)/.test(r.id));
      assert.deepEqual(failed.map((r) => `${r.id}: ${r.detail}`), [], `${id} ${key}`);
    }
  }
});

test('first run adopts the current reading', () => {
  const { state, report } = step(null, good(), at(1));
  assert.equal(state.version, VERDICT_VERSION);
  assert.equal(state.verdicts['squeeze.answer'].shown, 'yes-high');
  assert.deepEqual(report.changes, []);
});

test('missing inputs never pick a reading', () => {
  const a = good(); a.split.at(-1).share = null;
  assert.equal(rawPick('nvidia.mix', a).key, null, 'a null latest share states nothing, not "under half"');
  const b = good(); b.split = [{ q: '2026-04-01', share: null }];
  assert.equal(rawPick('nvidia.mix', b).key, null);
  const c = good(); c.memory.retail_controls = c.memory.retail_controls.map((r) => ({ ...r, cpu_index: null }));
  assert.equal(rawPick('squeeze.answer', c).key, 'none', 'no CPU control on file: no yes and no unclear');
  const d = good(); d.memory.headline.dram_multiple = null;
  assert.equal(rawPick('squeeze.answer', d).key, 'none', 'no memory prices on file is not "memory no longer up"');
  const e = good(); e.memory.headline.launch_pct = null;
  assert.equal(rawPick('squeeze.answer', e).key, null, 'the low is never quoted without the launch premium');
  const g = good(); g.capture[g.capture.length - 1].ratio = null;
  assert.equal(rawPick('capture.steady', g).facts.lo > 0, true);
});

test('capex rule needs 12 back-to-back quarters outside the pandemic and crypto eras', () => {
  const c = good(); c.capture = c.capture.filter((_, i) => i !== 6);
  assert.equal(rawPick('capex.link', c).key, 'none', 'a gap in the quarters');
  const p = good(); p.capture = p.capture.map((r, i) => ({ ...r, q: `20${20 + Math.floor(i / 4)}-${String((i % 4) * 3 + 1).padStart(2, '0')}-01` }));
  assert.equal(rawPick('capex.link', p).key, 'none', 'pandemic quarters in the window');
});

test('a new reading goes live only after it holds on a second, different snapshot', () => {
  const s1 = step(null, good(), at(1)).state;
  const minority = CASES['nvidia.mix'].minority();
  const r2 = step(s1, minority, at(2));
  assert.equal(r2.state.verdicts['nvidia.mix'].shown, 'majority');
  assert.equal(r2.report.pending[0]?.id, 'nvidia.mix');
  const shown = verdict('nvidia.mix', minority, r2.state);
  assert.equal(shown.key, 'none', 'while pending, the page shows no conclusion');
  assert.ok(shown.pending, 'and says a change is being checked');
  assert.equal(evaluate({ ...minority, verdictState: r2.state }).filter((r) => r.id.startsWith('nvidia.mix.') && r.status !== 'not shown').length, 0);
  // The same snapshot again (a run with no new data) doesn't confirm it.
  const r3 = step(r2.state, minority, at(3));
  assert.equal(r3.state.verdicts['nvidia.mix'].shown, 'majority');
  // A revision of the same quarter doesn't either.
  const rev = CASES['nvidia.mix'].minority(); rev.split.at(-1).share = 44;
  assert.equal(step(r3.state, rev, at(3)).state.verdicts['nvidia.mix'].shown, 'majority');
  // A later quarter with the same reading does.
  const minority2 = CASES['nvidia.mix'].minority(); minority2.split.push({ ...minority2.split.at(-1), q: '2026-04-01', share: 44 });
  const r4 = step(r3.state, minority2, at(4));
  assert.equal(r4.state.verdicts['nvidia.mix'].shown, 'minority');
  assert.equal(r4.report.changes[0].to, 'Data centers are no longer the majority');
  const v = verdict('nvidia.mix', minority2, r4.state);
  assert.equal(v.key, 'minority');
  assert.equal(v.change.from, 'Data centers are the majority of NVIDIA revenue');
  assert.equal(r4.state.analysis_changed_at, at(4));
});

test('a reading that holds for 14 days goes live even without new data', () => {
  const s1 = step(null, good(), at(1)).state;
  const m = CASES['nvidia.mix'].minority();
  const s2 = step(s1, m, at(2)).state;
  assert.equal(step(s2, m, at(15)).state.verdicts['nvidia.mix'].shown, 'majority');
  assert.equal(step(s2, m, at(16)).state.verdicts['nvidia.mix'].shown, 'minority');
});

test('a reading that flips back before confirming changes nothing', () => {
  const s1 = step(null, good(), at(1)).state;
  const s2 = step(s1, CASES['nvidia.mix'].minority(), at(2)).state;
  const s3 = step(s2, good(), at(3));
  assert.equal(s3.state.verdicts['nvidia.mix'].shown, 'majority');
  assert.equal(s3.state.verdicts['nvidia.mix'].candidate, undefined);
  assert.equal(verdict('nvidia.mix', good(), s3.state).key, 'majority');
  assert.deepEqual(s3.report.changes, []);
});

test('no fitting variant: numbers only, reported, and the stored reading is kept', () => {
  const s1 = step(null, good(), at(1)).state;
  const none = CASES['guidance.models'].none();
  const r = step(s1, none, at(2));
  assert.equal(r.state.verdicts['guidance.models'].shown, 'all');
  assert.equal(r.report.none[0].id, 'guidance.models');
  assert.equal(verdict('guidance.models', none, r.state).key, 'none');
});

test('a verdict that had no reading adopts its first one at once', () => {
  const c = good(); c.memory = null;
  const s1 = step(null, c, at(1)).state;
  assert.equal(s1.verdicts['squeeze.answer'].shown, 'none');
  const s2 = step(s1, good(), at(2));
  assert.equal(s2.state.verdicts['squeeze.answer'].shown, 'yes-high');
  assert.deepEqual(s2.report.changes, []);
});

test('a rules change keeps the stored reading, so a different one still has to confirm', () => {
  const s1 = step(null, good(), at(1)).state;
  const old = { ...s1, version: VERDICT_VERSION - 1 };
  const r = step(old, CASES['nvidia.mix'].minority(), at(2));
  assert.equal(r.state.version, VERDICT_VERSION);
  assert.equal(r.state.verdicts['nvidia.mix'].shown, 'majority');
  assert.equal(r.report.pending[0]?.id, 'nvidia.mix');
  const gone = { ...s1, verdicts: { ...s1.verdicts, 'squeeze.answer': { ...s1.verdicts['squeeze.answer'], shown: 'retired-key' } } };
  assert.equal(step(gone, good(), at(2)).state.verdicts['squeeze.answer'].shown, 'yes-high', 'a removed wording is replaced at once');
  assert.equal(verdict('squeeze.answer', good(), gone).key, 'yes-high');
});

test('a malformed stored candidate does not crash the step', () => {
  const s1 = step(null, good(), at(1)).state;
  s1.verdicts['nvidia.mix'] = { ...s1.verdicts['nvidia.mix'], candidate: 'minority', candidate_since: at(1) };
  assert.doesNotThrow(() => step(s1, CASES['nvidia.mix'].minority(), at(2)));
});

test('dates: data date moves only when the data does', () => {
  const s1 = step(null, good(), at(1)).state;
  const s2 = step(s1, good(), at(2)).state;
  assert.equal(s2.data_changed_at, at(1));
  assert.equal(s2.analysis_changed_at, at(1));
  const c = good(); c.memory.headline.dram_multiple = 3.3;
  const s3 = step(s2, c, at(3)).state;
  assert.equal(s3.data_changed_at, at(3));
  assert.equal(s3.analysis_changed_at, at(3), 'a verdict was re-checked on new inputs');
});

test('raw pick ignores a rule that throws on missing input', () => {
  const c = good(); c.capture = [];
  assert.equal(rawPick('capex.link', c).key, null);
});

test('multiple words', () => {
  assert.equal(multWords(3.1), 'roughly tripled');
  assert.equal(multWords(2.0), 'roughly doubled');
  assert.equal(multWords(1.6), 'rose about 1.6x');
});

test('the late-2025 low counts only months with the full basket, as the page headline does', () => {
  const c = prem(good(), [['2025-10', 1], ['2025-11', 3], ['2026-03', 40]]);
  c.memory.headline.basket_full_from = '2025-11';
  const f = rawPick('squeeze.answer', c).facts;
  assert.deepEqual(f.low, { month: '2025-11', v: 3 });
});

test('second review: edge cases', () => {
  // Far below the late-2025 low is not "back near" it.
  assert.equal(rawPick('squeeze.answer', prem(good(), [['2025-09', 6], ['2025-12', 3], ['2026-05', 40], ['2026-06', -15]])).key, 'none');
  // Every company overall but not every era: no conclusion, not "most".
  const g = good(); g.guideEras[0].ai = { n: 12, guide: 12, ours: 11 };
  assert.equal(rawPick('guidance.models', g).key, 'none');
  // Malformed state never crashes the page or the step.
  const s1 = step(null, good(), at(1)).state;
  s1.verdicts['nvidia.mix'].history = {};
  s1.verdicts['capex.link'] = { ...s1.verdicts['capex.link'], candidate: 'linked-lately', candidate_periods: 'x', candidate_since: 'never' };
  assert.doesNotThrow(() => verdict('nvidia.mix', good(), s1));
  assert.doesNotThrow(() => step(s1, good(), at(2)));
  // The squeeze change log carries no Keepa-derived numbers.
  const r = step(s1, CASES['squeeze.answer'].unclear(), at(2)).report;
  assert.ok(r.pending.find((x) => x.id === 'squeeze.answer') && r.pending.every((x) => x.id !== 'squeeze.answer' || x.detail === ''));
});

test('the memory-channel sentence follows the "yes" rule when card prices are shown', () => {
  const c = good(); c.memory.headline.dram_multiple = 1.4; c.memory.headline.kit_index_latest = 380;
  assert.equal(verdict('squeeze.answer', c, null).key, 'yes-high');
  assert.equal(evaluate(c).find((r) => r.id === 'squeeze.through-memory').status, 'pass');
});

test('"Analysis updated" is the later of the verdict re-check and the recap, and ignores bad dates', () => {
  const st = { data_changed_at: '2026-12-01T00:00:00Z', analysis_changed_at: '2026-12-01T00:00:00Z' };
  assert.equal(stamps(st, {}, { published_at: '2026-12-05T03:00' }).analysis, '2026-12-05T03:00');
  assert.equal(stamps(st, {}, { published_at: '2026-11-01T03:00' }).analysis, '2026-12-01T00:00:00Z');
  assert.equal(stamps(st, {}, { published_at: 'garbage' }).analysis, '2026-12-01T00:00:00Z');
  assert.equal(stamps(st, {}, null).analysis, '2026-12-01T00:00:00Z');
  assert.equal(stamps(null, { refreshed_at: '2026-12-02T00:00:00Z' }, null).data, '2026-12-02T00:00:00Z');
});
