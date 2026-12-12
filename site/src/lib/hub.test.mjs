import test from 'node:test';
import assert from 'node:assert/strict';
import { hubBody } from './hub.js';

const meta = { sample: false, sections: {}, refreshed_at: '2026-12-12T06:02+00:00', data_checks: {} };
const split = [{ q: '2026-07-01', share: 92.9 }];
const cq = [{ ticker: 'NVDA', calendar_quarter: '2026-07-01', period_end: '2026-10-25' }];
const rr = { run_at: '2026-12-12T05:54:38+00:00', published: true, gate: 'passed' };
const now = new Date('2026-12-12T08:00:00Z');

test('period end is the quarter end, never the chart bucket', () => {
  const b = hubBody({ base: 'x', meta, split, companyQuarters: cq, runReport: rr, now });
  assert.equal(b.version, 2);
  assert.equal(b.stat.period_end, '2026-10-25');
  assert.equal(b.stat.as_of, '2026-07-01');
  assert.match(b.stat.label, /quarter ended October 2026/);
  assert.equal(b.checked_at, rr.run_at);
  assert.equal(b.stat.stale, false);
  // version 1 fields are all still there
  for (const k of ['name', 'url', 'updated', 'stat']) assert.ok(k in b);
  for (const k of ['value', 'label', 'as_of']) assert.ok(k in b.stat);
});

test('no quarter end, no stat', () => {
  assert.equal(hubBody({ base: 'x', meta, split, companyQuarters: [], runReport: rr, now }).stat, null);
});

test('stale when a newer NVIDIA quarter waits on its 10-Q or data is old; checked_at only after a passed gate', () => {
  const waiting = hubBody({ base: 'x', meta: { ...meta, data_checks: { segments_waiting_on_10q: ['NVDA'] } }, split, companyQuarters: cq, runReport: rr, now });
  assert.equal(waiting.stat.stale, true);
  assert.match(waiting.stat.stale_reason, /10-Q/);
  const old = hubBody({ base: 'x', meta, split, companyQuarters: cq, runReport: rr, now: new Date('2026-12-20T00:00:00Z') });
  assert.equal(old.stat.stale, true);
  const failed = hubBody({ base: 'x', meta, split, companyQuarters: cq, runReport: { ...rr, gate: 'blocked', published: false }, now });
  assert.equal(failed.checked_at, null);
});
