import test from 'node:test';
import assert from 'node:assert/strict';
import { quarterGrid } from './quarters.js';

test('missing quarters come back as labelled gaps, never zeros', () => {
  const rows = [{ q: '2017-07-01', dc: 501 }, { q: '2018-01-01', dc: 701 }, { q: '2018-04-01', dc: 760 }];
  const g = quarterGrid(rows, { label: 'split not on file' });
  assert.deepEqual(g.map((r) => r.q), ['2017-07-01', '2017-10-01', '2018-01-01', '2018-04-01']);
  assert.equal(g[1].gap, true);
  assert.equal(g[1].dc, undefined);
  assert.equal(g[1].label, 'split not on file');
});

test('span length equals the calendar span (audit: 34 rows over 38 quarters)', () => {
  const qs = [];
  for (let y = 2017; y <= 2026; y++) for (const m of ['01', '04', '07', '10']) qs.push(`${y}-${m}-01`);
  const span = qs.slice(1, 39); // 2017-04 .. 2026-07, 38 quarters
  const have = span.filter((q) => !['2017-10-01', '2018-10-01', '2019-10-01', '2020-10-01'].includes(q)).map((q) => ({ q }));
  assert.equal(have.length, 34);
  assert.equal(quarterGrid(have).length, 38);
});

test('fill can carry a known total into a gap', () => {
  const g = quarterGrid([{ q: '2019-01-01' }, { q: '2019-07-01' }], { fill: (q) => ({ total: q === '2019-04-01' ? 5 : null }) });
  assert.equal(g[1].total, 5);
});
