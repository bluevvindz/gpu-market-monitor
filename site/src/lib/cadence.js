// How often each metric updates. Every tile and chart names its metric here (the `cad` prop) and
// gets a cadence badge plus an "as of" period read from its own data, so neither is typed by hand.
// Quarterly figures are never spread across months: a quarterly metric is only shown by quarter.
export const METRICS = {
  share: { cadence: 'Monthly', what: "Valve's Steam Hardware Survey" },
  price_premium: { cadence: 'Monthly', what: 'median street price against MSRP' },
  prices_now: { cadence: 'Daily', what: 'retail street prices' },
  prices_weekly: { cadence: 'Weekly', what: 'weekly low street prices' },
  revenue: { cadence: 'Quarterly', what: 'company filings' },
  capex: { cadence: 'Quarterly', what: 'company filings' },
  forecast: { cadence: 'Quarterly', what: 'reported quarters; the forecast is for the quarters after' },
  guidance: { cadence: 'Quarterly', what: 'reported quarters; the last guided range is for the quarter in progress' },
  squeeze: { cadence: 'Quarterly', what: 'quarters with a full three months of prices' },
  dram_price: { cadence: 'Quarterly', what: "Micron's 10-Q and 10-K, by Micron fiscal quarter" },
  retail_controls: { cadence: 'Monthly', what: 'retail desktop memory kit and CPU prices' },
  events: { cadence: 'Daily', what: 'closing stock prices, Wikipedia pageviews and the GDELT news index' },
};
const PERIOD_FIELDS = ['price_date', 'date', 'month', 'calendar_quarter', 'quarter', 'q'];

const utc = (iso) => new Date(String(iso).slice(0, 10) + 'T00:00:00Z');
export function fmtAsOf(cadence, iso) {
  if (!iso) return null;
  const d = utc(iso);
  if (Number.isNaN(d.getTime())) return null;
  if (cadence === 'Quarterly') return `Q${Math.floor(d.getUTCMonth() / 3) + 1} ${d.getUTCFullYear()}`;
  if (cadence === 'Monthly') return d.toLocaleString('en-US', { month: 'short', year: 'numeric', timeZone: 'UTC' });
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
}

// Latest period among rows that are observations (forecast and guidance rows don't count as "as of").
export function latestPeriod(rows = []) {
  let best = null;
  for (const r of rows) {
    if (!r || (r.kind && r.kind !== 'actual')) continue;
    const f = PERIOD_FIELDS.find((k) => r[k] != null);
    if (f && (best == null || String(r[f]) > best)) best = String(r[f]);
  }
  return best;
}

// who: used in the build error so a missing label names the tile or chart.
export function cadenceFor(cad, { asOf, rows, who = '' } = {}) {
  const m = METRICS[cad];
  if (!m) throw new Error(`${who}: set cad to a metric in lib/cadence.js (got ${JSON.stringify(cad)}), so its cadence badge and "as of" date come from metadata`);
  const iso = asOf ?? latestPeriod(rows);
  return { cadence: m.cadence, asOf: fmtAsOf(m.cadence, iso), what: m.what };
}
