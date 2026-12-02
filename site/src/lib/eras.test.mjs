import test from 'node:test';
import assert from 'node:assert/strict';
import { ERAS, erasWithin } from './eras.js';

const d = (s) => Date.parse(s + 'T00:00:00Z');

test('eras are whole quarters, in order, and named once', () => {
  assert.equal(new Set(ERAS.map((e) => e.id)).size, ERAS.length);
  for (const e of ERAS) {
    assert.ok([0, 3, 6, 9].includes(new Date(d(e.from)).getUTCMonth()) && e.from.endsWith('-01'), e.id);
    if (e.to) assert.ok(d(e.to) > d(e.from), e.id);
  }
});

test('only eras the data reaches are drawn, clipped, with overlapping labels on separate rows', () => {
  const all = erasWithin(true, d('2015-01-01'), d('2026-07-01'));
  assert.deepEqual(all.map((e) => [e.id, e.row]), [['crypto1', 0], ['pandemic', 0], ['crypto2', 1]]);
  assert.deepEqual(erasWithin(true, d('2023-03-01'), d('2026-06-01')), []);
  // Data that starts inside an era keeps it only if it catches a fair part of it: here the last
  // two quarters of the pandemic band are dropped and the crypto cycle moves up to the first row.
  assert.deepEqual(erasWithin(true, d('2021-10-01'), d('2026-11-01')).map((e) => [e.id, e.row]), [['crypto2', 0]]);
  assert.deepEqual(erasWithin(['ai'], d('2015-01-01'), d('2026-07-01')).map((e) => e.id), ['ai']);
  assert.deepEqual(erasWithin(['ai'], d('2023-01-01'), d('2026-07-01')), []);
});
