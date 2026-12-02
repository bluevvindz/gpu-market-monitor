// node --test site/src/lib/guard.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { metric, heldReason } from './guard.js';

const steam = { share_pct: 71.55, share_of_identified_pct: 78.15, yoy_change_pp: -1.0, identified_yoy_change_pp: -1.29 };

test('a tile that mixes bases fails the build', () => {
  assert.throws(() => metric({ ...steam, share_pct: 71.55 }, 'share_pct', 'identified_yoy_change_pp'), /basis mismatch/);
  assert.throws(() => metric({ revenue: 1, made_up: 2 }, 'revenue', 'made_up'), /unregistered/);
  assert.equal(metric(steam, 'share_pct', 'yoy_change_pp').delta, -1.0);
  assert.equal(metric(steam, 'share_of_identified_pct', 'identified_yoy_change_pp').delta, -1.29);
});

test('flagged rows show no comparison', () => {
  const m = metric({ ...steam, is_survey_anomaly: true }, 'share_pct', 'yoy_change_pp');
  assert.equal(m.delta, null);
  assert.deepEqual(m.flags, ['survey sampling swing this month']);
});

test('held sections are reported on the tile', () => {
  const sections = { revenue: 'held: Intel segments do not reconcile since 2026-12-02', share: 'ok' };
  assert.equal(heldReason('revenue', sections), 'Intel segments do not reconcile since 2026-12-02');
  assert.equal(heldReason('share', sections), null);
  assert.equal(metric({ revenue: 5, revenue_yoy: 0.1 }, 'revenue', 'revenue_yoy', { section: 'revenue', scale: 100, sections }).delta, 10);
});
