// The hub feed (hub.json) as a pure function, so its date rules can be tested (audit 29).
// Version 2 keeps every version 1 field (version, name, url, updated, stat.value/label/as_of) and adds:
//   checked_at          when the last pipeline run that passed the publish gate started (run_report run_at);
//                       `updated` is when its data was written. Readers judge freshness from `updated` plus
//                       expect_every_hours: `stale` is computed at build time and doesn't change on its own.
//   expect_every_hours  the longest normal gap between refreshes. Since Dec 21 2026 the pipeline runs once
//                       a day (heartbeat.yml), so a normal gap is about 24 hours; readers that warn after 2x
//                       this flag a site that missed a whole day's run and its retries
//   stat.period_end     the company's own quarter end (NVIDIA's quarter ended 2026-10-25), never the
//                       calendar bucket the charts use (2026-07-01)
//   stat.period_label   that quarter in words
//   stat.stale / stat.stale_reason   true when a newer quarter is out but not in the data yet, or the
//                       data hasn't refreshed for over two days
export const EXPECT_EVERY_HOURS = 24;
const STALE_HOURS = 48;

const monthYear = (iso) => new Date(String(iso).slice(0, 10) + 'T00:00:00Z').toLocaleString('en-US', { month: 'long', year: 'numeric', timeZone: 'UTC' });
const dayMonthYear = (iso) => new Date(String(iso).slice(0, 10) + 'T00:00:00Z').toLocaleString('en-US', { month: 'long', day: 'numeric', year: 'numeric', timeZone: 'UTC' });

export function hubBody({ base, meta, split, companyQuarters, runReport, now = new Date() }) {
  const held = String(meta.sections?.revenue || '').startsWith('held');
  const nowQ = (split || []).at(-1);
  let stat = null;
  if (!meta.sample && !held && nowQ && Number.isFinite(nowQ.share)) {
    const row = (companyQuarters || []).find((r) => r.ticker === 'NVDA' && String(r.calendar_quarter).slice(0, 10) === String(nowQ.q).slice(0, 10));
    const periodEnd = row?.period_end ? String(row.period_end).slice(0, 10) : null;
    // No true quarter end, no stat: the bucket date must never stand in for it.
    if (periodEnd) {
      const reasons = [];
      const waiting = [...(meta.data_checks?.results_out_not_ingested || []), ...(meta.data_checks?.segments_waiting_on_10q || [])]
        .some((x) => String(x?.ticker ?? x).toUpperCase() === 'NVDA');
      if (waiting) reasons.push('NVIDIA has reported a newer quarter; its data-center split arrives with the 10-Q filing');
      const age = meta.refreshed_at ? (now - new Date(meta.refreshed_at)) / 3.6e6 : Infinity;
      if (age > STALE_HOURS) reasons.push(`data last refreshed ${meta.refreshed_at || 'never'}`);
      stat = {
        value: `${Math.round(nowQ.share)}%`,
        label: `of NVIDIA's revenue came from data centers in the quarter ended ${monthYear(periodEnd)}.`,
        as_of: String(nowQ.q).slice(0, 10),
        period_end: periodEnd,
        period_label: `NVIDIA's quarter ended ${dayMonthYear(periodEnd)}`,
        chart_bucket: String(nowQ.q).slice(0, 10),
        stale: reasons.length > 0,
        stale_reason: reasons.length ? reasons.join('; ') : null,
      };
    }
  }
  const passed = runReport && runReport.published === true && ['passed', 'partial'].includes(runReport.gate);
  return {
    version: 2,
    name: 'GPU Market Monitor',
    url: base + '/',
    updated: meta.refreshed_at || null,
    checked_at: passed ? runReport.run_at || null : null,
    expect_every_hours: EXPECT_EVERY_HOURS,
    stat,
  };
}
