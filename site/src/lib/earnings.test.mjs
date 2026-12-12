import test from 'node:test';
import assert from 'node:assert/strict';
import { revenueRows } from './earnings.js';

// AMD, $M, from the issuer's filings (audit item 01). Old basis: Computing and Graphics (cg) plus
// Enterprise, Embedded and Semi-Custom (eesc); new basis from Q2 2021.
const REPORTED = { '2019-01-01': 1272, '2019-04-01': 1531, '2019-07-01': 1801, '2019-10-01': 2127, '2020-01-01': 1786,
  '2020-04-01': 1932, '2020-07-01': 2801, '2021-01-01': 3445, '2021-04-01': 3850, '2021-10-01': 4826 };
const S = (q, segment, revenue) => ({ calendar_quarter: q, segment, revenue });
const AMD = [
  S('2019-01-01', 'legacy_cg', 831), S('2019-01-01', 'legacy_eesc', 441),
  S('2019-04-01', 'legacy_cg', 940), S('2019-04-01', 'legacy_eesc', 591),
  S('2019-07-01', 'legacy_cg', 1276), S('2019-07-01', 'legacy_eesc', 525),
  S('2019-10-01', 'legacy_cg', 1662),
  S('2020-01-01', 'legacy_cg', 1438), S('2020-01-01', 'legacy_eesc', 348),
  S('2020-04-01', 'legacy_cg', 1367), S('2020-04-01', 'legacy_eesc', 565),
  S('2020-07-01', 'legacy_cg', 1667), S('2020-07-01', 'legacy_eesc', 1134),
  S('2021-01-01', 'legacy_cg', 2100), S('2021-01-01', 'legacy_eesc', 1345),
  S('2021-04-01', 'client', 1728), S('2021-04-01', 'data_center', 813), S('2021-04-01', 'gaming', 1255), S('2021-04-01', 'other', 54),
  S('2021-10-01', 'client', 1829), S('2021-10-01', 'data_center', 1163), S('2021-10-01', 'gaming', 1763), S('2021-10-01', 'other', 71),
];
const rep = (q) => REPORTED[q] ?? null;
const byQ = (rows) => Object.fromEntries(rows.map((r) => [r.q, r]));

test('totals are the issuer totals, not the sum of surviving segments', () => {
  const r = byQ(revenueRows(AMD, rep));
  for (const [q, v] of Object.entries(REPORTED)) assert.equal(r[q].total, v, q);
  const growth = r['2021-04-01'].total / r['2021-01-01'].total - 1;
  assert.equal(Math.round(growth * 1000) / 10, 11.8);
});

test('the audited site figures would fail this test', () => {
  // What the site showed: only the old EESC line, labelled Other.
  const old = AMD.filter((s) => s.segment !== 'legacy_cg').map((s) => (s.segment === 'legacy_eesc' ? { ...s, segment: 'other' } : s));
  const sums = byQ(revenueRows(old, () => null));
  assert.equal(sums['2021-01-01'].total, 1345);
  assert.notEqual(sums['2021-01-01'].total, REPORTED['2021-01-01']);
});

test('a quarter with a segment missing keeps the reported total and shows the gap as unsplit', () => {
  const r = byQ(revenueRows(AMD, rep));
  assert.equal(r['2019-10-01'].total, 2127);
  assert.equal(r['2019-10-01'].unsplit, 2127 - 1662);
  // Remove a segment: the published total must not move.
  const dropped = byQ(revenueRows(AMD.filter((s) => !(s.calendar_quarter === '2021-10-01' && s.segment === 'other')), rep));
  assert.equal(dropped['2021-10-01'].total, 4826);
  assert.equal(dropped['2021-10-01'].unsplit, 71);
  // Segments plus the unsplit part add up to the total.
  for (const row of Object.values(dropped)) {
    if (row.segments_sum <= row.total) assert.equal(row.segments_sum + (row.unsplit ?? 0), row.total, row.q);
  }
});

test('segments above reported revenue (intersegment sales) keep the reported total and no negative part', () => {
  const r = revenueRows([S('2024-01-01', 'client', 7500), S('2024-01-01', 'other', 6000)], () => 12700)[0];
  assert.equal(r.total, 12700);
  assert.equal(r.unsplit, undefined);
});

test('no reported figure: total falls back to the segment sum and says so', () => {
  const r = revenueRows([S('2026-07-01', 'data_center', 5)], () => null)[0];
  assert.equal(r.total, 5);
  assert.equal(r.total_basis, 'segments');
});

test('leading quarters that would be mostly unexplained are left out, smaller gaps stay', () => {
  const early = [S('2018-01-01', 'legacy_cg', 1115), ...AMD];
  const rows = revenueRows(early, (q) => (q === '2018-01-01' ? 1647 : rep(q)));
  assert.equal(rows[0].q, '2019-01-01');
  // Intel-style history: unmapped divisions leave a ~12% gap; those quarters stay, with the gap shown.
  const intc = revenueRows([S('2015-01-01', 'client', 11177)], () => 12781);
  assert.equal(intc.length, 1);
  assert.equal(intc[0].unsplit, 12781 - 11177);
});

test('a combined line is dropped where its parts exist', () => {
  const r = revenueRows([S('2025-01-01', 'client_gaming', 10), S('2025-01-01', 'client', 6), S('2025-01-01', 'gaming', 4)], () => 10)[0];
  assert.equal(r.client_gaming, undefined);
  assert.equal(r.total, 10);
});
