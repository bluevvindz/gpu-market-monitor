// Presentation-side helpers: small derived views over the published data.
// Reads only files the pipeline already publishes; never writes anything.
import fs from 'node:fs';
import path from 'node:path';
import { load, readJson } from './data.js';

const ROOT = path.resolve(process.cwd(), '..');
const PUB = path.join(path.resolve(ROOT, process.env.GMM_DATA_DIR || 'data'), 'public', 'v1');

// public/v1/<name>.json is { meta, data }.
export function loadPublic(name, fallback = []) {
  const file = path.join(PUB, `${name}.json`);
  if (!fs.existsSync(file)) return fallback;
  const j = readJson(file);
  return Array.isArray(j) ? j : (j.data ?? fallback);
}

// NVIDIA quarterly revenue split into data center vs everything else.
// Prefers analytics/nvda_dc_share.json when present; otherwise derives it from
// segment revenue + company totals.
export function nvdaDcSplit() {
  const pre = load('nvda_dc_share', null);
  if (Array.isArray(pre) && pre.length) {
    return pre.map((r) => ({ q: String(r.calendar_quarter).slice(0, 10), dc: r.dc_revenue, rest: r.total_revenue - r.dc_revenue, total: r.total_revenue, share: r.dc_share_pct }));
  }
  const seg = load('segment_revenue', []).filter((r) => r.ticker === 'NVDA' && r.segment === 'data_center');
  const tot = new Map(loadPublic('company_quarterly').filter((r) => r.ticker === 'NVDA' && r.revenue).map((r) => [r.calendar_quarter, r.revenue]));
  return seg.filter((r) => tot.has(r.calendar_quarter)).sort((a, b) => a.calendar_quarter.localeCompare(b.calendar_quarter)).map((r) => {
    const total = tot.get(r.calendar_quarter);
    return { q: r.calendar_quarter, dc: r.revenue, rest: total - r.revenue, total, share: (r.revenue / total) * 100 };
  });
}

export const qLabel = (iso) => { const d = new Date(iso.slice(0, 10) + 'T00:00:00Z'); return `Q${Math.floor(d.getUTCMonth() / 3) + 1} ${d.getUTCFullYear()}`; };
export const usdB = (v) => (v == null ? '—' : `$${(v / 1e9).toFixed(Math.abs(v) < 1e10 ? 1 : 0)}B`);
export const prettySeries = (s) => s.replace(/^NVDA/, 'NVIDIA').replace(/^INTC/, 'Intel');

// Steam survey months flagged as sampling glitches (is_survey_anomaly on the
// published vendor-share table). Empty until the pipeline publishes the flag.
export function surveyAnomalies() {
  return [...new Set(loadPublic('gpu_vendor_share_monthly').filter((r) => r.is_survey_anomaly).map((r) => String(r.month).slice(0, 10)))].sort();
}

// Pipeline source health (public/v1/status.json). is_stale may arrive as a string.
function readStatus() {
  const file = path.join(PUB, 'status.json');
  if (!fs.existsSync(file)) return [];
  try { return readJson(file).sources || []; } catch { return []; }
}
const STATUS = readStatus();
const truthy = (v) => v === true || v === 'true';
// For a chart fed by these sources: null when all fresh, else the oldest last-success date.
export function staleAsOf(sources = []) {
  const stale = STATUS.filter((s) => sources.includes(s.source) && truthy(s.is_stale));
  if (!stale.length) return null;
  const d = stale.map((s) => s.last_success_at).filter(Boolean).sort()[0];
  return d ? new Date(d).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' }) : 'an earlier run';
}

// Keepa licence display info from public/v1/display/gpu_street_prices.json.
export function keepaInfo() {
  const file = path.join(PUB, 'display', 'gpu_street_prices.json');
  let m = {};
  if (fs.existsSync(file)) { try { m = readJson(file).meta || {}; } catch { m = {}; } }
  const archived = m.mode === 'archived';
  const on = m.archived_on ? new Date(String(m.archived_on).slice(0, 10) + 'T00:00:00Z').toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' }) : null;
  // The export writes attribution as {text, url}; older snapshots wrote a string.
  const a = m.attribution;
  const attribution = typeof a === 'string' ? a : (a && typeof a.text === 'string' ? a.text : 'Data by Keepa');
  return { archived, archivedOn: on, attribution };
}

// NVIDIA data-center revenue per dollar of Big Tech (MSFT, GOOGL, AMZN, META) capex, same calendar quarter.
// Not a market share: the four aren't NVIDIA's only customers, and capex includes buildings and power.
// It's the steadier way to relate the two series; their quarter-to-quarter growth rates don't line up.
export function captureRatio() {
  const capex = new Map(load('hyperscaler_capex', []).filter((r) => r.ticker === 'TOTAL').map((r) => [String(r.calendar_quarter).slice(0, 10), r.capex]));
  return nvdaDcSplit().filter((r) => capex.get(r.q)).map((r) => ({ q: r.q, dc: r.dc, capex: capex.get(r.q), ratio: r.dc / capex.get(r.q) }));
}

// Quarter label that also names NVIDIA's own fiscal quarter, whose months run one ahead of the calendar
// (fiscal Q2 FY2027 = May to July 2026, shown here as calendar Q2 2026).
export const nvdaQLabel = (iso) => {
  const d = new Date(iso.slice(0, 10) + 'T00:00:00Z');
  const q = Math.floor(d.getUTCMonth() / 3) + 1;
  const m = (k) => new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + k, 1)).toLocaleString('en-US', { month: 'short', timeZone: 'UTC' });
  return `fiscal Q${q} FY${d.getUTCFullYear() + 1}, ${m(1)} to ${m(3)}`;
};

// Context an industry reader expects next to any GPU trend: things that move prices, revenue or survey
// share for reasons other than AI demand. Dates are approximate starts.
export const OTHER_DRIVERS = [
  { when: '2021 to mid-2022', what: 'Crypto mining boom, then bust', effect: 'Gaming card prices far above MSRP in 2021, then a gaming revenue collapse and channel inventory glut in 2022. Any gaming-share or price series that starts in 2021 starts at an extreme.' },
  { when: 'Oct 2022 onward', what: 'US export controls on AI chips to China, tightened in 2023 and 2025', effect: 'Reshape NVIDIA data-center revenue by region; the 2025 H20 restrictions brought a multi-billion-dollar charge that dents the series.' },
  { when: '2025', what: 'US tariffs on imported electronics and graphics cards', effect: 'Raise US street prices and several MSRPs regardless of AI demand. US-only retail prices carry this directly.' },
  { when: 'Late 2025 to 2026', what: 'DRAM and graphics-memory shortage as memory makers shift capacity to HBM for AI', effect: 'Trade press reported NVIDIA cutting GeForce RTX 50 supply and delaying a refresh. This is the most direct AI-to-gamer channel, and it runs through memory, not GPU wafers.' },
  { when: 'Each GPU generation', what: 'Launch and end-of-life cycles', effect: 'New cards sell above MSRP for months; outgoing cards get discounted. A price index over a changing set of cards moves with the cycle.' },
  { when: 'Segment changes', what: 'Companies redraw their reporting lines', effect: 'NVIDIA stopped reporting Gaming on its own in fiscal 2027; AMD merged Client and Gaming in 2025; Intel recast its segments in 2024 and 2025. Growth rates across a redraw are not like for like.' },
];
