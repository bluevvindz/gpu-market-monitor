import test from 'node:test';
import assert from 'node:assert/strict';
import { VERDICTS, VERDICT_VERSION, verdict, rawPick, step, multWords } from './verdicts.js';
import { evaluate } from './claims.js';
import { good } from './claims.fixture.mjs';

const at = (d) => `2027-01-${String(d).padStart(2, '0')}T00:00:00.000Z`;
const prem = (c, rows) => { c.memory.gpu_premium = rows.map(([month, all_pct]) => ({ month: `${month}-01`, nvidia_pct: all_pct, all_pct })); return c; };

// One snapshot per variant: the variant is picked and its own guard passes.
const CASES = {
  'squeeze.answer': {
    'yes-high': () => good(),
    'yes-easing': () => prem(good(), [['2025-09', 6], ['2025-12', 3], ['2026-05', 60], ['2026-06', 50]]),
    unclear: () => { const c = good(); c.memory.retail_controls[2].cpu_index = 130; return c; },
    'no-longer': () => prem(good(), [['2025-09', 6], ['2025-12', 3], ['2026-05', 40], ['2026-06', 8]]),
    none: () => prem(good(), [['2025-09', 6], ['2025-12', 3], ['2026-05', 8]]),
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
    for (const [key, make] of Object.entries(cases)) {
      const ctx = make();
      assert.equal(verdict(id, ctx, null).key, key, `${id} on the ${key} snapshot`);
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
  // A different snapshot with the same reading does.
  const minority2 = CASES['nvidia.mix'].minority(); minority2.split.at(-1).share = 44;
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

test('a state from older rules is reset, not counted as a change', () => {
  const s1 = step(null, good(), at(1)).state;
  const r = step({ ...s1, version: VERDICT_VERSION - 1 }, CASES['nvidia.mix'].minority(), at(2));
  assert.equal(r.state.verdicts['nvidia.mix'].shown, 'minority');
  assert.deepEqual(r.report.changes, []);
  assert.equal(verdict('nvidia.mix', good(), { ...s1, version: VERDICT_VERSION - 1 }).key, 'majority', 'old state is ignored on the page');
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
