// Earnings page rows: one per quarter, segments side by side, and the company's reported revenue as
// the total. The total never comes from adding up whatever segments survived mapping: on the audited
// site that understated AMD by up to $2.1B a quarter (2019 Q1 to 2021 Q1 showed one of two old
// segments) and made Q1 to Q2 2021 look like +186% instead of +11.8%.
//
// Where segments add up to less than reported revenue by more than RESIDUAL_MIN, the gap becomes an
// explicit 'unsplit' part ("not split out in the filings"). Where they add up to more (Intel's
// foundry sales to itself), the stack is left as filed and the total stays the reported figure.
// Leading quarters where that gap is more than LEAD_TRIM_SHARE of revenue are left out: they would
// show mostly an unexplained bar (AMD before 2019, where only one of its two old segments is tagged).
// Unmapped lines (Intel's smaller divisions before 2022) also land in the 'unsplit' part, so its
// label says only that it is the rest of reported revenue.

import { quarterGrid } from './quarters.js';

export const RESIDUAL_MIN = 0.005; // 0.5% of reported revenue
export const RECONCILE_TOL = 0.02;
export const LEAD_TRIM_SHARE = 0.25;
// A combined line that a company reports in some years overlaps its parts; drop it where the parts exist.
export const COMBINED = { edge: ['gaming', 'other'], client_gaming: ['client', 'gaming'] };

export function revenueRows(segRows, reported) {
  const qs = [...new Set(segRows.map((r) => r.calendar_quarter))].sort();
  const rows = qs.map((q) => {
    const o = { q };
    for (const r of segRows.filter((x) => x.calendar_quarter === q)) if (r.revenue != null) o[r.segment] = r.revenue;
    for (const [c, parts] of Object.entries(COMBINED)) if (o[c] != null && parts.some((p) => o[p] != null)) delete o[c];
    const sum = Object.entries(o).filter(([k]) => k !== 'q').reduce((s, [, v]) => s + v, 0);
    const rep = reported(q);
    o.segments_sum = sum;
    o.reported = rep ?? null;
    o.total = rep ?? sum;
    o.total_basis = rep != null ? 'reported' : 'segments';
    if (rep != null && rep - sum > rep * RESIDUAL_MIN) o.unsplit = rep - sum;
    o.reconciles = rep == null || Math.abs(sum - rep) <= rep * RECONCILE_TOL;
    return o;
  });
  const first = rows.findIndex((r) => !(r.unsplit > r.total * LEAD_TRIM_SHARE));
  // A quarter with no segment rows at all stays on the axis as a labelled gap, with its reported total.
  return quarterGrid(first < 0 ? rows : rows.slice(first), {
    label: 'segment split not in our data',
    fill: (q) => { const rep = reported(q); return { reported: rep ?? null, total: rep ?? null, total_basis: rep != null ? 'reported' : null }; },
  });
}
